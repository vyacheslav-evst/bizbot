"""
services/rag_service.py

Ядро RAG-пайплайна:
  - Загрузка/обновление FAISS-индекса
  - Логика разрешения конфликтов (какой документ новее)
  - Генерация ответа через LCEL (RunnablePassthrough + ChatOpenAI)
  - Управление памятью диалога (per-user сессии, скользящее окно)
"""
from __future__ import annotations

import asyncio
import json
import time
from collections import defaultdict
from datetime import datetime
from typing import Any

import structlog
from langchain_core.documents import Document
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_community.vectorstores import FAISS
from langchain_openai import ChatOpenAI, OpenAIEmbeddings

from config.settings import settings
from services.query_logger import query_logger

logger = structlog.get_logger(__name__)


def _build_system_prompt() -> str:
    """Собирает системный промпт из настроек бизнеса."""
    booking_instruction = (
        "• При вопросах о записи — предложи воспользоваться командой /booking."
        if settings.booking_enabled else ""
    )
    extra = f"\n\n{settings.business_prompt_extra}" if settings.business_prompt_extra else ""
    return f"""Ты — дружелюбный и профессиональный ассистент {settings.business_name} ({settings.business_type}).
Твоя задача — отвечать на вопросы клиентов на основе предоставленных документов.

Правила:
• Отвечай только на основе контекста из документов. Если информации нет — честно скажи об этом.
• Используй вежливый, но не фамильярный тон.
• Никогда не придумывай цены, услуги или время работы — только из документов.
{booking_instruction}{extra}"""


