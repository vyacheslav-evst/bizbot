"""
handlers/admin_handlers.py

Команды администратора:
  /reindex  — полная переиндексация всех документов из uploads/
  /stats    — статистика индекса (документы, чанки, активные сессии)
  /docs     — список загруженных документов с датами
"""
from __future__ import annotations

import sqlite3

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from config.settings import settings
from services.document_manager import document_manager
from services.rag_service import rag_service
from services.query_logger import query_logger

router = Router(name="admin")


def is_admin(user_id: int) -> bool:
    return user_id == settings.admin_chat_id


def _fmt_score(val) -> str:
    if val is None or val == 0:
        return "—"
    return f"{val:.3f}"


@router.message(Command("reindex"))
async def cmd_reindex(message: Message) -> None:
    """Полная переиндексация всех документов из папки uploads."""
    if not is_admin(message.from_user.id):  # type: ignore[union-attr]
        await message.answer("⛔ Эта команда доступна только администратору.")
        return

    progress = await message.answer("🔄 Начинаю переиндексацию всех документов...")

    result = await document_manager.full_reindex_from_disk()

    await progress.delete()
    await message.answer(
        f"✅ <b>Переиндексация завершена!</b>\n\n"
        f"📄 Обработано файлов: <b>{result['files_processed']}</b>\n"
        f"🧩 Всего чанков в индексе: <b>{result['total_chunks']}</b>",
        parse_mode="HTML",
    )


@router.message(Command("stats"))
async def cmd_stats(message: Message) -> None:
    """Статистика RAG-индекса."""
    if not is_admin(message.from_user.id):  # type: ignore[union-attr]
        await message.answer("⛔ Эта команда доступна только администратору.")
        return

    stats = rag_service.get_stats()
    ql = stats.get("query_stats", {})

    index_status = "✅ Активен" if stats["index_exists"] else "❌ Не создан"
    docs_list = ""
    for doc in stats["documents"]:
        docs_list += (
            f"\n• <b>{doc['filename']}</b>\n"
            f"  🕐 {doc['upload_date'][:16].replace('T', ' ')} UTC | "
            f"🧩 {doc['chunks']} чанков"
        )

    await message.answer(
        f"📊 <b>Статистика BizBot</b>\n"
        f"{'─' * 28}\n"
        f"🗄 Индекс: {index_status}\n"
        f"📄 Документов: <b>{stats['total_documents']}</b>\n"
        f"🧩 Чанков: <b>{stats['total_chunks']}</b>\n"
        f"💬 Активных сессий: <b>{stats['active_sessions']}</b>\n"
        f"{'─' * 28}\n"
        f"<b>Запросы за 24ч:</b>\n"
        f"  📝 Всего: {ql.get('total_queries', 0)}\n"
        f"  ⚠️ Низкая релевантность: {ql.get('low_rel_count', 0)}\n"
        f"  👍: {ql.get('fb_good', 0)} | 👎: {ql.get('fb_bad', 0)}\n"
        f"  📈 Ср. score: {_fmt_score(ql.get('avg_score'))}\n"
        f"{'─' * 28}\n"
        f"<b>Загруженные документы:</b>"
        + (docs_list if docs_list else "\n<i>Документов нет</i>"),
        parse_mode="HTML",
    )


@router.message(Command("docs"))
async def cmd_docs(message: Message) -> None:
    """Список загруженных документов (алиас для /stats)."""
    await cmd_stats(message)


@router.message(Command("suspicious"))
async def cmd_suspicious(message: Message) -> None:
    """Показывает подозрительные ответы (низкий score или отрицательный feedback)."""
    if not is_admin(message.from_user.id):  # type: ignore[union-attr]
        await message.answer("⛔ Эта команда доступна только администратору.")
        return

    queries = query_logger.get_suspicious_queries(limit=20)

    if not queries:
        await message.answer("✅ Подозрительных ответов не найдено.")
        return

    parts = ["🔍 <b>Подозрительные ответы:</b>\n"]
    for q in queries:
        score_str = f"{q['top_score']:.2f}" if q['top_score'] else "—"
        fb = q.get('feedback') or '—'
        low = "⚠️" if q['low_relevance'] else ""
        parts.append(
            f"\n{low} <b>#{q['id']}</b> | score: {score_str} | feedback: {fb}\n"
            f"❓ {q['question'][:100]}\n"
            f"💬 {q['answer'][:150]}...\n"
        )

    text = "\n".join(parts)
    # Telegram лимит 4096 символов
    if len(text) > 4000:
        text = text[:4000] + "\n\n<i>...обрезано</i>"

    await message.answer(text, parse_mode="HTML")


