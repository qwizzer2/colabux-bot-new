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
GITHUB_DB_REPO = os.getenv("GITHUB_DB_REPO", "")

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
                    logging.info("В GitHub ещё нет файла colabux.db.")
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
        await asyncio.sleep(180)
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
        logging.warning("ID администратора @colayo ещё не сохранён.")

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

    if method == "Роблокс плюс ( моментально, 16+ )" and amount < 25:
        await message.answer("❌ Минимальная сумма для Роблокс плюс — 25 робуксов. Введите другую сумму:", reply_markup=back_inline_kb())
        return

    if method == "Код пополнения" and amount not in (100, 200, 400):
        await message.answer("❌ Для Кода пополнения доступны только суммы 100, 200 или 400 робуксов.", reply_markup=code9_amounts_kb())
        return

    await process_withdraw_final(message, message.from_user.id, message.from_user.username, method, amount, state)

async def process_withdraw_final(message_obj, user_id: int, tg_username, method: str, amount: int, state: FSMContext):
    user = get_user(user_id)
    if not user:
        await state.clear()
        return

    update_user_username(user_id, tg_username)

    available = get_total_available(user_id)
    if available < amount:
        await state.clear()
        await message_obj.answer(
            f"❌ Недостаточно средств! Доступно к выводу: {available:.2f} робуксов.",
            reply_markup=back_inline_kb()
        )
        return

    new_bal = (user["balance"] or 0) - amount
    now = datetime.now().strftime("%d.%m.%Y %H:%M")

    conn = db_connect()
    cur = conn.cursor()
    cur.execute("UPDATE users SET balance = ? WHERE telegram_id = ?", (new_bal, user_id))
    cur.execute(
        "INSERT INTO withdrawals (telegram_id, nickname, profile_id, method, amount, timestamp) VALUES (?, ?, ?, ?, ?, ?)",
        (user_id, user["nickname"], user["profile_id"], method, amount, now)
    )
    withdraw_num = cur.lastrowid
    display_num = 1772166 + withdraw_num
    conn.commit()
    conn.close()

    add_history(user_id, "Вывод", -amount, f"Способ: {method}, Номер: #{display_num}")
    await state.clear()
    await message_obj.answer(
        f"Заявка на вывод оформлена, ожидайте сообщения от админа @colayo\nНомер вывода: #{display_num}",
        reply_markup=main_menu_kb()
    )

    buyer_username = f"@{tg_username}" if tg_username else "нет юзернейма"
    await notify_admin(
        f"🔔 <b>Новая заявка на вывод</b>\n\n"
        f"👤 Пользователь: <b>{user['nickname']}</b> ({buyer_username})\n"
        f"🆔 ID профиля: <b>{user['profile_id']}</b> (tg_id: <code>{user_id}</code>)\n"
        f"📤 Способ: <b>{method}</b>\n"
        f"💎 Сумма: <b>{amount} робуксов</b>\n"
        f"🔢 Номер вывода: <b>#{display_num}</b>\n"
        f"🕒 Время: {now}"
    )
    asyncio.create_task(github_upload_db())

# 4. ВВЕСТИ УНИКАЛЬНЫЙ КОД
@dp.message(F.text == "4. 🎁 Ввести уникальный код")
async def code_handler(message: Message, state: FSMContext):
    await message.answer("Введите уникальный код:", reply_markup=back_inline_kb())
    await state.set_state(CodeStates.waiting_code)

