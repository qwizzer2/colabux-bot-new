import os
import asyncio
import sqlite3
import logging
import random
import string
import base64
from datetime import datetime, timedelta

import aiohttp

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import Message, CallbackQuery, FSInputFile
from aiogram.utils.keyboard import ReplyKeyboardBuilder, InlineKeyboardBuilder

# ================= КОНФИГУРАЦИЯ =================
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN") or "9294548499:AAEzZ5rYgb073vfsMFvnvEPzHU4Pa4oyc6E"
MGRAM_API_KEY = os.getenv("MGRAM_API_KEY") or "4f09f4392750c1dacd27247cfb9b8ee0339906a3c284afcd22bf0e1fc8c50a41"
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "")
GITHUB_DB_REPO = os.getenv("GITHUB_DB_REPO", "")  # например: qwizzer2/colabux-db

BOT_USERNAME = "@colayo_robuxbot"
CHANNEL_USERNAME = "@Salevyha_KarminHalo"
ADMIN_USERNAME = "colayo"
DB_NAME = "colabux.db"
# ================================================

logging.basicConfig(level=logging.INFO)

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

# ================= MGRAM SDK (безопасная инициализация) =================
mgram_gate = None
try:
    from mgram_sdk import AsyncMgram
    from mgram_sdk.aiogram import MgramGate

    _mgram = AsyncMgram(MGRAM_API_KEY)
    mgram_gate = MgramGate(
        _mgram,
        text="Выполните задание спонсора, чтобы продолжить:",
        check_text="✅ Проверить",
        skip_ttl=900,
        skip_commands=("/help", "/privacy", "/start", "/addbalance", "/subbalance", "/deduct", "/addcode", "/topups", "/withdrawals", "/backup", "/restore")
    )
    mgram_gate.setup(dp)
    logging.info("MGRAM SDK успешно инициализирован.")
except Exception as e:
    logging.warning(f"MGRAM SDK не подключён (бот работает без блокировки): {e}")

# ================= БАЗА ДАННЫХ =================
def db_connect():
    conn = sqlite3.connect(DB_NAME, timeout=15)
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn

