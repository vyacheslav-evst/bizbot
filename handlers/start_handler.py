"""
handlers/start_handler.py

Обработчики команд /start, /help и входящих текстовых сообщений.
Текстовые сообщения — основной канал вопрос-ответ через RAG.
Все тексты берутся из настроек — бот адаптируется под любой бизнес.
"""
from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)

from config.settings import settings
from services.rag_service import rag_service

router = Router(name="start")


def _build_keyboard() -> ReplyKeyboardMarkup:
    """Строит главное меню. Кнопка записи показывается только если booking включён."""
    row1 = []
    if settings.booking_enabled:
        row1.append(KeyboardButton(text=settings.booking_button_text))
    row1.append(KeyboardButton(text="💬 Услуги и цены"))

    row2 = [KeyboardButton(text="🕐 Часы работы"), KeyboardButton(text="📍 Адрес")]
    row3 = [KeyboardButton(text="❓ Задать вопрос")]

    return ReplyKeyboardMarkup(
        keyboard=[row1, row2, row3],
        resize_keyboard=True,
        input_field_placeholder="Напишите вопрос или выберите пункт меню...",
    )


def _welcome_text() -> str:
    lines = [settings.business_welcome, ""]
    lines.append("Я помогу вам:")
    lines.append("✅ Ответить на вопросы об услугах и ценах")
    lines.append("✅ Рассказать о часах работы и адресе")
    if settings.booking_enabled:
        lines.append("✅ Оформить заявку на запись")
    lines.append("")
    lines.append("Просто напишите свой вопрос или воспользуйтесь меню ниже 👇")
    return "\n".join(lines)


@router.message(CommandStart())
async def cmd_start(message: Message) -> None:
    """Приветствие при /start. Показывает главное меню."""
    rag_service.clear_user_memory(message.from_user.id)  # type: ignore[union-attr]
    await message.answer(_welcome_text(), reply_markup=_build_keyboard())


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    booking_line = "• <b>/booking</b> — записаться на приём\n" if settings.booking_enabled else ""
    help_text = (
        f"ℹ️ <b>Как пользоваться ботом {settings.business_name}:</b>\n\n"
        "• Задавайте любые вопросы текстом\n"
        f"{booking_line}"
        "• <b>/start</b> — вернуться в главное меню\n\n"
        "Если не нашли ответ — свяжитесь с нами напрямую 📞"
    )
    await message.answer(help_text, parse_mode="HTML")


@router.message(Command("reset"))
async def cmd_reset(message: Message) -> None:
    """Сбрасывает историю диалога пользователя."""
    rag_service.clear_user_memory(message.from_user.id)  # type: ignore[union-attr]
    await message.answer(
        "🔄 История диалога сброшена. Начнём сначала!\n\n" + _welcome_text(),
        reply_markup=_build_keyboard(),
    )


# ─────────────────────────────────────────────────────────────────────────────
# Обработка кнопок быстрого меню
# ─────────────────────────────────────────────────────────────────────────────

@router.message(F.text == settings.booking_button_text)
async def menu_booking(message: Message) -> None:
    """Кнопка 'Записаться' — подсказываем команду /booking."""
    await message.answer(
        "Отлично! Для оформления записи введите команду /booking 📅",
        reply_markup=ReplyKeyboardRemove(),
    )


@router.message(F.text.in_({"💬 Услуги и цены", "🕐 Часы работы", "📍 Адрес"}))
async def menu_quick_questions(message: Message) -> None:
    """Кнопки быстрых вопросов — проксируем как RAG-запрос."""
    mapping = {
        "💬 Услуги и цены": "Расскажите о ваших услугах и ценах",
        "🕐 Часы работы": "Какие у вас часы работы?",
        "📍 Адрес": "Какой у вас адрес? Как добраться?",
    }
    question = mapping.get(message.text, message.text)
    await _handle_rag_query(message, question, show_feedback=False)


@router.message(F.text == "❓ Задать вопрос")
async def menu_ask_question(message: Message) -> None:
    await message.answer(
        f"Напишите ваш вопрос — я отвечу на основе информации о {settings.business_name} 💬"
    )


# ─────────────────────────────────────────────────────────────────────────────
# Основной обработчик текстовых сообщений → RAG
# ─────────────────────────────────────────────────────────────────────────────

@router.message(F.text & ~F.text.startswith("/"))
async def handle_text_message(message: Message) -> None:
    """Перехватывает все обычные текстовые сообщения и отправляет в RAG."""
    await _handle_rag_query(message, message.text, show_feedback=True)  # type: ignore[arg-type]


async def _handle_rag_query(message: Message, question: str, show_feedback: bool = True) -> None:
    """Общая логика запроса к RAG и отправки ответа."""
    await message.bot.send_chat_action(  # type: ignore[union-attr]
        chat_id=message.chat.id, action="typing"
    )
    user_id = message.from_user.id  # type: ignore[union-attr]
    result = await rag_service.query(user_id=user_id, question=question)

    # Кнопки обратной связи — только на открытые вопросы и только если feedback включён
    reply_markup = None
    if (
        settings.feedback_enabled
        and show_feedback
        and result.get("log_id")
        and not result.get("low_relevance")  # на "не знаю" не спрашиваем оценку
    ):
        log_id = result["log_id"]
        reply_markup = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text="👍", callback_data=f"fb:good:{log_id}"),
                InlineKeyboardButton(text="👎", callback_data=f"fb:bad:{log_id}"),
            ]
        ])

    await message.answer(
        result["answer"],
        parse_mode="HTML",
        reply_markup=reply_markup,
    )