@dp.message(CodeStates.waiting_code)
async def process_code(message: Message, state: FSMContext):
    if message.text == "🔙 Назад":
        await text_back_to_menu(message, state)
        return

    code_text = message.text.strip()
    user_id = message.from_user.id

    conn = db_connect()
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute("SELECT * FROM codes WHERE code = ?", (code_text,))
    code_row = cur.fetchone()

    if not code_row:
        conn.close()
        await message.answer("❌ Неверный или несуществующий код! Попробуйте снова.", reply_markup=back_inline_kb())
        return

    cur.execute("SELECT 1 FROM code_activations WHERE code = ? AND telegram_id = ?", (code_text, user_id))
    if cur.fetchone():
        conn.close()
        await state.clear()
        await message.answer("❌ Вы уже активировали этот код ранее!", reply_markup=main_menu_kb())
        return

    if code_row["used_activations"] >= code_row["max_activations"]:
        conn.close()
        await state.clear()
        await message.answer("❌ Лимит активаций этого кода исчерпан!", reply_markup=main_menu_kb())
        return

    reward = code_row["reward"]
    cur.execute("INSERT INTO code_activations (code, telegram_id) VALUES (?, ?)", (code_text, user_id))
    cur.execute("UPDATE codes SET used_activations = used_activations + 1 WHERE code = ?", (code_text,))
    cur.execute("UPDATE users SET balance = balance + ? WHERE telegram_id = ?", (reward, user_id))
    conn.commit()
    conn.close()

    add_history(user_id, "Бонус (код)", reward, f"Код: {code_text}")
    await state.clear()
    await message.answer(
        f"✅ Код успешно активирован! Вам начислено {reward} ColaBux.",
        reply_markup=main_menu_kb()
    )
    asyncio.create_task(github_upload_db())

    if mgram_gate is not None:
        try:
            await mgram_gate.show_ad(message)
        except Exception as e:
            logging.warning(f"Ошибка показа рекламы MGRAM после кода: {e}")

# 5. ПЕРЕВОД РОБУКСОВ
@dp.message(F.text == "5. 🔄 Перевод робуксов")
async def transfer_handler(message: Message, state: FSMContext):
    await message.answer("Введите ID профиля получателя (от 8 до 1000):", reply_markup=back_inline_kb())
    await state.set_state(TransferStates.waiting_target_id)

@dp.message(TransferStates.waiting_target_id)
async def process_transfer_id(message: Message, state: FSMContext):
    if message.text == "🔙 Назад":
        await text_back_to_menu(message, state)
        return

    try:
        target_id = int(message.text.strip())
        if not (8 <= target_id <= 1000):
            raise ValueError
    except ValueError:
        await message.answer("ID профиля должен быть числом от 8 до 1000:", reply_markup=back_inline_kb())
        return

    sender = get_user(message.from_user.id)
    if sender and target_id == sender["profile_id"]:
        await message.answer("Нельзя перевести ColaBux самому себе. Введите другой ID:", reply_markup=back_inline_kb())
        return

    target_user = get_user_by_profile_id(target_id)
    if not target_user:
        await message.answer("Пользователь с таким ID не найден. Введите другой ID:", reply_markup=back_inline_kb())
        return

    await state.update_data(target_id=target_id, target_tg_id=target_user["telegram_id"])
    await state.set_state(TransferStates.waiting_amount)
    await message.answer(
        f"Получатель: {target_user['nickname']} (ID: {target_id}).\nСколько ColaBux вы хотите перевести?",
        reply_markup=back_inline_kb()
    )

