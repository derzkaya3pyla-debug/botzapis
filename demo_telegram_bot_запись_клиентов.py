from aiogram import Bot, Dispatcher, executor, types
from aiogram.contrib.fsm_storage.memory import MemoryStorage
from aiogram.dispatcher import FSMContext
from aiogram.dispatcher.filters.state import State, StatesGroup
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
import logging
import sqlite3
from datetime import datetime, timedelta
import asyncio


# ================= CONFIG =================
import os
API_TOKEN = os.getenv("API_TOKEN")
MASTER_CHAT_ID = int(os.getenv("MASTER_CHAT_ID"))
DB_PATH = "bookings.db"

logging.basicConfig(level=logging.INFO)

bot = Bot(token=API_TOKEN)
storage = MemoryStorage()
dp = Dispatcher(bot, storage=storage)

# ================= DATABASE =================
conn = sqlite3.connect(DB_PATH)
cursor = conn.cursor()

cursor.execute("""
CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    username TEXT,
    service TEXT,
    date TEXT,
    time TEXT,
    status TEXT DEFAULT 'pending',
    confirmed INTEGER DEFAULT 0,
    remind_24 INTEGER DEFAULT 0,
    remind_1 INTEGER DEFAULT 0
)
""")
conn.commit()

# ================= STATES =================
class Booking(StatesGroup):
    service = State()
    datetime = State()
    contact = State()

# ================= KEYBOARDS =================
def start_keyboard():
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("📅 Записаться", callback_data="book"))
    return kb


def service_keyboard():
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(
        InlineKeyboardButton("💅 Маникюр", callback_data="service_Маникюр"),
        InlineKeyboardButton("👁️ Ресницы", callback_data="service_Ресницы")
    )
    kb.add(InlineKeyboardButton("⬅️ Назад", callback_data="back_start"))
    return kb


def confirm_keyboard(booking_id):
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(
        InlineKeyboardButton("✅ Подтвердить", callback_data=f"confirm|{booking_id}"),
        InlineKeyboardButton("❌ Отменить", callback_data=f"cancel|{booking_id}"),
        InlineKeyboardButton("⏰ Я опаздываю", callback_data=f"late|{booking_id}")
    )
    return kb

# ================= HANDLERS =================
@dp.message_handler(commands=["start"], state="*")
async def start(message: types.Message, state: FSMContext):
    await state.finish()
    await message.answer(
        "Привет! Я бот для записи клиентов 🖤\n\n"
        "Нажмите кнопку ниже, чтобы записаться 👇",
        reply_markup=start_keyboard()
    )


@dp.callback_query_handler(lambda c: c.data == "book")
async def choose_service(call: types.CallbackQuery):
    await call.message.edit_text("Выберите услугу:", reply_markup=service_keyboard())
    await Booking.service.set()
    await call.answer()


@dp.callback_query_handler(lambda c: c.data.startswith("service_"), state=Booking.service)
async def choose_datetime(call: types.CallbackQuery, state: FSMContext):
    service = call.data.replace("service_", "")
    await state.update_data(service=service)
    await call.message.edit_text(
        "Введите дату и время в формате:\n"
        "14:00, 25.09.2025"
    )
    await Booking.datetime.set()
    await call.answer()


@dp.message_handler(state=Booking.datetime)
async def get_datetime(message: types.Message, state: FSMContext):
    try:
        time_part, date_part = map(str.strip, message.text.split(','))
        dt = datetime.strptime(f"{date_part} {time_part}", "%d.%m.%Y %H:%M")
    except Exception:
        await message.answer("❌ Неверный формат. Пример: 14:00, 25.09.2025")
        return

    data = await state.get_data()
    service = data['service']

    cursor.execute(
        "SELECT 1 FROM bookings WHERE service=? AND date=? AND time=? AND status!='cancelled'",
        (service, date_part, time_part)
    )
    if cursor.fetchone():
        await message.answer("❌ Этот слот уже занят. Выберите другое время.")
        return

    await state.update_data(date=date_part, time=time_part)
    await message.answer("Отправьте ваш номер телефона или @username:")
    await Booking.contact.set()