def init_db():
    conn = db_connect()
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            telegram_id INTEGER PRIMARY KEY,
            nickname TEXT,
            profile_id INTEGER UNIQUE,
            balance REAL DEFAULT 0,
            ref_code TEXT UNIQUE,
            referrer_id INTEGER DEFAULT NULL,
            used_ref_bonus REAL DEFAULT 0,
            admin_bonus_given INTEGER DEFAULT 0,
            username TEXT,
            last_ad_reward TEXT DEFAULT NULL
        )
    """)

    cur.execute("PRAGMA table_info(users)")
    existing_cols = {row[1] for row in cur.fetchall()}
    needed_cols = {
        "ref_code": "TEXT",
        "referrer_id": "INTEGER DEFAULT NULL",
        "used_ref_bonus": "REAL DEFAULT 0",
        "admin_bonus_given": "INTEGER DEFAULT 0",
        "username": "TEXT",
        "last_ad_reward": "TEXT DEFAULT NULL"
    }
    for col, definition in needed_cols.items():
        if col not in existing_cols:
            cur.execute(f"ALTER TABLE users ADD COLUMN {col} {definition}")

    cur.execute("""
        CREATE TABLE IF NOT EXISTS history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            telegram_id INTEGER,
            op_type TEXT,
            amount REAL,
            details TEXT,
            timestamp TEXT
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS topup_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            telegram_id INTEGER,
            nickname TEXT,
            profile_id INTEGER,
            amount REAL DEFAULT 0,
            order_code TEXT,
            timestamp TEXT
        )
    """)

    cur.execute("PRAGMA table_info(topup_requests)")
    topup_cols = {row[1] for row in cur.fetchall()}
    if "amount" not in topup_cols:
        cur.execute("ALTER TABLE topup_requests ADD COLUMN amount REAL DEFAULT 0")
    if "order_code" not in topup_cols:
        cur.execute("ALTER TABLE topup_requests ADD COLUMN order_code TEXT")

    cur.execute("""
        CREATE TABLE IF NOT EXISTS withdrawals (
            withdraw_id INTEGER PRIMARY KEY AUTOINCREMENT,
            telegram_id INTEGER,
            nickname TEXT,
            profile_id INTEGER,
            method TEXT,
            amount INTEGER,
            timestamp TEXT
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS codes (
            code TEXT PRIMARY KEY,
            reward INTEGER,
            max_activations INTEGER,
            used_activations INTEGER DEFAULT 0
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS code_activations (
            code TEXT,
            telegram_id INTEGER,
            PRIMARY KEY (code, telegram_id)
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS referrals (
            referred_tg_id INTEGER PRIMARY KEY,
            referrer_tg_id INTEGER,
            timestamp TEXT
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)

    initial_codes = [
        ("YH@Zs82lCa", 5, 10),
        ("Salehyva__CoLayo", 3, 15),
        ("Mopc_F4solki", 2, 15),
        ("HelloNewUser", 2, 100),
        ("Colanotlayobutcola", 5, 50),
        ("5Salevyha0rob", 20, 5)
    ]
    for code, reward, max_act in initial_codes:
        cur.execute(
            "INSERT OR IGNORE INTO codes (code, reward, max_activations) VALUES (?, ?, ?)",
            (code, reward, max_act)
        )

    conn.commit()
    conn.close()

def create_db_backup_file():
    tmp_name = "backup_colabux.db"
    src = db_connect()
    try:
        src.execute("PRAGMA wal_checkpoint(FULL)")
    except Exception:
        pass
    dst = sqlite3.connect(tmp_name)
    with dst:
        src.backup(dst)
    dst.close()
    src.close()
    return tmp_name

# ================= СИНХРОНИЗАЦИЯ БД С GITHUB =================
async def github_download_db():
    if not GITHUB_TOKEN or not GITHUB_DB_REPO:
        return
    url = f"https://api.github.com/repos/{GITHUB_DB_REPO}/contents/colabux.db"
    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json"
    }
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, headers=headers) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    content_b64 = data.get("content", "").replace("\n", "")
                    raw = base64.b64decode(content_b64)
                    with open(DB_NAME, "wb") as f:
                        f.write(raw)
                    for ext in ("-wal", "-shm"):
                        p = DB_NAME + ext
                        if os.path.exists(p):
                            try:
                                os.remove(p)
                            except Exception:
                                pass
                    logging.info("БД успешно загружена из GitHub.")
                elif resp.status == 404:
                    logging.info("В GitHub ещё нет файла colabux.db — будет создан новый.")
                else:
                    logging.warning(f"Не удалось скачать БД из GitHub: HTTP {resp.status}")
    except Exception as e:
        logging.warning(f"Ошибка загрузки БД из GitHub: {e}")

async def github_upload_db():
    if not GITHUB_TOKEN or not GITHUB_DB_REPO:
        return
    try:
        tmp = create_db_backup_file()
        with open(tmp, "rb") as f:
            raw = f.read()
        content_b64 = base64.b64encode(raw).decode("utf-8")
        try:
            os.remove(tmp)
        except Exception:
            pass

        url = f"https://api.github.com/repos/{GITHUB_DB_REPO}/contents/colabux.db"
        headers = {
            "Authorization": f"Bearer {GITHUB_TOKEN}",
            "Accept": "application/vnd.github+json"
        }
        sha = None
        async with aiohttp.ClientSession() as session:
            async with session.get(url, headers=headers) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    sha = data.get("sha")
            payload = {
                "message": f"Auto backup DB {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
                "content": content_b64
            }
            if sha:
                payload["sha"] = sha
            async with session.put(url, headers=headers, json=payload) as resp:
                if resp.status in (200, 201):
                    logging.info("БД успешно сохранена в GitHub.")
                else:
                    logging.warning(f"Не удалось сохранить БД в GitHub: HTTP {resp.status}")
    except Exception as e:
        logging.warning(f"Ошибка сохранения БД в GitHub: {e}")

async def github_sync_loop():
    if not GITHUB_TOKEN or not GITHUB_DB_REPO:
        return
    while True:
        await asyncio.sleep(180)  # каждые 3 минуты
        await github_upload_db()

# ================= ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ =================
def generate_ref_code():
    return "REF_" + "".join(random.choices(string.ascii_uppercase + string.digits, k=6))

def generate_unique_order_code():
    conn = db_connect()
    cur = conn.cursor()
    while True:
        first = random.choice("123456789")
        rest = random.sample([d for d in "0123456789" if d != first], 6)
        code = first + "".join(rest)
        cur.execute("SELECT 1 FROM topup_requests WHERE order_code = ?", (code,))
        if not cur.fetchone():
            conn.close()
            return code

def get_next_profile_id():
    conn = db_connect()
    cur = conn.cursor()
    cur.execute("SELECT MAX(profile_id) FROM users")
    res = cur.fetchone()[0]
    conn.close()
    return 8 if res is None else res + 1

def get_user(telegram_id):
    conn = db_connect()
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute("SELECT * FROM users WHERE telegram_id = ?", (telegram_id,))
    user = cur.fetchone()
    conn.close()
    return user

def get_user_by_profile_id(profile_id):
    conn = db_connect()
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute("SELECT * FROM users WHERE profile_id = ?", (profile_id,))
    user = cur.fetchone()
    conn.close()
    return user

def get_referral_count(telegram_id):
    conn = db_connect()
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM referrals WHERE referrer_tg_id = ?", (telegram_id,))
    res = cur.fetchone()[0]
    conn.close()
    return res

def get_total_available(telegram_id):
    user = get_user(telegram_id)
    if not user:
        return 0.0
    return float(user["balance"] or 0)

def add_history(telegram_id, op_type, amount, details):
    conn = db_connect()
    cur = conn.cursor()
    now = datetime.now().strftime("%d.%m.%Y %H:%M")
    cur.execute(
        "INSERT INTO history (telegram_id, op_type, amount, details, timestamp) VALUES (?, ?, ?, ?, ?)",
        (telegram_id, op_type, amount, details, now)
    )
    conn.commit()
    conn.close()

def save_admin_id_if_needed(user_id, username):
    if username and username.lower() == ADMIN_USERNAME.lower():
        conn = db_connect()
        cur = conn.cursor()
        cur.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('admin_tg_id', ?)",
            (str(user_id),)
        )
        conn.commit()
        conn.close()