@dp.message(TransferStates.waiting_amount)
async def process_transfer_amount(message: Message, state: FSMContext):
    if message.text == "🔙 Назад":
        await text_back_to_menu(message, state)
        return

    sender = get_user(message.from_user.id)
    try:
        amount = float(message.text.strip().replace(",", "."))
        if amount <= 0:
            raise ValueError
    except ValueError:
        await message.answer("Введите корректное число больше 0:", reply_markup=back_inline_kb())
        return

    if (sender["balance"] or 0) < amount:
        await message.answer(f"❌ Недостаточно средств! Ваш баланс: {sender['balance']:g} ColaBux.", reply_markup=back_inline_kb())
        return

    data = await state.get_data()
    target_tg_id = data["target_tg_id"]
    target_id = data["target_id"]
    target_user = get_user(target_tg_id)

    conn = db_connect()
    cur = conn.cursor()
    cur.execute("UPDATE users SET balance = balance - ? WHERE telegram_id = ?", (amount, message.from_user.id))
    cur.execute("UPDATE users SET balance = balance + ? WHERE telegram_id = ?", (amount, target_tg_id))
    conn.commit()
    conn.close()

    add_history(message.from_user.id, "Перевод (исходящий)", -amount, f"Кому: ID {target_id}")
    add_history(target_tg_id, "Перевод (входящий)", amount, f"От: {sender['nickname']} (ID {sender['profile_id']})")

    try:
        new_target_balance = (target_user["balance"] or 0) + amount
        await bot.send_message(
            target_tg_id,
            f"🔔 <b>Входящий перевод ColaBux</b>\n\n"
            f"Вам перевели <b>{amount:g} ColaBux</b> от <b>{sender['nickname']}</b> (ID: {sender['profile_id']}).\n"
            f"Ваш новый баланс: <b>{new_target_balance:g} ColaBux</b>",
            parse_mode="HTML"
        )
    except Exception as e:
        logging.warning(f"Не удалось отправить уведомление получателю {target_tg_id}: {e}")

    await state.clear()
    await message.answer(
        f"✅ Перевод выполнен! Вы перевели {amount:g} ColaBux пользователю {target_user['nickname']} (ID {target_id}).",
        reply_markup=main_menu_kb()
    )
    asyncio.create_task(github_upload_db())

# 6. СОЗДАТЕЛИ
@dp.message(F.text == "6. 👑 Создатели")
async def creators_handler(message: Message):
    await message.answer(
        f"👑 <b>Создатели ColaBux ({BOT_USERNAME})</b>\n\nИдея, поддержка, модер: @colayo",
        parse_mode="HTML",
        reply_markup=main_menu_kb()
    )

# 7. РЕФЕРАЛЫ
@dp.message(F.text == "7. 👥 Рефералы")
async def referrals_handler(message: Message):
    user = get_user(message.from_user.id)
    if not user:
        await message.answer("Сначала зарегистрируйтесь через /start")
        return

    ref_count = get_referral_count(message.from_user.id)
    ref_code = user["ref_code"]
    if not ref_code:
        ref_code = generate_ref_code()
        conn = db_connect()
        cur = conn.cursor()
        cur.execute("UPDATE users SET ref_code = ? WHERE telegram_id = ?", (ref_code, message.from_user.id))
        conn.commit()
        conn.close()

    text = (
        f"👥 <b>Рефералы ColaBux</b>\n\n"
        f"Ваш реферальный код: <code>{ref_code}</code>\n"
        f"Приглашено друзей: <b>{ref_count}</b>\n"
        f"Расценка: <b>1 друг = 1.25 ColaBux</b> (сразу начисляется на ваш основной баланс)\n"
        f"Также, вы получаете 0.75 за друга вашего друга.\n\n"
        f"Ввод реферального кода засчитывает друга и сразу приносит вам 1.25 ColaBux на баланс."
    )
    await message.answer(text, parse_mode="HTML", reply_markup=referrals_kb())

@dp.callback_query(F.data == "enter_ref_code")
async def cb_enter_ref_code(callback: CallbackQuery, state: FSMContext):
    await state.set_state(RefStates.waiting_ref_code)
    try:
        await callback.message.delete()
    except Exception:
        pass
    await callback.message.answer("Введите реферальный код друга:", reply_markup=back_inline_kb())
    await callback.answer()

