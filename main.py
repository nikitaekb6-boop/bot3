import asyncio  # Исправлено: с маленькой буквы
import logging
import csv
import os
import sqlite3
from datetime import datetime, timedelta
from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import StatesGroup, State
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery, FSInputFile

# --- КЛАСС БАЗЫ ДАННЫХ ---

class Database:
    def __init__(self, db_file):
        self.connection = sqlite3.connect(db_file, check_same_thread=False)
        self.cursor = self.connection.cursor()
        self.create_tables()
        self.patch_database() 

    def create_tables(self):
        with self.connection:
            self.cursor.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    user_id INTEGER PRIMARY KEY,
                    username TEXT,
                    balance REAL DEFAULT 0.0,
                    priority INTEGER DEFAULT 0,
                    total_numbers INTEGER DEFAULT 0,
                    is_banned INTEGER DEFAULT 0
                )
            """)
            self.cursor.execute("""
                CREATE TABLE IF NOT EXISTS tariffs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT,
                    price REAL,
                    duration_min INTEGER DEFAULT 25,
                    is_active INTEGER DEFAULT 1
                )
            """)
            self.cursor.execute("""
                CREATE TABLE IF NOT EXISTS numbers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    phone TEXT,
                    tariff_id TEXT,
                    status TEXT DEFAULT 'Ожидание', 
                    is_priority INTEGER DEFAULT 0,
                    created_at TIMESTAMP,
                    started_at TIMESTAMP,
                    finished_at TIMESTAMP,
                    FOREIGN KEY (user_id) REFERENCES users (user_id)
                )
            """)
            self.cursor.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
            self.cursor.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('priority_price', '5.0')")
            self.cursor.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('priority_name', 'ПРИОРИТЕТ')")

            self.cursor.execute("SELECT COUNT(*) FROM tariffs")
            if self.cursor.fetchone()[0] == 0:
                default_tariffs = [('ХОЛД', 16.0, 60, 1), ('БХ', 7.0, 15, 1), ('БХУШКА', 8.0, 30, 1)]
                self.cursor.executemany(
                    "INSERT INTO tariffs (name, price, duration_min, is_active) VALUES (?, ?, ?, ?)", 
                    default_tariffs
                )

    def patch_database(self):
        try: self.cursor.execute("ALTER TABLE users ADD COLUMN is_banned INTEGER DEFAULT 0")
        except: pass
        try: self.cursor.execute("ALTER TABLE tariffs ADD COLUMN is_active INTEGER DEFAULT 1")
        except: pass
        try: self.cursor.execute("ALTER TABLE numbers ADD COLUMN is_priority INTEGER DEFAULT 0")
        except: pass

    def toggle_ban(self, user_id, ban_status):
        with self.connection:
            self.cursor.execute("UPDATE users SET is_banned = ? WHERE user_id = ?", (ban_status, user_id))

    def is_user_banned(self, user_id):
        res = self.cursor.execute("SELECT is_banned FROM users WHERE user_id = ?", (user_id,)).fetchone()
        return res and res[0] == 1

    def toggle_tariff_status(self, tariff_id):
        with self.connection:
            self.cursor.execute("UPDATE tariffs SET is_active = 1 - is_active WHERE id = ?", (tariff_id,))

    def get_active_tariffs(self):
        return self.cursor.execute("SELECT id, name, price, duration_min FROM tariffs WHERE is_active = 1").fetchall()

    def get_all_tariffs_admin(self):
        return self.cursor.execute("SELECT id, name, price, duration_min, is_active FROM tariffs").fetchall()

    def get_priority_settings(self):
        price = self.cursor.execute("SELECT value FROM settings WHERE key = 'priority_price'").fetchone()
        name = self.cursor.execute("SELECT value FROM settings WHERE key = 'priority_name'").fetchone()
        return (float(price[0]) if price else 5.0, name[0] if name else "ПРИОРИТЕТ")

    def set_priority_price(self, price):
        with self.connection:
            self.cursor.execute("UPDATE settings SET value = ? WHERE key = 'priority_price'", (str(price),))

    def set_priority_name(self, name):
        with self.connection:
            self.cursor.execute("UPDATE settings SET value = ? WHERE key = 'priority_name'", (str(name),))

    def add_user(self, user_id, username):
        with self.connection:
            self.cursor.execute("INSERT OR IGNORE INTO users (user_id, username) VALUES (?, ?)", (user_id, username))
            self.cursor.execute("UPDATE users SET username = ? WHERE user_id = ?", (username, user_id))

    def get_user_stats(self, user_id):
        res = self.cursor.execute("SELECT total_numbers, balance FROM users WHERE user_id = ?", (user_id,)).fetchone()
        return res if res else (0, 0.0)

    def get_all_users_ids(self):
        res = self.cursor.execute("SELECT user_id FROM users").fetchall()
        return [row[0] for row in res]

    def is_admin(self, user_id):
        res = self.cursor.execute("SELECT priority FROM users WHERE user_id = ?", (user_id,)).fetchone()
        return res and res[0] >= 1
    
    def add_admin(self, user_id):
        with self.connection:
            self.cursor.execute("INSERT OR IGNORE INTO users (user_id, priority) VALUES (?, 1)", (user_id,))
            self.cursor.execute("UPDATE users SET priority = 1 WHERE user_id = ?", (user_id,))

    def remove_admin(self, user_id):
        with self.connection:
            self.cursor.execute("UPDATE users SET priority = 0 WHERE user_id = ?", (user_id,))

    def get_admins_list(self):
        return self.cursor.execute("SELECT user_id, username FROM users WHERE priority >= 1").fetchall()

    def update_tariff_full(self, tariff_id, new_name, new_price, new_duration):
        with self.connection:
            self.cursor.execute(
                "UPDATE tariffs SET name = ?, price = ?, duration_min = ? WHERE id = ?", 
                (new_name, new_price, new_duration, tariff_id)
            )

    def add_number(self, user_id, phone, tariff_id, is_priority=0):
        with self.connection:
            now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            self.cursor.execute(
                "INSERT INTO numbers (user_id, phone, tariff_id, status, is_priority, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, phone, str(tariff_id), 'Ожидание', is_priority, now)
            )
            self.cursor.execute("UPDATE users SET total_numbers = total_numbers + 1 WHERE user_id = ?", (user_id,))

    def get_queue_count(self):
        res = self.cursor.execute("SELECT COUNT(*) FROM numbers WHERE status = 'Ожидание'").fetchone()
        return res[0] if res else 0

    def clear_all_queue(self):
        with self.connection:
            self.cursor.execute("DELETE FROM numbers WHERE status = 'Ожидание'")

    def get_next_number_from_queue(self):
        return self.cursor.execute("""
            SELECT n.id, n.phone, n.user_id, u.username, n.is_priority 
            FROM numbers n 
            LEFT JOIN users u ON n.user_id = u.user_id 
            WHERE n.status = 'Ожидание' 
            ORDER BY n.is_priority DESC, n.created_at ASC LIMIT 1
        """).fetchone()

    def set_number_vstal(self, number_id):
        with self.connection:
            now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            self.cursor.execute("UPDATE numbers SET status = 'В работе', started_at = ? WHERE id = ?", (now, number_id))
            res = self.cursor.execute("SELECT user_id FROM numbers WHERE id = ?", (number_id,)).fetchone()
            return res[0] if res else None

    def set_number_slet(self, number_id):
        with self.connection:
            res = self.cursor.execute("""
                SELECT n.started_at, n.user_id, t.duration_min 
                FROM numbers n 
                JOIN tariffs t ON n.tariff_id = t.id 
                WHERE n.id = ?
            """, (number_id,)).fetchone()
            
            if not res or not res[0]: return None
            
            start_time = datetime.strptime(str(res[0]).split('.')[0], '%Y-%m-%d %H:%M:%S')
            target_dur = res[2]
            diff_seconds = (datetime.now() - start_time).total_seconds()
            minutes = int(diff_seconds // 60)
            seconds = int(diff_seconds % 60)
            
            time_str = f"{minutes}м {seconds}с"
            final_status = f"ОТСТОЯЛ ({time_str})" if minutes >= target_dur else f"СЛЕТ ({time_str})"
            finish_now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            
            self.cursor.execute("UPDATE numbers SET status = ?, finished_at = ? WHERE id = ?", (final_status, finish_now, number_id))
            return {"user_id": res[1], "status": final_status, "time": time_str}

    def delete_number_with_error(self, number_id):
        with self.connection:
            res = self.cursor.execute("SELECT user_id FROM numbers WHERE id = ?", (number_id,)).fetchone()
            self.cursor.execute("DELETE FROM numbers WHERE id = ?", (number_id,))
            return res[0] if res else None

    def get_user_archive(self, user_id):
        return self.cursor.execute("""
            SELECT n.phone, n.status, n.finished_at, t.name
            FROM numbers n
            LEFT JOIN tariffs t ON n.tariff_id = t.id
            WHERE n.user_id = ? AND (n.status LIKE 'ОТСТОЯЛ%' OR n.status LIKE 'СЛЕТ%')
            ORDER BY n.id DESC LIMIT 15
        """, (user_id,)).fetchall()

    def get_all_numbers_raw(self):
        return self.cursor.execute("""
            SELECT n.id, n.phone, u.username, n.status, t.name, n.created_at, n.finished_at
            FROM numbers n 
            LEFT JOIN users u ON n.user_id = u.user_id
            LEFT JOIN tariffs t ON n.tariff_id = t.id
            ORDER BY n.created_at DESC
        """).fetchall()

    def get_all_numbers_limit(self, limit=10):
        return self.cursor.execute("""
            SELECT n.phone, u.username, n.status, t.name 
            FROM numbers n
            LEFT JOIN users u ON n.user_id = u.user_id
            LEFT JOIN tariffs t ON n.tariff_id = t.id
            ORDER BY n.created_at DESC
            LIMIT ?
        """, (limit,)).fetchall()

    def get_user_position(self, user_id):
        target = self.cursor.execute("""
            SELECT created_at, is_priority 
            FROM numbers 
            WHERE user_id = ? AND status = 'Ожидание' 
            ORDER BY is_priority DESC, created_at ASC LIMIT 1
        """, (user_id,)).fetchone()
        
        if not target: return None
            
        t_created, t_priority = target

        if t_priority == 1:
            res = self.cursor.execute("""
                SELECT COUNT(*) FROM numbers 
                WHERE status = 'Ожидание' AND is_priority = 1 AND created_at < ?
            """, (t_created,)).fetchone()
        else:
            res = self.cursor.execute("""
                SELECT COUNT(*) FROM numbers 
                WHERE status = 'Ожидание' AND (is_priority = 1 OR (is_priority = 0 AND created_at < ?))
            """, (t_created,)).fetchone()
            
        return res[0] + 1 if res else 1

# --- КОНФИГУРАЦИЯ БОТА ---

TOKEN = "8168150477:AAGX0s9L3KTIBB0X-wuFke7AIVUPcXaBigU"
ADMIN_IDS = [8260066747] 

bot = Bot(token=TOKEN)
dp = Dispatcher()
db = Database("bot_database.db")

class Form(StatesGroup):
    waiting_for_number = State()
    waiting_for_new_admin_id = State()
    waiting_for_broadcast_text = State()
    waiting_for_tariff_price = State()
    waiting_for_reply_text = State()
    waiting_for_tariff_name = State()
    waiting_for_tariff_duration = State()
    waiting_for_priority_price = State()
    waiting_for_priority_name = State()
    waiting_for_ban_id = State()

# --- КЛАВИАТУРЫ ---

def get_main_menu():
    buttons = [
        [InlineKeyboardButton(text="Сдать КЗ номер 😁", callback_data="give_number")],
        [InlineKeyboardButton(text="Текущая очередь", callback_data="queue"),
         InlineKeyboardButton(text="Архив", callback_data="archive")],
        [InlineKeyboardButton(text="Мой профиль", callback_data="profile")],
        [InlineKeyboardButton(text="Техподдержка", url="https://t.me/magic_work_official")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def get_admin_keyboard(is_super_admin: bool):
    buttons = [
        [InlineKeyboardButton(text="🚀 ВЗЯТЬ НОМЕР", callback_data="admin_take_fast")],
        [InlineKeyboardButton(text="📂 База номеров", callback_data="admin_base")],
        [InlineKeyboardButton(text="⚙️ Управление тарифами", callback_data="admin_tariffs")]
    ]
    if is_super_admin:
        buttons.append([InlineKeyboardButton(text="⭐ Настройка Приоритета", callback_data="admin_edit_priority")])
        buttons.append([InlineKeyboardButton(text="🚫 Управление банами", callback_data="admin_ban_menu")])
        buttons.append([InlineKeyboardButton(text="📊 Сколько очереди", callback_data="admin_count_queue"),
                        InlineKeyboardButton(text="🗑 Очистить очередь", callback_data="admin_clear_queue_start")])
        buttons.append([InlineKeyboardButton(text="📢 Рассылка", callback_data="admin_broadcast")])
        buttons.append([
            InlineKeyboardButton(text="➕ Добавить оператора", callback_data="admin_add_new"),
            InlineKeyboardButton(text="➖ Снять оператора", callback_data="admin_remove_start")
        ])
        buttons.append([InlineKeyboardButton(text="📋 Список админов", callback_data="admin_list")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

# --- ОБРАБОТЧИКИ ---

@dp.message(Command("start"))
async def start_cmd(message: types.Message):
    if db.is_user_banned(message.from_user.id): return
    db.add_user(message.from_user.id, message.from_user.username)
    await message.answer("👋 Приветствуем в Magic Work Team!", reply_markup=get_main_menu())

@dp.callback_query(F.data == "give_number")
async def choose_tariff(callback: CallbackQuery):
    if db.is_user_banned(callback.from_user.id): return
    tariffs = db.get_active_tariffs()
    p_price, p_name = db.get_priority_settings()
    
    if not tariffs:
        return await callback.answer("❌ На данный момент нет доступных тарифов.", show_alert=True)

    buttons = []
    for t in tariffs:
        buttons.append([InlineKeyboardButton(text=f"{t[1]} ({t[3]}м/${t[2]})", callback_data=f"tariff_{t[0]}_0")])
        total_p_price = t[2] + p_price
        buttons.append([InlineKeyboardButton(text=f"⭐ {p_name} (${total_p_price})", callback_data=f"tariff_{t[0]}_1")])
    
    buttons.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="back_to_main")])
    await callback.message.edit_text("Выберите тип сдачи номера:", reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))

@dp.callback_query(F.data == "admin_ban_menu")
async def admin_ban_menu(callback: CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS: return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🚫 Забанить по ID", callback_data="ban_user_start")],
        [InlineKeyboardButton(text="✅ Разбанить по ID", callback_data="unban_user_start")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="admin_panel_back")]
    ])
    await callback.message.edit_text("Управление доступом пользователей:", reply_markup=kb)

@dp.callback_query(F.data.in_(["ban_user_start", "unban_user_start"]))
async def ban_id_step(callback: CallbackQuery, state: FSMContext):
    action = "заблокировать" if callback.data == "ban_user_start" else "разблокировать"
    await state.update_data(ban_action=callback.data)
    await state.set_state(Form.waiting_for_ban_id)
    await callback.message.edit_text(f"Введите Telegram ID пользователя, которого нужно {action}:")

@dp.message(Form.waiting_for_ban_id)
async def process_ban_id(message: types.Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS: return
    data = await state.get_data()
    if not message.text.isdigit():
        return await message.answer("ID должен состоять только из цифр.")
    
    user_id = int(message.text)
    if data['ban_action'] == "ban_user_start":
        db.toggle_ban(user_id, 1)
        await message.answer(f"✅ Пользователь `{user_id}` заблокирован.")
    else:
        db.toggle_ban(user_id, 0)
        await message.answer(f"✅ Пользователь `{user_id}` разблокирован.")
    await state.clear()

@dp.callback_query(F.data == "admin_tariffs")
async def admin_tariffs_list(callback: CallbackQuery):
    tariffs = db.get_all_tariffs_admin()
    buttons = []
    for t in tariffs:
        status_emo = "🟢" if t[4] == 1 else "🔴"
        buttons.append([InlineKeyboardButton(text=f"{status_emo} {t[1]} (${t[2]})", callback_data=f"manage_t_{t[0]}")])
    
    buttons.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="admin_panel_back")])
    await callback.message.edit_text("Управление тарифами (🟢 - Открыт, 🔴 - Закрыт):", reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))

@dp.callback_query(F.data.startswith("manage_t_"))
async def manage_single_tariff(callback: CallbackQuery):
    t_id = callback.data.split("_")[2]
    if callback.from_user.id in ADMIN_IDS:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔄 Сменить статус (Откр/Закр)", callback_data=f"toggle_t_{t_id}")],
            [InlineKeyboardButton(text="✏️ Редактировать данные", callback_data=f"edit_t_{t_id}")],
            [InlineKeyboardButton(text="⬅️ Назад", callback_data="admin_tariffs")]
        ])
        await callback.message.edit_text("Выберите действие для тарифа:", reply_markup=kb)
    else:
        await admin_edit_tariff_name_step(callback, None)

@dp.callback_query(F.data.startswith("toggle_t_"))
async def toggle_tariff_exec(callback: CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS: return
    t_id = callback.data.split("_")[2]
    db.toggle_tariff_status(t_id)
    await callback.answer("Статус тарифа изменен")
    await admin_tariffs_list(callback)

@dp.message(Command("admin"))
async def admin_panel_cmd(message: types.Message):
    user_id = message.from_user.id
    is_super = user_id in ADMIN_IDS
    if is_super or db.is_admin(user_id):
        await message.answer("🔧 **Админ-панель**", reply_markup=get_admin_keyboard(is_super), parse_mode="Markdown")
    else:
        await message.answer("❌ У вас нет прав доступа.")

@dp.callback_query(F.data == "back_to_main")
async def back_to_main(callback: CallbackQuery):
    if db.is_user_banned(callback.from_user.id): return
    await callback.message.edit_text("👋 Приветствуем в Magic Work Team!", reply_markup=get_main_menu())

@dp.callback_query(F.data.startswith("tariff_"))
async def enter_number(callback: CallbackQuery, state: FSMContext):
    if db.is_user_banned(callback.from_user.id): return
    data = callback.data.split("_")
    await state.update_data(tariff_id=data[1], is_priority=int(data[2]))
    await state.set_state(Form.waiting_for_number)
    await callback.message.edit_text("✏️ Введите номер (начинается с +7 или 8):")

@dp.message(Form.waiting_for_number)
async def process_number_input(message: types.Message, state: FSMContext):
    phone = message.text.strip()
    data = await state.get_data()
    db.add_number(message.from_user.id, phone, data['tariff_id'], data['is_priority'])
    
    _, p_name = db.get_priority_settings()
    text = "✅ Номер добавлен в очередь!"
    if data['is_priority']:
        text = f"⭐ **{p_name} номер добавлен в начало очереди!**"
        
    await message.answer(text, reply_markup=get_main_menu(), parse_mode="Markdown")
    
    for admin_id in ADMIN_IDS:
        try:
            alert = f"🔔 **СРОЧНО: {p_name}!**\n" if data['is_priority'] else "🔔 **Новый номер!**\n"
            await bot.send_message(admin_id, f"{alert}📞 `{phone}`\nНажмите /number", parse_mode="Markdown")
        except: pass
    await state.clear()

@dp.callback_query(F.data == "admin_edit_priority")
async def edit_priority_start(callback: CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS: return
    price, name = db.get_priority_settings()
    text = (f"⚙️ **Настройки приоритетного режима**\n\n"
            f"🏷 Название: **{name}**\n"
            f"💰 Наценка: **${price}**\n\n"
            f"Что вы хотите изменить?")
    buttons = [
        [InlineKeyboardButton(text="Изменить Название", callback_data="adm_pri_name")],
        [InlineKeyboardButton(text="Изменить Наценку", callback_data="adm_pri_price")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="admin_panel_back")]
    ]
    await callback.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons), parse_mode="Markdown")

@dp.callback_query(F.data == "adm_pri_name")
async def edit_pri_name_step(callback: CallbackQuery, state: FSMContext):
    await state.set_state(Form.waiting_for_priority_name)
    await callback.message.edit_text("Введите новое название для приоритета:", 
                                     reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Отмена", callback_data="admin_edit_priority")]]))

@dp.message(Form.waiting_for_priority_name)
async def process_pri_name(message: types.Message, state: FSMContext):
    db.set_priority_name(message.text.strip())
    await state.clear()
    await message.answer(f"✅ Название изменено на: **{message.text}**", parse_mode="Markdown")
    await admin_panel_cmd(message)

@dp.callback_query(F.data == "adm_pri_price")
async def edit_pri_price_step(callback: CallbackQuery, state: FSMContext):
    await state.set_state(Form.waiting_for_priority_price)
    await callback.message.edit_text("Введите новую сумму наценки:", 
                                     reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Отмена", callback_data="admin_edit_priority")]]))

@dp.message(Form.waiting_for_priority_price)
async def process_pri_price(message: types.Message, state: FSMContext):
    try:
        new_price = float(message.text.replace(',', '.'))
        db.set_priority_price(new_price)
        await state.clear()
        await message.answer(f"✅ Наценка обновлена: **${new_price}**", parse_mode="Markdown")
        await admin_panel_cmd(message)
    except ValueError:
        await message.answer("❌ Введите число!")

@dp.message(Command("number"))
@dp.callback_query(F.data == "admin_take_fast")
async def get_number_handler(event: types.Message | types.CallbackQuery):
    user_id = event.from_user.id
    if user_id not in ADMIN_IDS and not db.is_admin(user_id): return

    number = db.get_next_number_from_queue()
    if not number:
        text = "📭 **Очередь пуста.**"
        if isinstance(event, types.Message): await event.answer(text, parse_mode="Markdown")
        else: await event.answer("Очередь пуста", show_alert=True)
        return

    n_id, phone, u_id, username, is_prio = number
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Встал", callback_data=f"vstal_{n_id}"),
         InlineKeyboardButton(text="❌ Слет / Отстоял", callback_data=f"slet_{n_id}")],
        [InlineKeyboardButton(text="💬 Ответить", callback_data=f"reply_{n_id}"),
         InlineKeyboardButton(text="⏭ Ошибка / Удалить", callback_data=f"err_{n_id}")]
    ])
    
    _, p_name = db.get_priority_settings()
    prio_label = f"⭐ [{p_name}] " if is_prio else ""
    text = f"{prio_label}📱 **Номер:** `{phone}`\n👤 От: @{username or 'User'} (ID: `{u_id}`)"
    
    if isinstance(event, types.Message): 
        await event.answer(text, reply_markup=kb, parse_mode="Markdown")
    else: 
        await event.message.answer(text, reply_markup=kb, parse_mode="Markdown")
        await event.answer()

@dp.callback_query(F.data == "profile")
async def show_profile(callback: CallbackQuery):
    if db.is_user_banned(callback.from_user.id): return
    stats = db.get_user_stats(callback.from_user.id)
    text = (f"👤 **Профиль:** @{callback.from_user.username or 'User'}\n"
            f"🆔 ID: `{callback.from_user.id}`\n\n"
            f"📊 Сдано номеров: **{stats[0]}**\n"
            f"💰 Баланс: **${stats[1]}**")
    await callback.message.edit_text(text, reply_markup=get_main_menu(), parse_mode="Markdown")

@dp.callback_query(F.data == "archive")
async def show_archive(callback: CallbackQuery):
    if db.is_user_banned(callback.from_user.id): return
    data = db.get_user_archive(callback.from_user.id)
    text = "📂 **История (последние 15):**\n\n" if data else "📂 Ваш архив пуст."
    if data:
        for i in data:
            emo = "✅" if "ОТСТОЯЛ" in i[1] else "❌"
            text += f"{emo} `{i[0]}` | {i[3]} | {i[1]}\n"
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад", callback_data="back_to_main")]])
    await callback.message.edit_text(text, reply_markup=kb, parse_mode="Markdown")

@dp.callback_query(F.data == "admin_panel_back")
async def back_adm(callback: CallbackQuery):
    is_super = callback.from_user.id in ADMIN_IDS
    if is_super or db.is_admin(callback.from_user.id):
        await callback.message.edit_text("🔧 **Админ-панель**", reply_markup=get_admin_keyboard(is_super))

@dp.callback_query(F.data == "admin_count_queue")
async def admin_count_queue(callback: CallbackQuery):
    count = db.get_queue_count()
    await callback.answer(f"🔢 Всего номеров в ожидании: {count}", show_alert=True)

@dp.callback_query(F.data == "admin_clear_queue_start")
async def admin_clear_queue_confirm(callback: CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS: return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⚠️ ДА, ОЧИСТИТЬ", callback_data="admin_clear_queue_confirm")],
        [InlineKeyboardButton(text="❌ ОТМЕНА", callback_data="admin_panel_back")]
    ])
    await callback.message.edit_text("❗ Вы уверены, что хотите полностью очистить текущую очередь?", reply_markup=kb)

@dp.callback_query(F.data == "admin_clear_queue_confirm")
async def admin_clear_queue_exec(callback: CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS: return
    db.clear_all_queue()
    await callback.answer("✅ Очередь полностью очищена!", show_alert=True)
    await back_adm(callback)

@dp.callback_query(F.data.startswith("edit_t_"))
async def admin_edit_tariff_name_step(callback: CallbackQuery, state: FSMContext):
    await state.update_data(edit_t_id=callback.data.split("_")[2])
    await state.set_state(Form.waiting_for_tariff_name)
    await callback.message.edit_text("Введите НОВОЕ НАЗВАНИЕ для тарифа:", 
                                     reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Отмена", callback_data="admin_tariffs")]]))

@dp.message(Form.waiting_for_tariff_name)
async def process_tariff_name(message: types.Message, state: FSMContext):
    await state.update_data(new_name=message.text)
    await state.set_state(Form.waiting_for_tariff_price)
    await message.answer(f"Название '{message.text}' принято. Введите НОВУЮ ЦЕНУ:")

@dp.message(Form.waiting_for_tariff_price)
async def process_tariff_price(message: types.Message, state: FSMContext):
    try:
        await state.update_data(new_price=float(message.text.replace(',', '.')))
        await state.set_state(Form.waiting_for_tariff_duration)
        await message.answer("Введите ВРЕМЯ ОТСТОЙКИ (мин):")
    except: await message.answer("❌ Введите число!")

@dp.message(Form.waiting_for_tariff_duration)
async def process_tariff_final(message: types.Message, state: FSMContext):
    try:
        new_dur = int(message.text)
        data = await state.get_data()
        db.update_tariff_full(data['edit_t_id'], data['new_name'], data['new_price'], new_dur)
        await state.clear()
        await message.answer("✅ Тариф обновлен!", reply_markup=get_admin_keyboard(message.from_user.id in ADMIN_IDS))
    except: await message.answer("❌ Введите целое число!")

@dp.callback_query(F.data == "admin_list")
async def show_admins(callback: CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS: return
    admins = db.get_admins_list()
    text = "📋 **Список операторов:**\n\n" + ("Список пуст." if not admins else "\n".join([f"ID: `{a[0]}` | @{a[1] or 'n/a'}" for a in admins]))
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Назад", callback_data="admin_panel_back")]])
    await callback.message.edit_text(text, reply_markup=kb, parse_mode="Markdown")

@dp.callback_query(F.data == "admin_add_new")
async def admin_add_start(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id not in ADMIN_IDS: return
    await state.set_state(Form.waiting_for_new_admin_id)
    await callback.message.edit_text("Введите Telegram ID нового оператора:", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Отмена", callback_data="admin_panel_back")]]))

@dp.message(Form.waiting_for_new_admin_id)
async def process_admin_add(message: types.Message, state: FSMContext):
    if message.text.isdigit():
        db.add_admin(int(message.text))
        await message.answer(f"✅ Оператор `{message.text}` добавлен!", reply_markup=get_admin_keyboard(True), parse_mode="Markdown")
    else: await message.answer("❌ ID должен быть числом.")
    await state.clear()

@dp.callback_query(F.data.startswith("rem_adm_"))
async def process_rem_admin(callback: CallbackQuery):
    db.remove_admin(int(callback.data.split("_")[2]))
    await callback.answer("Оператор снят", show_alert=True)
    await admin_list_manual(callback)

async def admin_list_manual(callback: CallbackQuery):
    admins = db.get_admins_list()
    if not admins:
        return await callback.message.edit_text("Список пуст", reply_markup=get_admin_keyboard(True))
    kb = [[InlineKeyboardButton(text=f"❌ {a[1] or a[0]}", callback_data=f"rem_adm_{a[0]}")] for a in admins]
    kb.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="admin_panel_back")])
    await callback.message.edit_text("Выберите кого снять:", reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))

@dp.callback_query(F.data.startswith("vstal_"))
async def action_vstal(callback: CallbackQuery):
    n_id = callback.data.split("_")[1]
    u_id = db.set_number_vstal(n_id)
    if u_id:
        try: await bot.send_message(u_id, "ℹ️ Ваш номер взят в работу оператором.")
        except: pass
    new_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏁 Завершить", callback_data=f"slet_{n_id}")],
        [InlineKeyboardButton(text="💬 Ответить", callback_data=f"reply_{n_id}"),
         InlineKeyboardButton(text="⏭ Ошибка", callback_data=f"err_{n_id}")]
    ])
    await callback.message.edit_reply_markup(reply_markup=new_kb)
    await callback.answer("В работе")

@dp.callback_query(F.data.startswith("slet_"))
async def action_slet(callback: CallbackQuery):
    res = db.set_number_slet(callback.data.split("_")[1])
    if res:
        try: await bot.send_message(res['user_id'], f"🏁 Завершено: **{res['status']}**", parse_mode="Markdown")
        except: pass
        await callback.message.edit_text(f"🏁 Завершено: **{res['status']}**", parse_mode="Markdown")
    else: await callback.answer("Ошибка")

@dp.callback_query(F.data.startswith("err_"))
async def action_error(callback: CallbackQuery):
    u_id = db.delete_number_with_error(callback.data.split("_")[1])
    if u_id:
        try: await bot.send_message(u_id, "⚠️ Номер удален (ошибка).")
        except: pass
    await callback.message.edit_text("❌ Номер удален.")

@dp.callback_query(F.data.startswith("reply_"))
async def start_reply(callback: CallbackQuery, state: FSMContext):
    res = db.connection.execute("SELECT user_id, phone FROM numbers WHERE id = ?", (callback.data.split("_")[1],)).fetchone()
    if res:
        await state.update_data(reply_to_user_id=res[0], reply_to_phone=res[1])
        await state.set_state(Form.waiting_for_reply_text)
        await callback.message.answer(f"💬 Ответ по номеру {res[1]}:", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Отмена", callback_data="admin_panel_back")]]))
    await callback.answer()

@dp.message(Form.waiting_for_reply_text)
async def process_reply_send(message: types.Message, state: FSMContext):
    data = await state.get_data()
    try:
        await bot.send_message(data['reply_to_user_id'], f"🔔 **Ответ по номеру {data['reply_to_phone']}:**", parse_mode="Markdown")
        await message.copy_to(data['reply_to_user_id'])
        await message.answer("✅ Отправлено")
    except: await message.answer("❌ Ошибка")
    await state.clear()

@dp.callback_query(F.data == "admin_broadcast")
async def start_broadcast(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id not in ADMIN_IDS: return
    await state.set_state(Form.waiting_for_broadcast_text)
    await callback.message.edit_text("📢 Текст рассылки:", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Отмена", callback_data="admin_panel_back")]]))

@dp.message(Form.waiting_for_broadcast_text)
async def process_broadcast(message: types.Message, state: FSMContext):
    users = db.get_all_users_ids()
    count = 0
    for u_id in users:
        try:
            await message.copy_to(u_id)
            count += 1
            await asyncio.sleep(0.05)
        except: pass
    await state.clear()
    await message.answer(f"🏁 Получили: {count}")

@dp.callback_query(F.data == "admin_base")
async def show_base(callback: CallbackQuery):
    nums = db.get_all_numbers_limit(10)
    text = "📂 **Последние 10:**\n" + "\n".join([f"{n[0]} | @{n[1]} | {n[2]} | {n[3]}" for n in nums])
    kb = [[InlineKeyboardButton(text="Скачать TXT", callback_data="csv")], [InlineKeyboardButton(text="Назад", callback_data="admin_panel_back")]]
    await callback.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=kb), parse_mode="Markdown")

@dp.callback_query(F.data == "csv")
async def down_csv(callback: CallbackQuery):
    data = db.get_all_numbers_raw()
    path = "base.txt"
    with open(path, "w", encoding="utf-8") as f:
        f.write("ID | Номер | Пользователь | Статус | Тариф | Создан | Завершен\n" + "-"*50 + "\n")
        for row in data: f.write(" | ".join(map(str, row)) + "\n")
    await callback.message.answer_document(FSInputFile(path), caption="📂 База (TXT)")
    if os.path.exists(path): os.remove(path)

@dp.callback_query(F.data == "queue")
async def show_current_queue(callback: CallbackQuery):
    if db.is_user_banned(callback.from_user.id): return
    user_id = callback.from_user.id
    total_count = db.get_queue_count()
    user_pos = db.get_user_position(user_id)
    user_numbers_count = db.cursor.execute("SELECT COUNT(*) FROM numbers WHERE user_id = ? AND status = 'Ожидание'", (user_id,)).fetchone()[0]
    
    text = f"📊 **Статус очереди**\n\n🔢 Всего номеров в ожидании: **{total_count}**\n"
    if user_numbers_count > 0:
        text += f"👤 Ваших номеров в очереди: **{user_numbers_count}**\n📍 Позиция ближайшего номера: **{user_pos}-й**\n\n⏳ Ожидайте уведомления."
    else:
        text += "\n📭 Ваших номеров сейчас нет в очереди."

    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Сдать номер 😁", callback_data="give_number")],[InlineKeyboardButton(text="⬅️ Назад", callback_data="back_to_main")]])
    await callback.message.edit_text(text, reply_markup=kb, parse_mode="Markdown")

# --- ЗАПУСК ---
async def main():
    logging.basicConfig(level=logging.INFO)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())