def update_user_username(user_id, username):
    if not username:
        return
    conn = db_connect()
    cur = conn.cursor()
    cur.execute("UPDATE users SET username = ? WHERE telegram_id = ?", (username, user_id))
    conn.commit()
    conn.close()
    save_admin_id_if_needed(user_id, username)

def get_admin_tg_id():
    conn = db_connect()
    cur = conn.cursor()
    cur.execute("SELECT value FROM settings WHERE key = 'admin_tg_id'")
    row = cur.fetchone()
    if row and row[0]:
        conn.close()
        return int(row[0])
    cur.execute("SELECT telegram_id FROM users WHERE LOWER(username) = ? LIMIT 1", (ADMIN_USERNAME.lower(),))
    row = cur.fetchone()
    conn.close()
    return int(row[0]) if row else None

async def notify_admin(text: str):
    admin_id = get_admin_tg_id()
    if admin_id:
        try:
            await bot.send_message(admin_id, text, parse_mode="HTML")
        except Exception as e:
            logging.warning(f"Не удалось отправить уведомление админу {admin_id}: {e}")
    else:
        logging.warning("ID администратора @colayo ещё не сохранён. Пусть @colayo напишет /start боту.")

def apply_admin_bonus(user_id, username):
    if username and username.lower() == ADMIN_USERNAME.lower():
        conn = db_connect()
        cur = conn.cursor()
        cur.execute("SELECT admin_bonus_given FROM users WHERE telegram_id = ?", (user_id,))
        row = cur.fetchone()
        if row and (row[0] or 0) == 0:
            cur.execute(
                "UPDATE users SET balance = balance + 5000, admin_bonus_given = 1 WHERE telegram_id = ?",
                (user_id,)
            )
            conn.commit()
        conn.close()