class ConflictAwareRetriever:
    """
    Кастомный ретривер поверх FAISS, реализующий логику разрешения конфликтов:

    При наличии чанков из нескольких файлов с одинаковым смысловым содержанием:
      1. Если даты загрузки разные → берём чанки из БОЛЕЕ НОВОГО файла.
      2. Если даты одинаковые → возвращаем чанки из ОБОИХ файлов с пометкой
         об источнике, чтобы LLM мог предупредить пользователя о несоответствии.
    """

    def __init__(
        self,
        vectorstore: FAISS,
        metadata_map: dict[str, dict[str, Any]],
        k: int,
        score_threshold: float = 0.65,
    ) -> None:
        self.vectorstore = vectorstore
        self.metadata_map = metadata_map
        self.k = k
        self.score_threshold = score_threshold

    def get_relevant_documents(self, query: str) -> list[Document]:
        # Получаем top-K*2 кандидатов с score
        results: list[tuple[Document, float]] = (
            self.vectorstore.similarity_search_with_relevance_scores(
                query, k=self.k * 2
            )
        )
        # Фильтруем по порогу релевантности
        filtered = [(doc, score) for doc, score in results if score >= self.score_threshold]
        if not filtered:
            # Ни одного релевантного чанка — возвращаем пустой список
            # Caller обработает это как "нет ответа в базе знаний"
            return []
        candidates = [doc for doc, _ in filtered]
        return self._resolve_conflicts(candidates)

    def get_scores(self, query: str) -> list[float]:
        """Возвращает scores для отфильтрованных чанков (для логирования)."""
        results: list[tuple[Document, float]] = (
            self.vectorstore.similarity_search_with_relevance_scores(
                query, k=self.k * 2
            )
        )
        return [score for _, score in results]

    async def aget_relevant_documents(self, query: str) -> list[Document]:
        # Async-обёртка для работы в async-контексте aiogram
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self.get_relevant_documents, query)

    def _resolve_conflicts(self, docs: list[Document]) -> list[Document]:
        """
        Группируем чанки по имени исходного файла.
        Определяем «победителя» по дате загрузки.
        Если даты совпадают у разных файлов — помечаем конфликт.
        """
        by_source: dict[str, list[Document]] = defaultdict(list)
        for doc in docs:
            source = doc.metadata.get("source", "unknown")
            by_source[source].append(doc)

        if len(by_source) <= 1:
            return docs[: self.k]

        def get_upload_ts(filename: str) -> datetime:
            meta = self.metadata_map.get(filename, {})
            ts_str = meta.get("upload_date", "1970-01-01T00:00:00")
            try:
                return datetime.fromisoformat(ts_str)
            except ValueError:
                return datetime.min

        sorted_sources = sorted(by_source.keys(), key=get_upload_ts, reverse=True)
        newest_ts = get_upload_ts(sorted_sources[0])

        conflicting = [
            src for src in sorted_sources if get_upload_ts(src) == newest_ts
        ]

        if len(conflicting) > 1:
            logger.warning(
                "document_conflict_detected",
                conflicting_sources=conflicting,
            )
            result: list[Document] = []
            for src in conflicting:
                for doc in by_source[src][: self.k // len(conflicting) + 1]:
                    doc.metadata["conflict"] = True
                    doc.metadata["conflict_sources"] = conflicting
                    result.append(doc)
            return result[: self.k]
        else:
            return by_source[sorted_sources[0]][: self.k]


class RAGService:
    """
    Фасад для всей RAG-логики.
    Хранит per-user историю диалога (скользящее окно сообщений).
    Генерирует ответы через LCEL: retriever → format → ChatOpenAI.
    """

    def __init__(self) -> None:
        self._embeddings = OpenAIEmbeddings(
            model=settings.openai_embedding_model,
            openai_api_key=settings.openai_api_key,
        )
        self._llm = ChatOpenAI(
            model=settings.openai_model,
            openai_api_key=settings.openai_api_key,
            temperature=0.3,
            max_tokens=1024,
        )
        self._vectorstore: FAISS | None = None
        # Метаданные документов: {filename: {upload_date, chunk_count, ...}}
        self._metadata_map: dict[str, dict[str, Any]] = {}
        # История диалогов теперь хранится в SQLite (services/query_logger.py)
        self._bot = None  # Устанавливается из main.py после создания Bot

        self._load_index()

    # ─────────────────────────────────────────────────────────────────────────
    # Загрузка / сохранение индекса
    # ─────────────────────────────────────────────────────────────────────────

    def _load_index(self) -> None:
        """Загружает существующий FAISS-индекс и метаданные с диска."""
        if settings.faiss_index_file.exists():
            try:
                self._vectorstore = FAISS.load_local(
                    str(settings.faiss_index_path),
                    self._embeddings,
                    allow_dangerous_deserialization=True,  # Доверяем своим файлам
                )
                logger.info("faiss_index_loaded", path=str(settings.faiss_index_path))
            except Exception as e:
                logger.error("faiss_load_error", error=str(e))
                self._vectorstore = None

        if settings.faiss_metadata_file.exists():
            with open(settings.faiss_metadata_file, encoding="utf-8") as f:
                self._metadata_map = json.load(f)
    def _save_index(self) -> None:
        """Сохраняет FAISS-индекс и метаданные на диск."""
        if self._vectorstore is not None:
            self._vectorstore.save_local(str(settings.faiss_index_path))
            logger.info("faiss_index_saved")
        # Всегда сохраняем метаданные (даже пустые — при full_reindex)
        with open(settings.faiss_metadata_file, "w", encoding="utf-8") as f:
            json.dump(self._metadata_map, f, ensure_ascii=False, indent=2)

    # ─────────────────────────────────────────────────────────────────────────
    # Управление документами
    # ─────────────────────────────────────────────────────────────────────────

    async def add_documents(
        self,
        documents: list[Document],
        source_filename: str,
        upload_date: datetime | None = None,
    ) -> int:
        """
        Инкрементальное добавление документов в индекс.
        Если файл с таким именем уже существует — сначала удаляем старые чанки,
        затем добавляем новые (стратегия «replace by filename»).

        Returns:
            Количество добавленных чанков.
        """
        upload_date = upload_date or datetime.utcnow()

        # Помечаем каждый чанк источником и датой загрузки
        for doc in documents:
            doc.metadata["source"] = source_filename
            doc.metadata["upload_date"] = upload_date.isoformat()

        # Удаляем старые чанки этого файла, если они есть
        await self.remove_document(source_filename)

        # Добавляем в индекс
        loop = asyncio.get_running_loop()
        if self._vectorstore is None:
            self._vectorstore = await loop.run_in_executor(
                None,
                lambda: FAISS.from_documents(documents, self._embeddings),
            )
        else:
            await loop.run_in_executor(
                None,
                lambda: self._vectorstore.add_documents(documents),  # type: ignore[union-attr]
            )

        # Обновляем метаданные
        self._metadata_map[source_filename] = {
            "upload_date": upload_date.isoformat(),
            "chunk_count": len(documents),
        }

        self._save_index()
        # Сбрасываем всю историю — индекс изменился, контекст мог устареть
        query_logger.clear_all_history()

        logger.info(
            "documents_added",
            filename=source_filename,
            chunks=len(documents),
        )
        return len(documents)

    async def remove_document(self, source_filename: str) -> bool:
        """
        Удаляет все чанки указанного файла из индекса.
        FAISS не поддерживает удаление нативно — перестраиваем индекс
        из оставшихся документов.
        """
        if self._vectorstore is None:
            return False
        if source_filename not in self._metadata_map:
            return False

        logger.info("removing_old_chunks", filename=source_filename)

        # Получаем все документы из FAISS (через внутренний docstore)
        all_docs: list[Document] = []
        docstore = self._vectorstore.docstore
        index_to_docstore_id = self._vectorstore.index_to_docstore_id

        for doc_id in index_to_docstore_id.values():
            doc = docstore.search(doc_id)
            if isinstance(doc, Document):
                if doc.metadata.get("source") != source_filename:
                    all_docs.append(doc)

        if not all_docs:
            # Все документы принадлежали удаляемому файлу
            self._vectorstore = None
        else:
            # Перестраиваем индекс из оставшихся документов
            loop = asyncio.get_running_loop()
            self._vectorstore = await loop.run_in_executor(
                None,
                lambda: FAISS.from_documents(all_docs, self._embeddings),
            )

        del self._metadata_map[source_filename]
        self._save_index()
        query_logger.clear_all_history()
        return True

    async def full_reindex(self, documents: list[Document]) -> int:
        """
        Полная переиндексация: очищает текущий индекс и строит заново.
        Вызывается вручную (/reindex) или по cron.
        """
        logger.info("full_reindex_started")
        self._vectorstore = None
        self._metadata_map = {}
        query_logger.clear_all_history()

        if not documents:
            self._save_index()
            return 0

        # Группируем по источнику для корректного обновления метаданных
        by_source: dict[str, list[Document]] = defaultdict(list)
        for doc in documents:
            by_source[doc.metadata.get("source", "unknown")].append(doc)

        total = 0
        for source, docs in by_source.items():
            total += await self.add_documents(docs, source)

        logger.info("full_reindex_completed", total_chunks=total)
        return total

    # ─────────────────────────────────────────────────────────────────────────
    # Генерация ответа (LCEL pipeline)
    # ─────────────────────────────────────────────────────────────────────────

    def _get_user_history(self, user_id: int) -> list:
        """Загружает историю диалога из SQLite и конвертирует в LangChain-сообщения."""
        rows = query_logger.get_history(
            user_id=user_id,
            max_messages=settings.memory_max_messages,
        )
        messages = []
        for row in rows:
            if row["role"] == "human":
                messages.append(HumanMessage(content=row["content"]))
            elif row["role"] == "ai":
                messages.append(AIMessage(content=row["content"]))
        return messages

    def _build_messages(
        self,
        user_id: int,
        question: str,
        context: str,
    ) -> list:
        """Builds the full message list: system + history + current user question."""
        system_content = _build_system_prompt() + f"\n\nКонтекст из документов:\n{context}"
        messages: list = [SystemMessage(content=system_content)]
        messages.extend(self._get_user_history(user_id))
        messages.append(HumanMessage(content=question))
        return messages

    async def query(self, user_id: int, question: str) -> dict[str, Any]:
        """
        Основной метод запроса к RAG-пайплайну (LCEL).

        Returns:
            {
                "answer": str,
                "sources": list[str],
                "has_conflict": bool,
                "conflict_sources": list[str],
                "low_relevance": bool,
                "log_id": int | None,
            }
        """
        start_time = time.monotonic()

        if self._vectorstore is None:
            return {
                "answer": (
                    "📂 База знаний пока пуста. Администратор ещё не загрузил документы. "
                    "Пожалуйста, задайте вопрос позже или свяжитесь с нами напрямую."
                ),
                "sources": [],
                "has_conflict": False,
                "conflict_sources": [],
                "low_relevance": False,
                "log_id": None,
            }

        try:
            retriever = ConflictAwareRetriever(
                vectorstore=self._vectorstore,
                metadata_map=self._metadata_map,
                k=settings.top_k_results,
                score_threshold=settings.score_threshold,
            )

            loop = asyncio.get_running_loop()

            # Retrieve + score в одном вызове
            source_docs: list[Document] = await retriever.aget_relevant_documents(question)
            all_scores: list[float] = await loop.run_in_executor(
                None, retriever.get_scores, question
            )
            top_score = max(all_scores) if all_scores else 0.0
            low_relevance = len(source_docs) == 0

            # Если ни одного релевантного чанка — не отправляем в LLM, а сразу говорим "не знаю"
            if low_relevance:
                answer = (
                    "🤔 К сожалению, я не нашёл релевантной информации в документах по вашему вопросу. "
                    "Попробуйте переформулировать или свяжитесь с администратором напрямую."
                )
                latency_ms = int((time.monotonic() - start_time) * 1000)

                log_id = await loop.run_in_executor(
                    None,
                    lambda: query_logger.log_query(
                        user_id=user_id,
                        question=question,
                        answer=answer,
                        sources=[],
                        top_score=top_score,
                        all_scores=all_scores,
                        low_relevance=True,
                        latency_ms=latency_ms,
                    ),
                )

                # Эскалация: уведомляем админа о вопросе без ответа
                await self._notify_admin_low_relevance(
                    user_id=user_id,
                    question=question,
                    top_score=top_score,
                    log_id=log_id,
                )

                return {
                    "answer": answer,
                    "sources": [],
                    "has_conflict": False,
                    "conflict_sources": [],
                    "low_relevance": True,
                    "log_id": log_id,
                }

            # Build context string from retrieved chunks
            context = "\n\n---\n\n".join(
                doc.page_content for doc in source_docs
            )

            # Проверяем коррекции — если есть, добавляем в контекст
            corrections = await loop.run_in_executor(
                None, lambda: query_logger.find_corrections(question)
            )
            if corrections:
                correction_block = "\n\n".join(
                    f"ВАЖНО (корректный ответ): на вопрос «{c['question']}» "
                    f"отвечай: {c['correct_answer']}"
                    for c in corrections
                )
                context += f"\n\n---\n\n{correction_block}"

            # Build message list with history
            messages = self._build_messages(user_id, question, context)
            # Call LLM in executor
            ai_response = await loop.run_in_executor(
                None, lambda: self._llm.invoke(messages)
            )
            answer: str = ai_response.content

            # Update per-user history (persistent in SQLite)
            query_logger.save_message(user_id, "human", question)
            query_logger.save_message(user_id, "ai", answer)

            # Extract source metadata
            sources = list({doc.metadata.get("source", "") for doc in source_docs})

            conflict_docs = [d for d in source_docs if d.metadata.get("conflict")]
            has_conflict = len(conflict_docs) > 0
            conflict_sources: list[str] = []
            if has_conflict:
                conflict_sources = conflict_docs[0].metadata.get("conflict_sources", [])
                answer += (
                    f"\n\n⚠️ Обнаружены противоречия между документами: "
                    f"{', '.join(conflict_sources)}. "
                    f"Рекомендую уточнить информацию у администратора."
                )

            latency_ms = int((time.monotonic() - start_time) * 1000)

            # Логируем запрос в SQLite
            log_id = await loop.run_in_executor(
                None,
                lambda: query_logger.log_query(
                    user_id=user_id,
                    question=question,
                    answer=answer,
                    sources=sources,
                    top_score=top_score,
                    all_scores=all_scores,
                    has_conflict=has_conflict,
                    conflict_sources=conflict_sources,
                    low_relevance=False,
                    latency_ms=latency_ms,
                ),
            )

            return {
                "answer": answer,
                "sources": sources,
                "has_conflict": has_conflict,
                "conflict_sources": conflict_sources,
                "low_relevance": False,
                "log_id": log_id,
            }

        except Exception as e:
            logger.error("rag_query_error", user_id=user_id, error=str(e))
            return {
                "answer": (
                    "😔 Произошла ошибка при обработке вашего вопроса. "
                    "Попробуйте ещё раз или свяжитесь с нами напрямую."
                ),
                "sources": [],
                "has_conflict": False,
                "conflict_sources": [],
                "low_relevance": False,
                "log_id": None,
            }

    def clear_user_memory(self, user_id: int) -> None:
        """Сбрасывает историю диалога конкретного пользователя."""
        query_logger.clear_history(user_id)

    def set_bot(self, bot) -> None:
        """Устанавливает ссылку на Bot-инстанс для отправки уведомлений."""
        self._bot = bot

    async def _notify_admin_low_relevance(
        self, user_id: int, question: str, top_score: float, log_id: int
    ) -> None:
        """Отправляет админу уведомление о вопросе, на который нет ответа в базе."""
        if self._bot is None:
            return
        try:
            await self._bot.send_message(
                chat_id=settings.admin_chat_id,
                text=(
                    f"🚨 <b>Вопрос без ответа</b>\n\n"
                    f"❓ {question[:200]}\n\n"
                    f"👤 User: <code>{user_id}</code>\n"
                    f"📈 Score: {top_score:.3f}\n"
                    f"📝 Log: #{log_id}\n\n"
                    f"Добавьте информацию в базу знаний или используйте:\n"
                    f"<code>/fix {log_id} правильный ответ</code>"
                ),
                parse_mode="HTML",
            )
        except Exception as e:
            logger.warning("admin_low_rel_notify_failed", error=str(e))

    def get_stats(self) -> dict[str, Any]:
        """Возвращает статистику индекса для /stats команды администратора."""
        total_chunks = sum(
            m.get("chunk_count", 0) for m in self._metadata_map.values()
        )
        # Статистика из query log
        ql_stats = query_logger.get_stats(hours=24)
        return {
            "total_documents": len(self._metadata_map),
            "total_chunks": total_chunks,
            "active_sessions": query_logger.get_active_sessions(),
            "index_exists": self._vectorstore is not None,
            "documents": [
                {
                    "filename": fname,
                    "upload_date": meta.get("upload_date", "—"),
                    "chunks": meta.get("chunk_count", 0),
                }
                for fname, meta in sorted(
                    self._metadata_map.items(),
                    key=lambda x: x[1].get("upload_date", ""),
                    reverse=True,
                )
            ],
            "query_stats": ql_stats,
        }


# Singleton — инициализируется один раз при старте приложения
rag_service = RAGService()