@dp.message(RefStates.waiting_ref_code)
async def process_ref_code(message: Message, state: FSMContext):
    if message.text == "🔙 Назад":
        await text_back_to_menu(message, state)
        return

    ref_code = message.text.strip()
    user_id = message.from_user.id
    user = get_user(user_id)
    if not user:
        await state.clear()
        return

    if user["referrer_id"] is not None:
        await state.clear()
        await message.answer("❌ Вы уже засчитаны как реферал!", reply_markup=main_menu_kb())
        return

    if ref_code == user["ref_code"]:
        await message.answer("❌ Нельзя использовать собственный реферальный код.", reply_markup=back_inline_kb())
        return

    conn = db_connect()
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute("SELECT * FROM users WHERE ref_code = ?", (ref_code,))
    referrer = cur.fetchone()

    if not referrer:
        conn.close()
        await message.answer("❌ Реферальный код не найден.", reply_markup=back_inline_kb())
        return

    if referrer["telegram_id"] == user_id:
        conn.close()
        await message.answer("❌ Нельзя использовать свой код.", reply_markup=back_inline_kb())
        return

    referrer_tg_id = referrer["telegram_id"]
    lvl2_tg_id = referrer["referrer_id"]

    now = datetime.now().strftime("%d.%m.%Y %H:%M")
    cur.execute(
        "INSERT INTO referrals (referred_tg_id, referrer_tg_id, timestamp) VALUES (?, ?, ?)",
        (user_id, referrer_tg_id, now)
    )
    cur.execute("UPDATE users SET referrer_id = ? WHERE telegram_id = ?", (referrer_tg_id, user_id))
    cur.execute("UPDATE users SET balance = balance + 1.25 WHERE telegram_id = ?", (referrer_tg_id,))
    if lvl2_tg_id is not None:
        cur.execute("UPDATE users SET balance = balance + 0.75 WHERE telegram_id = ?", (lvl2_tg_id,))
    conn.commit()
    conn.close()

    add_history(referrer_tg_id, "Реферальный бонус", 1.25, f"Реферал: {user['nickname']} (ID {user['profile_id']})")
    if lvl2_tg_id is not None:
        add_history(lvl2_tg_id, "Реферальный бонус (2 ур.)", 0.75, f"Друг реферала: {user['nickname']} (ID {user['profile_id']})")

    try:
        await bot.send_message(
            referrer_tg_id,
            f"🔔 <b>Новый реферал!</b>\n\n"
            f"Пользователь <b>{user['nickname']}</b> (ID {user['profile_id']}) ввёл ваш реф-код.\n"
            f"Вам начислено <b>+1.25 ColaBux</b> на основной баланс.",
            parse_mode="HTML"
        )
    except Exception as e:
        logging.warning(f"Не удалось уведомить реферера {referrer_tg_id}: {e}")

    if lvl2_tg_id is not None:
        try:
            await bot.send_message(
                lvl2_tg_id,
                f"🔔 <b>Реферальный бонус 2 уровня!</b>\n\n"
                f"Ваш реферал <b>{referrer['nickname']}</b> (ID {referrer['profile_id']}) пригласил "
                f"<b>{user['nickname']}</b> (ID {user['profile_id']}).\n"
                f"Вам начислено <b>+0.75 ColaBux</b> на основной баланс.",
                parse_mode="HTML"
            )
        except Exception as e:
            logging.warning(f"Не удалось уведомить реферера 2 ур. {lvl2_tg_id}: {e}")

    await state.clear()
    await message.answer(
        "✅ Реферал успешно засчитан! Пригласившему начислено 1.25 ColaBux на баланс.",
        reply_markup=main_menu_kb()
    )
    asyncio.create_task(github_upload_db())

