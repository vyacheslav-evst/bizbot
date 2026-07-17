"""
handlers/booking_handlers.py

FSM-машина состояний для сбора данных записи на приём.
Шаги диалога:
  1. service      — выбор/ввод услуги
  2. date_time    — ввод желаемой даты и времени
  3. client_name  — имя клиента
  4. phone        — номер телефона
  5. notes        — дополнительные пожелания (опционально)
  6. confirm      — подтверждение данных

После подтверждения:
  - Сохраняем в Google Sheets
  - Уведомляем администратора с кнопками
  - Благодарим клиента

Администратор нажимает кнопку → callback_query обновляет статус.
"""
from __future__ import annotations

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)

from config.settings import settings
from services.booking_service import BookingData, booking_service
from utils.formatters import is_valid_phone, normalize_phone

router = Router(name="booking")


# ─────────────────────────────────────────────────────────────────────────────
# FSM Состояния
# ─────────────────────────────────────────────────────────────────────────────

class BookingStates(StatesGroup):
    waiting_service = State()
    waiting_datetime = State()
    waiting_name = State()
    waiting_phone = State()
    waiting_notes = State()
    waiting_confirm = State()


# ─────────────────────────────────────────────────────────────────────────────
# Клавиатуры
# ─────────────────────────────────────────────────────────────────────────────

def services_keyboard() -> ReplyKeyboardMarkup:
    """Быстрый выбор популярных услуг — из настроек или дефолтный список."""
    # Если в настройках заданы услуги через запятую — используем их
    raw = getattr(settings, "booking_services", "")
    if raw:
        items = [s.strip() for s in raw.split(",") if s.strip()]
    else:
        items = ["Услуга 1", "Услуга 2", "Услуга 3", "Другое"]

    # Разбиваем на строки по 2 кнопки
    rows = [[KeyboardButton(text=items[i]), KeyboardButton(text=items[i+1])]
            if i+1 < len(items) else [KeyboardButton(text=items[i])]
            for i in range(0, len(items), 2)]
    rows.append([KeyboardButton(text="❌ Отмена")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def skip_keyboard() -> ReplyKeyboardMarkup:
    """Клавиатура с кнопкой «Пропустить» для необязательных шагов."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="➡️ Пропустить")],
            [KeyboardButton(text="❌ Отмена")],
        ],
        resize_keyboard=True,
    )


def cancel_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="❌ Отмена")]],
        resize_keyboard=True,
    )


def confirm_keyboard() -> InlineKeyboardMarkup:
    """Инлайн-кнопки подтверждения данных перед отправкой."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Всё верно, записаться!", callback_data="booking_confirm"),
                InlineKeyboardButton(text="✏️ Изменить", callback_data="booking_edit"),
            ]
        ]
    )


# ─────────────────────────────────────────────────────────────────────────────
# Хелпер: сводная карточка записи
# ─────────────────────────────────────────────────────────────────────────────

def format_booking_summary(data: dict) -> str:
    return (
        f"📋 <b>Ваша заявка:</b>\n"
        f"{'─' * 28}\n"
        f"🌸 Услуга: <b>{data.get('service', '—')}</b>\n"
        f"📅 Дата и время: <b>{data.get('date_time', '—')}</b>\n"
        f"👤 Имя: <b>{data.get('client_name', '—')}</b>\n"
        f"📞 Телефон: <b>{data.get('phone', '—')}</b>\n"
        + (f"📝 Пожелания: <b>{data.get('notes', '—')}</b>\n" if data.get('notes') else "")
        + f"{'─' * 28}"
    )


# ─────────────────────────────────────────────────────────────────────────────
# Шаг 0: Старт процесса записи
# ─────────────────────────────────────────────────────────────────────────────

@router.message(Command("booking"))
async def cmd_booking_start(message: Message, state: FSMContext) -> None:
    """Запускает FSM-диалог записи на приём."""
    await state.clear()
    await state.set_state(BookingStates.waiting_service)
    await message.answer(
        "📅 <b>Запись на приём</b>\n\n"
        "Шаг 1 из 5: Какую услугу вы хотели бы получить?\n"
        "Выберите из списка или напишите свой вариант 👇",
        reply_markup=services_keyboard(),
        parse_mode="HTML",
    )


# ─────────────────────────────────────────────────────────────────────────────
# Шаг 1: Услуга
# ─────────────────────────────────────────────────────────────────────────────

@router.message(BookingStates.waiting_service, F.text == "❌ Отмена")
async def cancel_booking(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        "❌ Запись отменена. Если захотите записаться снова — введите /booking.",
        reply_markup=ReplyKeyboardRemove(),
    )