@dp.message_handler(state=Booking.contact)
async def finish_booking(message: types.Message, state: FSMContext):
    data = await state.get_data()
    cursor.execute(
        """
        INSERT INTO bookings (user_id, username, service, date, time)
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            message.from_user.id,
            message.from_user.username,
            data['service'],
            data['date'],
            data['time']
        )
    )
    booking_id = cursor.lastrowid
    conn.commit()

    await bot.send_message(
        MASTER_CHAT_ID,
        (
            "📌 Новая запись!\n\n"
            f"Услуга: {data['service']}\n"
            f"Дата: {data['date']} {data['time']}\n"
            f"Клиент: @{message.from_user.username}"
        )
    )

    await message.answer(
        (
            "✅ Запись создана!\n\n"
            f"Услуга: {data['service']}\n"
            f"Дата: {data['date']} {data['time']}\n\n"
            "Подтвердите запись 👇"
        ),
        reply_markup=confirm_keyboard(booking_id)
    )

    await state.finish()

# ================= CONFIRM / CANCEL =================
@dp.callback_query_handler(lambda c: c.data.startswith("confirm|"))
async def confirm_booking(call: types.CallbackQuery):
    booking_id = int(call.data.split('|')[1])
    cursor.execute(
        "UPDATE bookings SET confirmed=1, status='confirmed' WHERE id=?",
        (booking_id,)
    )
    conn.commit()
    await call.message.edit_text(call.message.text + "\n\n✅ Подтверждено")
    await call.answer("Подтверждено")


@dp.callback_query_handler(lambda c: c.data.startswith("cancel|"))
async def cancel_booking(call: types.CallbackQuery):
    booking_id = int(call.data.split('|')[1])
    cursor.execute(
        "UPDATE bookings SET status='cancelled' WHERE id=?",
        (booking_id,)
    )
    conn.commit()

    await bot.send_message(MASTER_CHAT_ID, f"❌ Запись #{booking_id} отменена")
    await call.message.edit_text("❌ Запись отменена")
    await call.answer()


# ================= ADMIN BOOKINGS =================
@dp.message_handler(commands=["bookings"])
async def admin_bookings(message: types.Message):
    if message.from_user.id != MASTER_CHAT_ID:
        return

    cursor.execute(
        "SELECT id, service, date, time, username, status FROM bookings WHERE status!='cancelled' ORDER BY date, time"
    )
    rows = cursor.fetchall()

    if not rows:
        await message.answer("📭 Активных записей нет")
        return

    for r in rows:
        bid, service, date, time, username, status = r
        await message.answer(
            (
                f"📅 {date} — {time}\n"
                f"💅 {service}\n"
                f"👤 @{username}\n"
                f"📌 Статус: {status}"
            ),
            reply_markup=confirm_keyboard(bid)
        )


# ================= REMINDERS =================
async def reminder_loop():
    while True:
        now = datetime.now()

        cursor.execute(
            "SELECT id, user_id, service, date, time FROM bookings WHERE confirmed=1 AND status='confirmed'"
        )
        for bid, user_id, service, date, time in cursor.fetchall():
            dt = datetime.strptime(f"{date} {time}", "%d.%m.%Y %H:%M")

            if 0 < (dt - now).total_seconds() <= 3600:
                await bot.send_message(
                    user_id,
                    (
                        "⏰ Напоминание!\n\n"
                        f"У вас запись на {service}\n"
                        f"Дата: {date} {time}\n\n"
                        "Адрес: уточните у мастера"
                    )
                )
        await asyncio.sleep(300)


async def on_startup(dp):
    asyncio.create_task(reminder_loop())


if __name__ == "__main__":
    executor.start_polling(dp, skip_updates=True, on_startup=on_startup)