@router.message(Command("fix"))
async def cmd_fix(message: Message) -> None:
    """
    Добавить коррекцию. Формат:
    /fix <log_id> <правильный ответ>
    или
    /fix <вопрос> | <правильный ответ>
    """
    if not is_admin(message.from_user.id):  # type: ignore[union-attr]
        await message.answer("⛔ Эта команда доступна только администратору.")
        return

    args = message.text.split(maxsplit=1)
    if len(args) < 2:
        await message.answer(
            "📝 <b>Формат команды /fix:</b>\n\n"
            "<code>/fix 42 правильный ответ</code>\n"
            "— привязать коррекцию к запросу #42\n\n"
            "<code>/fix как оформить отпуск? | через раздел Мои документы</code>\n"
            "— создать коррекцию вручную",
            parse_mode="HTML",
        )
        return

    raw = args[1].strip()

    # Вариант 1: /fix <log_id> <ответ>
    if raw.split()[0].isdigit():
        parts = raw.split(maxsplit=1)
        if len(parts) < 2:
            await message.answer("Укажите правильный ответ после log_id.")
            return

        log_id = int(parts[0])
        correct_answer = parts[1]

        # Достаём вопрос из query_log
        conn = sqlite3.connect(str(settings.db_path))
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT question, answer FROM query_log WHERE id = ?", (log_id,)
        ).fetchone()
        conn.close()

        if not row:
            await message.answer(f"❌ Запись #{log_id} не найдена.")
            return

        query_logger.add_correction(
            question=row["question"],
            correct_answer=correct_answer,
            wrong_answer=row["answer"],
            query_log_id=log_id,
            fixed_by=message.from_user.id,
        )
        await message.answer(
            f"✅ Коррекция добавлена к записи #{log_id}\n"
            f"❓ {row['question'][:100]}\n"
            f"💬 → {correct_answer[:100]}"
        )
    else:
        # Вариант 2: /fix вопрос | ответ
        if "|" not in raw:
            await message.answer("Используйте формат: /fix вопрос | ответ")
            return

        question, correct_answer = raw.split("|", 1)
        question = question.strip()
        correct_answer = correct_answer.strip()

        if not question or not correct_answer:
            await message.answer("Вопрос и ответ не могут быть пустыми.")
            return

        query_logger.add_correction(
            question=question,
            correct_answer=correct_answer,
            fixed_by=message.from_user.id,
        )
        await message.answer(
            f"✅ Коррекция добавлена\n"
            f"❓ {question[:100]}\n"
            f"💬 → {correct_answer[:100]}"
        )


@router.message(Command("corrections"))
async def cmd_corrections(message: Message) -> None:
    """Показывает все коррекции."""
    if not is_admin(message.from_user.id):  # type: ignore[union-attr]
        await message.answer("⛔ Эта команда доступна только администратору.")
        return

    corrections = query_logger.list_corrections(limit=30)

    if not corrections:
        await message.answer("✅ Коррекций нет. Всё работает идеально (или пока не известно иное).")
        return

    parts = [f"📝 <b>Коррекции ({len(corrections)}):</b>\n"]
    for c in corrections:
        parts.append(
            f"\n<b>#{c['id']}</b>\n"
            f"❓ {c['question'][:80]}\n"
            f"💬 {c['correct_answer'][:100]}\n"
        )

    text = "\n".join(parts)
    if len(text) > 4000:
        text = text[:4000] + "\n\n<i>...обрезано</i>"

    await message.answer(text, parse_mode="HTML")


@router.message(Command("del_fix"))
async def cmd_del_fix(message: Message) -> None:
    """Удалить коррекцию. Формат: /del_fix <id>"""
    if not is_admin(message.from_user.id):  # type: ignore[union-attr]
        await message.answer("⛔ Эта команда доступна только администратору.")
        return

    args = message.text.split(maxsplit=1)
    if len(args) < 2 or not args[1].strip().isdigit():
        await message.answer("Формат: /del_fix <id коррекции>")
        return

    correction_id = int(args[1].strip())
    deleted = query_logger.delete_correction(correction_id)

    if deleted:
        await message.answer(f"✅ Коррекция #{correction_id} удалена.")
    else:
        await message.answer(f"❌ Коррекция #{correction_id} не найдена.")