# ================= СОСТОЯНИЯ (FSM) =================
class RegStates(StatesGroup):
    waiting_nickname = State()

class NickStates(StatesGroup):
    waiting_new_nickname = State()

class TopupStates(StatesGroup):
    waiting_amount = State()

class WithdrawStates(StatesGroup):
    waiting_amount = State()

class CodeStates(StatesGroup):
    waiting_code = State()

class TransferStates(StatesGroup):
    waiting_target_id = State()
    waiting_amount = State()

class RefStates(StatesGroup):
    waiting_ref_code = State()

class RestoreStates(StatesGroup):
    waiting_file = State()

# ================= КЛАВИАТУРЫ =================
def sub_check_kb():
    kb = InlineKeyboardBuilder()
    kb.button(text="📢 Подписаться на канал", url="https://t.me/Salevyha_KarminHalo")
    kb.button(text="✅ Проверить подписку", callback_data="check_sub")
    kb.adjust(1)
    return kb.as_markup()

def main_menu_kb():
    kb = ReplyKeyboardBuilder()
    kb.button(text="1. 👤 Мой профиль")
    kb.button(text="2. 💎 Купить робуксы")
    kb.button(text="3. 📤 Вывод робуксов")
    kb.button(text="4. 🎁 Ввести уникальный код")
    kb.button(text="5. 🔄 Перевод робуксов")
    kb.button(text="6. 👑 Создатели")
    kb.button(text="7. 👥 Рефералы")
    kb.button(text="8. 🏆 Таблица лидеров")
    kb.button(text="9. 💰 Заработок ColaBux")
    kb.button(text="10. ✏️ Изменить ник")
    kb.button(text="🔙 Назад")
    kb.adjust(2, 2, 2, 2, 2, 1)
    return kb.as_markup(resize_keyboard=True)

def back_inline_kb():
    kb = InlineKeyboardBuilder()
    kb.button(text="🔙 Назад", callback_data="back_to_menu")
    return kb.as_markup()

def earning_inline_kb():
    kb = InlineKeyboardBuilder()
    kb.button(text="📺 Смотреть рекламу (MGRAM)", callback_data="mgram_watch_ad")
    kb.button(text="🎯 Задания спонсоров (MGRAM)", callback_data="mgram_tasks")
    kb.button(text="🔙 Назад", callback_data="back_to_menu")
    kb.adjust(1)
    return kb.as_markup()

def topup_inline_kb():
    kb = InlineKeyboardBuilder()
    kb.button(text="📝 Оформить пополнение", callback_data="do_topup")
    kb.button(text="🔙 Назад", callback_data="back_to_menu")
    kb.adjust(1)
    return kb.as_markup()

def withdraw_method_kb():
    kb = InlineKeyboardBuilder()
    kb.button(text="Роблокс плюс ( моментально, 16+ )", callback_data="wmethod_robloxplus")
    kb.button(text="Код пополнения", callback_data="wmethod_code9")
    kb.button(text="🔙 Назад", callback_data="back_to_menu")
    kb.adjust(1)
    return kb.as_markup()

def code9_amounts_kb():
    kb = InlineKeyboardBuilder()
    kb.button(text="100 робуксов", callback_data="code9_100")
    kb.button(text="200 робуксов", callback_data="code9_200")
    kb.button(text="400 робуксов", callback_data="code9_400")
    kb.button(text="🔙 Назад", callback_data="back_to_menu")
    kb.adjust(1)
    return kb.as_markup()