@router.message(BookingStates.waiting_service, F.text)
async def process_service(message: Message, state: FSMContext) -> None:
    service = message.text.strip()
    if service == "🌸 Другое":
        await message.answer(
            "Пожалуйста, напишите название услуги:",
            reply_markup=cancel_keyboard(),
        )
        return  # Остаёмся в том же состоянии, ждём ввода

    await state.update_data(service=service)
    await state.set_state(BookingStates.waiting_datetime)
    await message.answer(
        f"✅ Услуга: <b>{service}</b>\n\n"
        "Шаг 2 из 5: Укажите желаемую дату и время.\n"
        "Например: <i>15 июня, 14:00</i> или <i>завтра после 16:00</i>",
        reply_markup=cancel_keyboard(),
        parse_mode="HTML",
    )


# ─────────────────────────────────────────────────────────────────────────────
# Шаг 2: Дата и время
# ─────────────────────────────────────────────────────────────────────────────

@router.message(BookingStates.waiting_datetime, F.text == "❌ Отмена")
async def cancel_at_datetime(message: Message, state: FSMContext) -> None:
    await cancel_booking(message, state)


@router.message(BookingStates.waiting_datetime, F.text)
async def process_datetime(message: Message, state: FSMContext) -> None:
    date_time = message.text.strip()
    if len(date_time) < 3:
        await message.answer("⚠️ Пожалуйста, уточните дату и время подробнее.")
        return

    await state.update_data(date_time=date_time)
    await state.set_state(BookingStates.waiting_name)
    await message.answer(
        f"✅ Дата и время: <b>{date_time}</b>\n\n"
        "Шаг 3 из 5: Как вас зовут?\n"
        "Введите ваше имя:",
        reply_markup=cancel_keyboard(),
        parse_mode="HTML",
    )


# ─────────────────────────────────────────────────────────────────────────────
# Шаг 3: Имя клиента
# ─────────────────────────────────────────────────────────────────────────────

@router.message(BookingStates.waiting_name, F.text == "❌ Отмена")
async def cancel_at_name(message: Message, state: FSMContext) -> None:
    await cancel_booking(message, state)


@router.message(BookingStates.waiting_name, F.text)
async def process_name(message: Message, state: FSMContext) -> None:
    name = message.text.strip()
    if len(name) < 2:
        await message.answer("⚠️ Пожалуйста, введите корректное имя (минимум 2 символа).")
        return

    await state.update_data(client_name=name)
    await state.set_state(BookingStates.waiting_phone)
    await message.answer(
        f"✅ Имя: <b>{name}</b>\n\n"
        "Шаг 4 из 5: Укажите ваш номер телефона для подтверждения записи.\n"
        "Например: <i>+7 999 123-45-67</i>",
        reply_markup=cancel_keyboard(),
        parse_mode="HTML",
    )


# ─────────────────────────────────────────────────────────────────────────────
# Шаг 4: Телефон
# ─────────────────────────────────────────────────────────────────────────────

@router.message(BookingStates.waiting_phone, F.text == "❌ Отмена")
async def cancel_at_phone(message: Message, state: FSMContext) -> None:
    await cancel_booking(message, state)


@router.message(BookingStates.waiting_phone, F.text)
async def process_phone(message: Message, state: FSMContext) -> None:
    phone_raw = message.text.strip()

    if not is_valid_phone(phone_raw):
        await message.answer(
            "⚠️ Не удалось распознать номер телефона.\n"
            "Пожалуйста, введите в формате: <b>+7 999 123-45-67</b> или <b>89991234567</b>",
            parse_mode="HTML",
        )
        return

    phone = normalize_phone(phone_raw)
    await state.update_data(phone=phone)
    await state.set_state(BookingStates.waiting_notes)
    await message.answer(
        f"✅ Телефон: <b>{phone}</b>\n\n"
        "Шаг 5 из 5: Есть ли особые пожелания или вопросы? (необязательно)\n"
        "Например: аллергия на косметику, первый визит и т.д.",
        reply_markup=skip_keyboard(),
        parse_mode="HTML",
    )


# ─────────────────────────────────────────────────────────────────────────────
# Шаг 5: Пожелания (опционально)
# ─────────────────────────────────────────────────────────────────────────────

@router.message(BookingStates.waiting_notes, F.text == "❌ Отмена")
async def cancel_at_notes(message: Message, state: FSMContext) -> None:
    await cancel_booking(message, state)


@router.message(BookingStates.waiting_notes, F.text.in_({"➡️ Пропустить"}))
async def skip_notes(message: Message, state: FSMContext) -> None:
    await state.update_data(notes="")
    await show_confirmation(message, state)


@router.message(BookingStates.waiting_notes, F.text)
async def process_notes(message: Message, state: FSMContext) -> None:
    await state.update_data(notes=message.text.strip())
    await show_confirmation(message, state)


# ─────────────────────────────────────────────────────────────────────────────
# Шаг 6: Подтверждение данных
# ─────────────────────────────────────────────────────────────────────────────