# 8. ТАБЛИЦА ЛИДЕРОВ
@dp.message(F.text == "8. 🏆 Таблица лидеров")
async def leaderboard_handler(message: Message):
    user_id = message.from_user.id
    save_admin_id_if_needed(user_id, message.from_user.username)
    user = get_user(user_id)
    if not user:
        await message.answer("Сначала пройдите регистрацию через /start")
        return

    conn = db_connect()
    cur = conn.cursor()

    cur.execute("SELECT referrer_tg_id, timestamp FROM referrals")
    all_refs = cur.fetchall()

    cutoff = datetime.now() - timedelta(days=7)
    weekly_counts = {}
    for ref_tg_id, ts in all_refs:
        try:
            dt = datetime.strptime(ts, "%d.%m.%Y %H:%M")
        except Exception:
            continue
        if dt >= cutoff:
            weekly_counts[ref_tg_id] = weekly_counts.get(ref_tg_id, 0) + 1

    cur.execute("SELECT telegram_id, nickname, profile_id, balance FROM users")
    users_rows = cur.fetchall()
    conn.close()

    user_map = {row[0]: (row[1], row[2], row[3]) for row in users_rows}

    weekly_list = []
    for tg_id, cnt in weekly_counts.items():
        if tg_id in user_map:
            nick, pid, _ = user_map[tg_id]
            weekly_list.append((nick, pid, cnt))
    weekly_list.sort(key=lambda x: (-x[2], x[0]))
    weekly_top = weekly_list[:5]

    bal_top = sorted(
        [(row[1], row[2], row[3]) for row in users_rows],
        key=lambda x: -float(x[2] or 0)
    )[:10]

    medals = ["🥇", "🥈", "🥉"]

    ref_lines = []
    for i, row in enumerate(weekly_top, start=1):
        medal = medals[i - 1] if i <= 3 else f"{i}."
        ref_lines.append(f"{medal} {row[0]} (ID: {row[1]}) — {row[2]} реф.")
    ref_text = "\n".join(ref_lines) if ref_lines else "За неделю пока нет рефералов."

    bal_lines = []
    for i, row in enumerate(bal_top, start=1):
        medal = medals[i - 1] if i <= 3 else f"{i}."
        bal_lines.append(f"{medal} {row[0]} (ID: {row[1]}) — {row[2]:g} ColaBux")
    bal_text = "\n".join(bal_lines) if bal_lines else "Пока нет данных."

    text = (
        "🏆 <b>Таблица лидеров ColaBux</b>\n\n"
        f"👥 <b>Топ-5 по рефералам за неделю:</b>\n{ref_text}\n\n"
        f"💰 <b>Топ-10 по балансу (робуксам/ColaBux):</b>\n{bal_text}"
    )
    await message.answer(text, parse_mode="HTML", reply_markup=main_menu_kb())

# 9. ЗАРАБОТОК COLABUX (MGRAM — раз в 1 час)
@dp.message(F.text == "9. 💰 Заработок ColaBux")
async def earning_handler(message: Message):
    user = get_user(message.from_user.id)
    if not user:
        await message.answer("Сначала зарегистрируйтесь через /start")
        return

    text = (
        "💰 <b>Заработок ColaBux</b>\n\n"
        "Здесь вы можете получать ColaBux бесплатно за просмотр рекламы и выполнение заданий спонсоров MGRAM.\n\n"
        "• 📺 Смотреть рекламу — нажмите кнопку ниже (начисляется бонус раз в 1 час).\n"
        "• 🎯 Задания спонсоров — подписка на каналы и запуск ботов за ColaBux.\n\n"
        "Ваш текущий баланс: <b>" + f"{user['balance']:g}" + " ColaBux</b>"
    )
    await message.answer(text, parse_mode="HTML", reply_markup=earning_inline_kb())