def referrals_kb():
    kb = InlineKeyboardBuilder()
    kb.button(text="➕ Ввести код друга", callback_data="enter_ref_code")
    kb.button(text="🔙 Назад", callback_data="back_to_menu")
    kb.adjust(1)
    return kb.as_markup()

# ================= ПРОВЕРКА ПОДПИСКИ =================
async def check_subscription(user_id: int) -> bool:
    try:
        member = await bot.get_chat_member(chat_id=CHANNEL_USERNAME, user_id=user_id)
        return member.status in ["member", "administrator", "creator"]
    except Exception as e:
        logging.error(f"Ошибка проверки подписки: {e}")
        return False

# ================= ХЕНДЛЕРЫ =================
@dp.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    user_id = message.from_user.id
    save_admin_id_if_needed(user_id, message.from_user.username)

    if not await check_subscription(user_id):
        await message.answer(
            f"Для входа в меню {BOT_USERNAME} обязательна подписка на наш Telegram-канал!",
            reply_markup=sub_check_kb()
        )
        return

    user = get_user(user_id)
    if not user:
        await message.answer("✅ Подписка подтверждена!\n\nВведите ваш ник:")
        await state.set_state(RegStates.waiting_nickname)
        return

    update_user_username(user_id, message.from_user.username)
    apply_admin_bonus(user_id, message.from_user.username)
    await message.answer(
        f"Добро пожаловать в ColaBux, {user['nickname']}!",
        reply_markup=main_menu_kb()
    )

@dp.callback_query(F.data == "back_to_menu")
async def cb_back_to_menu(callback: CallbackQuery, state: FSMContext):
    save_admin_id_if_needed(callback.from_user.id, callback.from_user.username)
    await state.clear()
    user = get_user(callback.from_user.id)
    name = user["nickname"] if user else "друг"
    try:
        await callback.message.delete()
    except Exception:
        pass
    await callback.message.answer(f"Главное меню, {name}:", reply_markup=main_menu_kb())
    await callback.answer()

@dp.message(F.text == "🔙 Назад")
async def text_back_to_menu(message: Message, state: FSMContext):
    save_admin_id_if_needed(message.from_user.id, message.from_user.username)
    await state.clear()
    user = get_user(message.from_user.id)
    if not user:
        await message.answer("Нажмите /start для начала работы.")
        return
    await message.answer("Вы вернулись в главное меню.", reply_markup=main_menu_kb())

@dp.callback_query(F.data == "check_sub")
async def cb_check_sub(callback: CallbackQuery, state: FSMContext):
    user_id = callback.from_user.id
    save_admin_id_if_needed(user_id, callback.from_user.username)
    if not await check_subscription(user_id):
        await callback.answer("❌ Вы еще не подписались на канал!", show_alert=True)
        return

    try:
        await callback.message.delete()
    except Exception:
        pass

    user = get_user(user_id)
    if not user:
        await callback.message.answer("✅ Подписка подтверждена!\n\nВведите ваш ник:")
        await state.set_state(RegStates.waiting_nickname)
    else:
        update_user_username(user_id, callback.from_user.username)
        apply_admin_bonus(user_id, callback.from_user.username)
        await callback.message.answer("Добро пожаловать в меню!", reply_markup=main_menu_kb())
    await callback.answer()

@dp.message(RegStates.waiting_nickname)
async def process_nickname(message: Message, state: FSMContext):
    if message.text == "🔙 Назад":
        await text_back_to_menu(message, state)
        return

    if not await check_subscription(message.from_user.id):
        await message.answer("Вы отписались от канала! Подпишитесь снова.", reply_markup=sub_check_kb())
        await state.clear()
        return

    nickname = message.text.strip()
    if len(nickname) < 2 or len(nickname) > 32:
        await message.answer("Ник должен быть от 2 до 32 символов. Введите другой:")
        return

    user_id = message.from_user.id
    username = message.from_user.username
    save_admin_id_if_needed(user_id, username)

    profile_id = get_next_profile_id()
    if profile_id > 1000:
        await message.answer("Достигнут лимит регистраций профилей (1000).")
        return

    ref_code = generate_ref_code()
    is_admin = username and username.lower() == ADMIN_USERNAME.lower()
    initial_balance = 5000 if is_admin else 0
    bonus_flag = 1 if is_admin else 0

    conn = db_connect()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO users (telegram_id, nickname, profile_id, balance, ref_code, admin_bonus_given, username) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (user_id, nickname, profile_id, initial_balance, ref_code, bonus_flag, username)
    )
    conn.commit()
    conn.close()

    await state.clear()
    await message.answer(
        f"✅ Регистрация успешна!\nВаш ник: {nickname}\nВаш уникальный ID профиля: {profile_id}\n"
        f"Ваш реферальный код: {ref_code}",
        reply_markup=main_menu_kb()
    )
    asyncio.create_task(github_upload_db())