async def show_confirmation(message: Message, state: FSMContext) -> None:
    """Показывает итоговую карточку записи для подтверждения."""
    data = await state.get_data()
    await state.set_state(BookingStates.waiting_confirm)

    summary = format_booking_summary(data)
    await message.answer(
        f"{summary}\n\nВсё верно? Подтвердите запись:",
        reply_markup=confirm_keyboard(),
        parse_mode="HTML",
    )


@router.callback_query(BookingStates.waiting_confirm, F.data == "booking_edit")
async def edit_booking(callback: CallbackQuery, state: FSMContext) -> None:
    """Клиент хочет исправить данные — начинаем заново."""
    await callback.answer()
    await state.clear()
    await state.set_state(BookingStates.waiting_service)
    await callback.message.answer(  # type: ignore[union-attr]
        "✏️ Начнём заново. Какую услугу вы хотели бы получить?",
        reply_markup=services_keyboard(),
    )


@router.callback_query(BookingStates.waiting_confirm, F.data == "booking_confirm")
async def confirm_booking(callback: CallbackQuery, state: FSMContext) -> None:
    """
    Клиент подтвердил данные:
      1. Создаём BookingData
      2. Сохраняем в Google Sheets
      3. Уведомляем администратора
      4. Отправляем подтверждение клиенту
    """
    await callback.answer("⏳ Оформляем запись...")

    data = await state.get_data()
    await state.clear()

    user = callback.from_user
    booking = BookingData(
        user_id=user.id,
        username=user.username,
        service=data.get("service", ""),
        date_time=data.get("date_time", ""),
        client_name=data.get("client_name", ""),
        phone=data.get("phone", ""),
        notes=data.get("notes", ""),
    )

    # Сохранение в Google Sheets
    saved = await booking_service.save_booking(booking)

    # Уведомление администратора
    bot: Bot = callback.bot  # type: ignore[assignment]
    await booking_service.notify_admin(bot, booking)

    # Ответ клиенту
    if saved:
        confirmation_text = booking_service.format_client_confirmation(booking)
    else:
        # Таблица недоступна — запись всё равно ушла администратору
        confirmation_text = (
            "✅ <b>Ваша заявка принята!</b>\n\n"
            "Администратор получил уведомление и свяжется с вами для подтверждения. 💆‍♀️\n\n"
            "⚠️ Возникли технические сложности с сохранением в базу. "
            "Если мы не свяжемся в течение часа — пожалуйста, позвоните нам напрямую."
        )

    await callback.message.edit_reply_markup(reply_markup=None)  # type: ignore[union-attr]
    await callback.message.answer(  # type: ignore[union-attr]
        confirmation_text,
        parse_mode="HTML",
        reply_markup=ReplyKeyboardRemove(),
    )


# ─────────────────────────────────────────────────────────────────────────────
# Callback-обработчики для кнопок администратора
# ─────────────────────────────────────────────────────────────────────────────

@router.callback_query(F.data.startswith("booking:"))
async def admin_booking_action(callback: CallbackQuery) -> None:
    """
    Обрабатывает нажатия кнопок [✅ Подтвердить] [❌ Отменить] [🔄 Перенести]
    в сообщениях администратора.

    Формат callback_data: booking:{action}:{user_id}
    """
    if callback.from_user.id != settings.admin_chat_id:
        await callback.answer("⛔ Это действие только для администратора.", show_alert=True)
        return

    parts = callback.data.split(":")  # type: ignore[union-attr]
    if len(parts) != 3:
        await callback.answer("Некорректный формат.")
        return

    _, action, user_id_str = parts
    user_id = int(user_id_str)
    bot: Bot = callback.bot  # type: ignore[assignment]

    action_map = {
        "confirm": ("✅ Подтверждена", "✅ Ваша запись <b>подтверждена</b>! Ждём вас 🌸"),
        "cancel": ("❌ Отменена", "❌ К сожалению, ваша запись была <b>отменена</b>. Пожалуйста, свяжитесь с нами для уточнения."),
        "reschedule": ("🔄 Требует переноса", "🔄 Администратор хотел бы <b>перенести</b> вашу запись. Мы свяжемся с вами в ближайшее время."),
    }

    if action not in action_map:
        await callback.answer("Неизвестное действие.")
        return

    new_status, client_message = action_map[action]

    # Уведомляем клиента
    try:
        await bot.send_message(
            chat_id=user_id,
            text=client_message,
            parse_mode="HTML",
        )
    except Exception:
        pass  # Клиент мог заблокировать бота

    # Обновляем сообщение администратора
    original_text = callback.message.text or ""  # type: ignore[union-attr]
    await callback.message.edit_text(  # type: ignore[union-attr]
        text=original_text + f"\n\n<b>Статус: {new_status}</b>",
        reply_markup=None,
        parse_mode="HTML",
    )
    await callback.answer(f"Статус обновлён: {new_status}")
