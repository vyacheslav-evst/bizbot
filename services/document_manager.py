"""
services/document_manager.py

Отвечает за:
  - Сохранение загруженных файлов на диск
  - Парсинг PDF и DOCX → список LangChain Document с чанкингом
  - Координацию с RAGService для обновления индекса
  - Полную переиндексацию всех файлов из папки uploads
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path

import aiofiles
import structlog
from langchain.schema import Document
from langchain.text_splitter import RecursiveCharacterTextSplitter
from langchain_community.document_loaders import PyPDFLoader, Docx2txtLoader

from config.settings import settings
from services.rag_service import rag_service

logger = structlog.get_logger(__name__)

# Поддерживаемые форматы
SUPPORTED_EXTENSIONS = {".pdf", ".docx"}


class DocumentManager:
    """Управляет загрузкой, парсингом и индексацией документов."""

    def __init__(self) -> None:
        self._splitter = RecursiveCharacterTextSplitter(
            chunk_size=settings.chunk_size,
            chunk_overlap=settings.chunk_overlap,
            # Разделители от крупных к мелким — сохраняем смысловые блоки
            separators=["\n\n", "\n", ". ", "! ", "? ", " ", ""],
        )

    # ─────────────────────────────────────────────────────────────────────────
    # Публичные методы
    # ─────────────────────────────────────────────────────────────────────────

    async def process_upload(
        self, file_data: bytes, filename: str
    ) -> dict[str, int | str]:
        """
        Полный цикл обработки загруженного файла:
          1. Сохранить на диск.
          2. Распарсить.
          3. Разбить на чанки.
          4. Добавить в FAISS-индекс.

        Returns:
            {"filename": ..., "chunks_added": ..., "status": "ok"|"error"}
        """
        ext = Path(filename).suffix.lower()
        if ext not in SUPPORTED_EXTENSIONS:
            return {
                "status": "error",
                "message": f"Формат {ext} не поддерживается. Загрузите PDF или DOCX.",
            }

        # 1. Сохранение файла
        file_path = await self._save_file(file_data, filename)

        # 2–3. Парсинг + чанкинг
        try:
            documents = await self._load_and_split(file_path, filename)
        except Exception as e:
            logger.error("document_parse_error", filename=filename, error=str(e))
            return {"status": "error", "message": f"Ошибка парсинга файла: {e}"}

        if not documents:
            return {"status": "error", "message": "Файл пустой или не удалось извлечь текст."}

        # 4. Индексация
        upload_date = datetime.utcnow()
        chunks_added = await rag_service.add_documents(
            documents=documents,
            source_filename=filename,
            upload_date=upload_date,
        )

        logger.info("upload_processed", filename=filename, chunks=chunks_added)
        return {
            "status": "ok",
            "filename": filename,
            "chunks_added": chunks_added,
        }

    async def full_reindex_from_disk(self) -> dict[str, int]:
        """
        Читает все файлы из папки uploads и перестраивает индекс с нуля.
        Используется командой /reindex и cron-задачей.
        """
        upload_dir = settings.uploads_path
        files = [
            p for p in upload_dir.iterdir()
            if p.suffix.lower() in SUPPORTED_EXTENSIONS
        ]

        if not files:
            logger.warning("reindex_no_files")
            await rag_service.full_reindex([])
            return {"files_processed": 0, "total_chunks": 0}

        all_documents: list[Document] = []
        for file_path in files:
            try:
                docs = await self._load_and_split(file_path, file_path.name)
                all_documents.extend(docs)
                logger.info("reindex_file_loaded", filename=file_path.name, chunks=len(docs))
            except Exception as e:
                logger.error("reindex_file_error", filename=file_path.name, error=str(e))

        total_chunks = await rag_service.full_reindex(all_documents)

        return {
            "files_processed": len(files),
            "total_chunks": total_chunks,
        }

    # ─────────────────────────────────────────────────────────────────────────
    # Внутренние методы
    # ─────────────────────────────────────────────────────────────────────────

    async def _save_file(self, file_data: bytes, filename: str) -> Path:
        """Асинхронно сохраняет файл в папку uploads."""
        file_path = settings.uploads_path / filename
        async with aiofiles.open(file_path, "wb") as f:
            await f.write(file_data)
        logger.info("file_saved", path=str(file_path), size_bytes=len(file_data))
        return file_path

    async def _load_and_split(
        self, file_path: Path, source_name: str
    ) -> list[Document]:
        """
        Загружает документ нужным лоадером и делит на чанки.
        Метаданные (source, upload_date) проставляются в caller.
        """
        ext = file_path.suffix.lower()

        # Запускаем синхронные лоадеры в executor, чтобы не блокировать event loop
        loop = asyncio.get_event_loop()

        if ext == ".pdf":
            docs = await loop.run_in_executor(
                None, self._load_pdf, str(file_path)
            )
        elif ext == ".docx":
            docs = await loop.run_in_executor(
                None, self._load_docx, str(file_path)
            )
        else:
            raise ValueError(f"Unsupported extension: {ext}")

        # Чанкинг
        chunks = self._splitter.split_documents(docs)

        # Нормализуем метаданные: добавляем page_number для PDF
        for i, chunk in enumerate(chunks):
            chunk.metadata.setdefault("source", source_name)
            chunk.metadata["chunk_index"] = i

        return chunks

    @staticmethod
    def _load_pdf(path: str) -> list[Document]:
        """Загружает PDF через PyPDFLoader (синхронно)."""
        loader = PyPDFLoader(path)
        return loader.load()

    @staticmethod
    def _load_docx(path: str) -> list[Document]:
        """Загружает DOCX через Docx2txtLoader (синхронно)."""
        loader = Docx2txtLoader(path)
        return loader.load()


# Singleton
document_manager = DocumentManager()