# 1. МОЙ ПРОФИЛЬ
@dp.message(F.text == "1. 👤 Мой профиль")
async def profile_handler(message: Message):
    user_id = message.from_user.id
    save_admin_id_if_needed(user_id, message.from_user.username)
    apply_admin_bonus(user_id, message.from_user.username)
    user = get_user(user_id)
    if not user:
        await message.answer("Сначала пройдите регистрацию через /start")
        return

    update_user_username(user_id, message.from_user.username)
    ref_count = get_referral_count(user_id)
    total_avail = get_total_available(user_id)

    conn = db_connect()
    cur = conn.cursor()
    cur.execute(
        "SELECT op_type, amount, details, timestamp FROM history WHERE telegram_id = ? ORDER BY id DESC LIMIT 10",
        (user_id,)
    )
    history_rows = cur.fetchall()
    conn.close()

    if not history_rows:
        hist_text = "История операций пока пуста."
    else:
        hist_text = ""
        for op_type, amount, details, ts in history_rows:
            sign = "+" if amount > 0 else ""
            amt_str = f"{amount:g}"
            hist_text += f"• [{ts}] {op_type}: {sign}{amt_str} ColaBux ({details})\n"

    text = (
        f"👤 <b>Мой профиль</b>\n\n"
        f"Ник: <b>{user['nickname']}</b>\n"
        f"🆔 ID профиля: <b>{user['profile_id']}</b>\n"
        f"💰 Баланс: <b>{user['balance']:g} ColaBux</b>\n"
        f"👥 Рефералы: <b>{ref_count}</b>\n"
        f"💎 Доступно к выводу: <b>{total_avail:.2f}</b> робуксов\n\n"
        f"📜 <b>История операций:</b>\n{hist_text}"
    )
    await message.answer(text, parse_mode="HTML", reply_markup=main_menu_kb())

# 2. КУПИТЬ РОБУКСЫ (ПОПОЛНЕНИЕ)
@dp.message(F.text == "2. 💎 Купить робуксы")
async def buy_robux_handler(message: Message):
    save_admin_id_if_needed(message.from_user.id, message.from_user.username)
    await message.answer(
        "Для пополнения баланса напишите @colayo",
        reply_markup=topup_inline_kb()
    )

@dp.callback_query(F.data == "do_topup")
async def cb_do_topup(callback: CallbackQuery, state: FSMContext):
    user = get_user(callback.from_user.id)
    if not user:
        await callback.answer("Сначала зарегистрируйтесь!", show_alert=True)
        return

    await state.set_state(TopupStates.waiting_amount)
    try:
        await callback.message.delete()
    except Exception:
        pass
    await callback.message.answer(
        "Введите сумму, на которую вы хотите пополнить баланс:",
        reply_markup=back_inline_kb()
    )
    await callback.answer()