@dp.callback_query(F.data == "mgram_watch_ad")
async def cb_mgram_watch_ad(callback: CallbackQuery):
    user_id = callback.from_user.id
    user = get_user(user_id)
    if not user:
        await callback.answer("Сначала зарегистрируйтесь!", show_alert=True)
        return

    now = datetime.now()
    last_reward_str = user["last_ad_reward"]
    if last_reward_str:
        try:
            last_dt = datetime.strptime(last_reward_str, "%Y-%m-%d %H:%M:%S")
            if now - last_dt < timedelta(hours=1):
                rem_min = 60 - int((now - last_dt).total_seconds() // 60)
                if rem_min < 0:
                    rem_min = 0
                await callback.answer(f"⏳ Подождите ещё {rem_min} мин. перед следующим просмотром.", show_alert=True)
                return
        except Exception:
            pass

    reward = 1.0
    now_str = now.strftime("%Y-%m-%d %H:%M:%S")
    conn = db_connect()
    cur = conn.cursor()
    cur.execute(
        "UPDATE users SET balance = balance + ?, last_ad_reward = ? WHERE telegram_id = ?",
        (reward, now_str, user_id)
    )
    conn.commit()
    conn.close()

    add_history(user_id, "Реклама MGRAM", reward, "Просмотр рекламы")
    await callback.answer(f"✅ Вам начислено +{reward:g} ColaBux!")
    asyncio.create_task(github_upload_db())

    if mgram_gate is not None:
        try:
            await mgram_gate.show_ad(callback.message)
        except Exception as e:
            logging.warning(f"Ошибка показа рекламы MGRAM: {e}")
            await callback.message.answer(f"✅ Начислено +{reward:g} ColaBux за просмотр рекламы! Следующий просмотр через 1 час.")
    else:
        await callback.message.answer(
            f"✅ Начислено +{reward:g} ColaBux (реклама MGRAM). Следующий просмотр доступен через 1 час."
        )

@dp.callback_query(F.data == "mgram_tasks")
async def cb_mgram_tasks(callback: CallbackQuery):
    if mgram_gate is not None:
        try:
            await callback.message.answer(
                "🎯 Задания спонсоров MGRAM активны. Выполняйте задания и получайте награды ColaBux!"
            )
            await mgram_gate.show_ad(callback.message)
            await callback.answer()
            return
        except Exception as e:
            logging.warning(f"Ошибка запуска заданий MGRAM: {e}")

    await callback.message.answer(
        "🎯 Задания спонсоров MGRAM:\n"
        "Подпишитесь на каналы и запустите ботов из заданий MGRAM, чтобы получить дополнительные ColaBux."
    )
    await callback.answer()

# 10. ИЗМЕНИТЬ НИК
@dp.message(F.text == "10. ✏️ Изменить ник")
async def change_nick_handler(message: Message, state: FSMContext):
    user = get_user(message.from_user.id)
    if not user:
        await message.answer("Сначала пройдите регистрацию через /start")
        return

    await message.answer("Введите новый ник (от 2 до 32 символов):", reply_markup=back_inline_kb())
    await state.set_state(NickStates.waiting_new_nickname)

@dp.message(NickStates.waiting_new_nickname)
async def process_new_nickname(message: Message, state: FSMContext):
    if message.text == "🔙 Назад":
        await text_back_to_menu(message, state)
        return

    new_nick = message.text.strip()
    if len(new_nick) < 2 or len(new_nick) > 32:
        await message.answer("Ник должен быть от 2 до 32 символов. Введите другой:", reply_markup=back_inline_kb())
        return

    user_id = message.from_user.id
    conn = db_connect()
    cur = conn.cursor()
    cur.execute("UPDATE users SET nickname = ? WHERE telegram_id = ?", (new_nick, user_id))
    conn.commit()
    conn.close()

    await state.clear()
    await message.answer(f"✅ Ваш ник успешно изменён на: <b>{new_nick}</b>", parse_mode="HTML", reply_markup=main_menu_kb())
    asyncio.create_task(github_upload_db())

# ================= АДМИН-КОМАНДЫ =================
@dp.message(Command("addbalance"))
async def admin_add_balance(message: Message):
    save_admin_id_if_needed(message.from_user.id, message.from_user.username)
    if message.from_user.username != ADMIN_USERNAME:
        return
    try:
        _, profile_id, amount = message.text.split()
        profile_id, amount = int(profile_id), float(amount)
    except Exception:
        await message.answer("Использование: /addbalance <profile_id> <сумма>")
        return

    user = get_user_by_profile_id(profile_id)
    if not user:
        await message.answer("Пользователь с таким ID не найден.")
        return

    conn = db_connect()
    cur = conn.cursor()
    cur.execute("UPDATE users SET balance = balance + ? WHERE profile_id = ?", (amount, profile_id))
    conn.commit()
    cur.execute("SELECT balance FROM users WHERE profile_id = ?", (profile_id,))
    new_balance = cur.fetchone()[0]
    conn.close()

    add_history(user["telegram_id"], "Пополнение", amount, "Начислено администратором @colayo")

    try:
        await bot.send_message(
            user["telegram_id"],
            f"💰 <b>Начисление баланса</b>\n\n"
            f"Администратор @colayo начислил вам <b>+{amount:g} ColaBux</b>.\n"
            f"Ваш текущий баланс: <b>{new_balance:g} ColaBux</b>",
            parse_mode="HTML"
        )
    except Exception as e:
        logging.warning(f"Не удалось уведомить пользователя {user['telegram_id']} о начислении: {e}")

    await message.answer(f"✅ Пользователю {user['nickname']} (ID {profile_id}) начислено {amount:g} ColaBux.")
    asyncio.create_task(github_upload_db())

@dp.message(Command("subbalance", "deduct"))
async def admin_sub_balance(message: Message):
    save_admin_id_if_needed(message.from_user.id, message.from_user.username)
    if message.from_user.username != ADMIN_USERNAME:
        return
    try:
        parts = message.text.split()
        profile_id, amount = int(parts[1]), float(parts[2])
    except Exception:
        await message.answer("Использование: /subbalance <profile_id> <сумма>")
        return

    user = get_user_by_profile_id(profile_id)
    if not user:
        await message.answer("Пользователь с таким ID не найден.")
        return

    conn = db_connect()
    cur = conn.cursor()
    cur.execute("UPDATE users SET balance = MAX(0, balance - ?) WHERE profile_id = ?", (amount, profile_id))
    conn.commit()
    cur.execute("SELECT balance FROM users WHERE profile_id = ?", (profile_id,))
    new_balance = cur.fetchone()[0]
    conn.close()

    add_history(user["telegram_id"], "Списание", -amount, "Списано администратором @colayo")

    try:
        await bot.send_message(
            user["telegram_id"],
            f"⚠️ <b>Списание баланса</b>\n\n"
            f"Администратор @colayo списал у вас <b>-{amount:g} ColaBux</b>.\n"
            f"Ваш текущий баланс: <b>{new_balance:g} ColaBux</b>",
            parse_mode="HTML"
        )
    except Exception as e:
        logging.warning(f"Не удалось уведомить пользователя {user['telegram_id']} о списании: {e}")

    await message.answer(f"✅ У пользователя {user['nickname']} (ID {profile_id}) списано {amount:g} ColaBux. Новый баланс: {new_balance:g}.")
    asyncio.create_task(github_upload_db())

@dp.message(Command("addcode"))
async def admin_add_code(message: Message):
    save_admin_id_if_needed(message.from_user.id, message.from_user.username)
    if message.from_user.username != ADMIN_USERNAME:
        return
    try:
        parts = message.text.split()
        code = parts[1].strip()
        reward = int(parts[2])
        max_act = int(parts[3])
    except Exception:
        await message.answer("Использование: /addcode <код> <награда> <кол-во_активаций>\nПример: /addcode COLABUX10 10 50")
        return

    conn = db_connect()
    cur = conn.cursor()
    cur.execute(
        "INSERT OR REPLACE INTO codes (code, reward, max_activations, used_activations) VALUES (?, ?, ?, 0)",
        (code, reward, max_act)
    )
    conn.commit()
    conn.close()

    await message.answer(f"✅ Промокод <code>{code}</code> создан/обновлён: награда {reward} ColaBux, активаций: {max_act}.", parse_mode="HTML")
    asyncio.create_task(github_upload_db())

@dp.message(Command("backup"))
async def admin_backup(message: Message):
    save_admin_id_if_needed(message.from_user.id, message.from_user.username)
    if message.from_user.username != ADMIN_USERNAME:
        return
    try:
        tmp = create_db_backup_file()
        await message.answer_document(
            FSInputFile(tmp),
            caption=f"📦 Резервная копия базы ColaBux от {datetime.now().strftime('%d.%m.%Y %H:%M')}"
        )
        try:
            os.remove(tmp)
        except Exception:
            pass
    except Exception as e:
        await message.answer(f"❌ Ошибка создания бэкапа: {e}")

@dp.message(Command("restore"))
async def admin_restore(message: Message, state: FSMContext):
    save_admin_id_if_needed(message.from_user.id, message.from_user.username)
    if message.from_user.username != ADMIN_USERNAME:
        return
    await state.set_state(RestoreStates.waiting_file)
    await message.answer("Отправьте файл резервной копии (обычно называется backup_colabux.db или colabux.db):")

@dp.message(RestoreStates.waiting_file, F.document)
async def process_restore_file(message: Message, state: FSMContext):
    if message.from_user.username != ADMIN_USERNAME:
        return
    try:
        destination = DB_NAME
        await bot.download(message.document, destination=destination)
        for ext in ("-wal", "-shm"):
            p = DB_NAME + ext
            if os.path.exists(p):
                try:
                    os.remove(p)
                except Exception:
                    pass
        init_db()
        await state.clear()
        await message.answer("✅ База данных успешно восстановлена из файла! Все балансы и профили возвращены.")
        asyncio.create_task(github_upload_db())
    except Exception as e:
        await state.clear()
        await message.answer(f"❌ Ошибка восстановления БД: {e}")

@dp.message(RestoreStates.waiting_file)
async def process_restore_invalid(message: Message, state: FSMContext):
    if message.text == "🔙 Назад":
        await text_back_to_menu(message, state)
        return
    await message.answer("Пожалуйста, отправьте именно файл .db (документом), а не текст.")

@dp.message(Command("topups"))
async def admin_topups(message: Message):
    save_admin_id_if_needed(message.from_user.id, message.from_user.username)
    if message.from_user.username != ADMIN_USERNAME:
        return
    conn = db_connect()
    cur = conn.cursor()
    cur.execute("SELECT id, nickname, profile_id, amount, order_code, timestamp FROM topup_requests ORDER BY id DESC LIMIT 20")
    rows = cur.fetchall()
    conn.close()
    if not rows:
        await message.answer("Заявок на пополнение нет.")
        return
    text = "📋 <b>Последние заявки на пополнение:</b>\n\n"
    for r in rows:
        text += f"#{r[0]} | {r[1]} (ID: {r[2]}) | Сумма: {r[3]:g} | Код: {r[4]} | {r[5]}\n"
    await message.answer(text, parse_mode="HTML")

@dp.message(Command("withdrawals"))
async def admin_withdrawals(message: Message):
    save_admin_id_if_needed(message.from_user.id, message.from_user.username)
    if message.from_user.username != ADMIN_USERNAME:
        return
    conn = db_connect()
    cur = conn.cursor()
    cur.execute("SELECT withdraw_id, nickname, profile_id, method, amount, timestamp FROM withdrawals ORDER BY withdraw_id DESC LIMIT 20")
    rows = cur.fetchall()
    conn.close()
    if not rows:
        await message.answer("Заявок на вывод нет.")
        return
    text = "📋 <b>Последние выводы:</b>\n\n"
    for r in rows:
        text += f"№{r[0]} | {r[1]} (ID: {r[2]}) | {r[4]} робуксов | {r[3]} | {r[5]}\n"
    await message.answer(text, parse_mode="HTML")

# Автобэкап раз в час админу в личку
async def auto_backup_loop():
    while True:
        await asyncio.sleep(3600)
        admin_id = get_admin_tg_id()
        if not admin_id:
            continue
        try:
            tmp = create_db_backup_file()
            await bot.send_document(
                admin_id,
                FSInputFile(tmp),
                caption=f"📦 Автобэкап базы ColaBux от {datetime.now().strftime('%d.%m.%Y %H:%M')}"
            )
            try:
                os.remove(tmp)
            except Exception:
                pass
        except Exception as e:
            logging.warning(f"Ошибка автобэкапа: {e}")

# ================= ЗАПУСК =================
async def main():
    await github_download_db()
    init_db()
    asyncio.create_task(github_sync_loop())
    asyncio.create_task(auto_backup_loop())
    print(f"Бот {BOT_USERNAME} запущен!")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
