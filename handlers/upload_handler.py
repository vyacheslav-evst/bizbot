"""
handlers/upload_handler.py

Обработчик загрузки документов администратором.
Только пользователь с ADMIN_CHAT_ID может загружать файлы.
Поддерживаемые форматы: PDF, DOCX.
"""
from __future__ import annotations

import io

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import Message

from config.settings import settings
from services.document_manager import document_manager

router = Router(name="upload")


def is_admin(user_id: int) -> bool:
    """Проверяет, является ли пользователь администратором."""
    return user_id == settings.admin_chat_id


@router.message(Command("upload"))
async def cmd_upload(message: Message) -> None:
    """Инструкция по загрузке документов (только для администратора)."""
    if not is_admin(message.from_user.id):  # type: ignore[union-attr]
        await message.answer("⛔ Эта команда доступна только администратору.")
        return

    await message.answer(
        "📎 <b>Загрузка документа</b>\n\n"
        "Просто отправьте мне файл в формате <b>PDF</b> или <b>DOCX</b>.\n\n"
        "• Файл будет автоматически проиндексирован.\n"
        "• Если файл с таким именем уже существует — он будет заменён.\n"
        "• После загрузки бот начнёт использовать новые данные.",
        parse_mode="HTML",
    )


@router.message(F.document)
async def handle_document_upload(message: Message) -> None:
    """
    Обрабатывает загруженный документ.
    Доступно только администратору.
    """
    if not is_admin(message.from_user.id):  # type: ignore[union-attr]
        # Обычные пользователи не могут загружать файлы — игнорируем тихо
        await message.answer(
            "Документы принимаются только для вопросов текстом 😊 "
            "Напишите ваш вопрос или воспользуйтесь /booking для записи."
        )
        return

    doc = message.document
    if doc is None:
        return

    filename = doc.file_name or "document"
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""

    if ext not in ("pdf", "docx"):
        await message.answer(
            f"⚠️ Формат <b>.{ext}</b> не поддерживается.\n"
            "Загрузите файл в формате <b>PDF</b> или <b>DOCX</b>.",
            parse_mode="HTML",
        )
        return

    # Уведомляем, что начали обработку
    progress_msg = await message.answer(f"⏳ Обрабатываю файл <b>{filename}</b>...", parse_mode="HTML")

    # Скачиваем файл через aiogram
    bot = message.bot
    file = await bot.get_file(doc.file_id)  # type: ignore[union-attr]
    file_bytes_io = io.BytesIO()
    await bot.download_file(file.file_path, destination=file_bytes_io)  # type: ignore[arg-type]
    file_data = file_bytes_io.getvalue()

    # Обрабатываем через DocumentManager
    result = await document_manager.process_upload(
        file_data=file_data,
        filename=filename,
    )

    # Удаляем сообщение «обрабатываю»
    await progress_msg.delete()

    if result["status"] == "ok":
        await message.answer(
            f"✅ <b>Документ успешно загружен!</b>\n\n"
            f"📄 Файл: <b>{result['filename']}</b>\n"
            f"🧩 Создано чанков: <b>{result['chunks_added']}</b>\n\n"
            f"База знаний обновлена. Бот уже использует новые данные.",
            parse_mode="HTML",
        )
    else:
        await message.answer(
            f"❌ <b>Ошибка при обработке файла</b>\n\n"
            f"{result.get('message', 'Неизвестная ошибка')}",
            parse_mode="HTML",
        )