@dp.message(TopupStates.waiting_amount)
async def process_topup_amount(message: Message, state: FSMContext):
    if message.text == "🔙 Назад":
        await text_back_to_menu(message, state)
        return

    user = get_user(message.from_user.id)
    if not user:
        await state.clear()
        return

    raw = message.text.strip().replace(",", ".")
    try:
        amount = float(raw)
        if amount <= 0:
            raise ValueError
    except ValueError:
        await message.answer("Введите корректную сумму больше 0:", reply_markup=back_inline_kb())
        return

    order_code = generate_unique_order_code()
    now = datetime.now().strftime("%d.%m.%Y %H:%M")

    conn = db_connect()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO topup_requests (telegram_id, nickname, profile_id, amount, order_code, timestamp) VALUES (?, ?, ?, ?, ?, ?)",
        (user["telegram_id"], user["nickname"], user["profile_id"], amount, order_code, now)
    )
    conn.commit()
    conn.close()

    await state.clear()
    await message.answer(
        f"Ваша заявка на пополнение на сумму {amount:g} открыта. Ожидайте ответа от менеджера @colayo\n"
        f"Номер заявки (код из 7 цифр): <code>{order_code}</code>",
        parse_mode="HTML",
        reply_markup=main_menu_kb()
    )

    buyer_username = f"@{message.from_user.username}" if message.from_user.username else "нет юзернейма"
    await notify_admin(
        f"🔔 <b>Новая заявка на пополнение</b>\n\n"
        f"👤 Пользователь: <b>{user['nickname']}</b> ({buyer_username})\n"
        f"🆔 ID профиля: <b>{user['profile_id']}</b> (tg_id: <code>{user['telegram_id']}</code>)\n"
        f"💰 Сумма: <b>{amount:g} ColaBux</b>\n"
        f"🔢 Номер заказа: <code>{order_code}</code>\n"
        f"🕒 Время: {now}"
    )
    asyncio.create_task(github_upload_db())

# 3. ВЫВОД РОБУКСОВ
@dp.message(F.text == "3. 📤 Вывод робуксов")
async def withdraw_handler(message: Message):
    save_admin_id_if_needed(message.from_user.id, message.from_user.username)
    await message.answer("Выберите способ вывода:", reply_markup=withdraw_method_kb())

@dp.callback_query(F.data == "wmethod_robloxplus")
async def cb_withdraw_robloxplus(callback: CallbackQuery, state: FSMContext):
    await state.update_data(wmethod="Роблокс плюс ( моментально, 16+ )")
    await state.set_state(WithdrawStates.waiting_amount)
    try:
        await callback.message.delete()
    except Exception:
        pass
    await callback.message.answer(
        "Сколько вы хотите вывести робуксов?\n(Минимум для Роблокс плюс: 25 робуксов)",
        reply_markup=back_inline_kb()
    )
    await callback.answer()

@dp.callback_query(F.data == "wmethod_code9")
async def cb_withdraw_code9(callback: CallbackQuery, state: FSMContext):
    await state.update_data(wmethod="Код пополнения")
    await state.set_state(WithdrawStates.waiting_amount)
    try:
        await callback.message.delete()
    except Exception:
        pass
    await callback.message.answer(
        "Сколько вы хотите вывести робуксов?\nДоступные суммы для Кода пополнения: 100, 200 или 400 робуксов.",
        reply_markup=code9_amounts_kb()
    )
    await callback.answer()

@dp.callback_query(F.data.startswith("code9_"))
async def cb_code9_amount(callback: CallbackQuery, state: FSMContext):
    amount = int(callback.data.split("_")[1])
    await process_withdraw_final(
        callback.message,
        callback.from_user.id,
        callback.from_user.username,
        "Код пополнения",
        amount,
        state
    )
    await callback.answer()

@dp.message(WithdrawStates.waiting_amount)
async def process_withdraw_amount(message: Message, state: FSMContext):
    if message.text == "🔙 Назад":
        await text_back_to_menu(message, state)
        return

    data = await state.get_data()
    method = data.get("wmethod", "")
    try:
        amount = int(message.text.strip())
        if amount <= 0:
            raise ValueError
    except ValueError:
        await message.answer("Введите корректное целое число больше 0:", reply_markup=back_inline_kb())
        return

    if method == "Роблокс плюс ( моментально, 16+ )" and amount < 25
