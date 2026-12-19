# -*- coding: utf-8 -*-
import atexit
from datetime import datetime, timedelta
import json
import logging
import mimetypes
import os
import re
import shutil
import signal
import socket
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from flask import Flask
from threading import Thread
import psutil
import telebot
from telebot import types

# --- Flask Keep Alive ---
app = Flask("")


@app.route("/")
def home():
    return "I'm ⏤͟͟͞͞ʀɪᴛᴇꜱʜ ᴇxᴘʟᴏɪᴛꜱ File Host"


def run_flask():
    port = int(os.environ.get("PORT", 8080))
    app.run(host="0.0.0.0", port=port)


def keep_alive():
    t = Thread(target=run_flask)
    t.daemon = True
    t.start()
    print("Flask Keep-Alive server started.")


# --- End Flask Keep Alive ---

# --- Configuration ---
TOKEN = "9205756432:AAGjRGGe7-UfvI3fAiviU4_pW-vArvnyT5I"
OWNER_ID = 8147130832
ADMIN_ID = 8147130832
YOUR_USERNAME = "@AURABHAIY"
SUPPORT_CONTACT_ID = 8147130832  # For the "Write Message" button in Help
UPDATE_CHANNEL = "https://t.me/OSINT_HACKING"

# --- Force Subscribe Config ---
FORCE_SUB_CHANNELS = [
    {
        "name": "JOIN",
        "chat_id": "@PROBLEM_SOLUTION04",
        "url": "https://t.me/PROBLEM_SOLUTION04",
    },
    {
        "name": "JOIN",
        "chat_id": "@AuraDarkNetwork1",
        "url": "https://t.me/AuraDarkNetwork1",
    },
]

# Folder setup - using absolute paths
BASE_DIR = os.path.abspath(os.path.dirname(__file__))
UPLOAD_BOTS_DIR = os.path.join(BASE_DIR, "upload_bots")
IROTECH_DIR = os.path.join(BASE_DIR, "inf")
DATABASE_PATH = os.path.join(IROTECH_DIR, "bot_data.db")

# File upload limits
FREE_USER_LIMIT = 2  # Default free limit
SUBSCRIBED_USER_LIMIT = 15
ADMIN_LIMIT = 999
OWNER_LIMIT = float("inf")

# Create necessary directories
os.makedirs(UPLOAD_BOTS_DIR, exist_ok=True)
os.makedirs(IROTECH_DIR, exist_ok=True)

# Initialize bot
bot = telebot.TeleBot(TOKEN)

# ---------------------------------------------------------------------------
# Bot API 9.4 colored-button compatibility patch
# ---------------------------------------------------------------------------
def _patch_button_style(button_cls):
    _orig_init = button_cls.__init__

    def _new_init(self, *args, style=None, icon_custom_emoji_id=None, **kwargs):
        _orig_init(self, *args, **kwargs)
        self.style = style
        self.icon_custom_emoji_id = icon_custom_emoji_id

    button_cls.__init__ = _new_init

    for dict_method_name in ("to_dict", "to_dic"):
        if hasattr(button_cls, dict_method_name):
            _orig_dict_method = getattr(button_cls, dict_method_name)

            def _new_dict_method(self, _orig=_orig_dict_method):
                d = _orig(self)
                if getattr(self, "style", None):
                    d["style"] = self.style
                if getattr(self, "icon_custom_emoji_id", None):
                    d["icon_custom_emoji_id"] = self.icon_custom_emoji_id
                return d

            setattr(button_cls, dict_method_name, _new_dict_method)

_patch_button_style(types.InlineKeyboardButton)
_patch_button_style(types.KeyboardButton)
# ---------------------------------------------------------------------------


# --- Data structures ---
bot_scripts = {}
user_subscriptions = {}
user_files = {}
active_users = set()
admin_ids = {ADMIN_ID, OWNER_ID}
user_profiles = {}  # user_id -> {"name": ..., "username": ...}
banned_users = set()
bot_settings_cache = {}  # key -> value, generic settings store (FAQ, Terms, free limit, etc.)
user_limit_overrides = {}  # user_id -> custom file limit (overrides tier-based default)
bot_locked = False
user_selected_plan = {}  # Temp state for upload flow

# --- Malware Detection Configuration ---
MALWARE_SIGNATURES = [
    b"MZ",  # Windows executable
    b"\x7fELF",  # Linux executable
    b"\xfe\xed\xfa",  # Mach-O binary
    b"\xce\xfa\xed\xfe",  # Mach-O binary (reverse)
    b"PK",  # ZIP archive
    b"Rar!",  # RAR archive
]

ENCRYPTED_FILE_INDICATORS = [
    b"openssl",
    b"encrypted",
    b"cipher",
    b"AES",
    b"DES",
    b"RSA",
    b"GPG",
    b"PGP",
]

SUSPICIOUS_KEYWORDS = [
    b"ransomware",
    b"trojan",
    b"virus",
    b"malware",
    b"backdoor",
    b"exploit",
    b"payload",
    b"botnet",
    b"keylogger",
    b"rootkit",
]

# --- Logging Setup ---
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

# --- Command Button Layouts ---
COMMAND_BUTTONS_LAYOUT_USER_SPEC = [
    ["📣 Updates Channel"],
    ["📤 Upload File", "📁 Check Files"],
    ["⚡ Bot Speed", "📊 Statistics"],
    ["📞 Contact Owner"],
    ["📦 Manual Install", "🆘 Help"],
]

ADMIN_COMMAND_BUTTONS_LAYOUT_USER_SPEC = [
    ["📣 Updates Channel"],
    ["📤 Upload File", "📁 Check Files"],
    ["⚡ Bot Speed", "📊 Statistics"],
    ["📞 Contact Owner", "🛡️ Admin Panel"],
    ["📦 Manual Install", "🆘 Help"],
]

# --- Database Setup ---
DB_LOCK = threading.Lock()


def init_db():
    """Initialize the database with required tables"""
    logger.info(f"Initializing database at: {DATABASE_PATH}")
    try:
        conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
        c = conn.cursor()
        c.execute(
            """CREATE TABLE IF NOT EXISTS subscriptions
                     (user_id INTEGER PRIMARY KEY, plan_name TEXT, expiry TEXT)"""
        )
        try:
            c.execute("ALTER TABLE subscriptions ADD COLUMN warned INTEGER DEFAULT 0")
        except sqlite3.OperationalError:
            pass  # Column already exists
        try:
            c.execute(
                "ALTER TABLE subscriptions ADD COLUMN expired_notified INTEGER DEFAULT 0"
            )
        except sqlite3.OperationalError:
            pass  # Column already exists
        c.execute(
            """CREATE TABLE IF NOT EXISTS user_files
                     (user_id INTEGER, file_name TEXT, file_type TEXT,
                      status TEXT DEFAULT 'approved',
                      PRIMARY KEY (user_id, file_name))"""
        )
        try:
            c.execute(
                "ALTER TABLE user_files ADD COLUMN status TEXT DEFAULT 'approved'"
            )
        except sqlite3.OperationalError:
            pass  # Column already exists
        c.execute(
            """CREATE TABLE IF NOT EXISTS active_users
                     (user_id INTEGER PRIMARY KEY)"""
        )
        c.execute(
            """CREATE TABLE IF NOT EXISTS admins
                     (user_id INTEGER PRIMARY KEY)"""
        )
        c.execute(
            """CREATE TABLE IF NOT EXISTS plans
                     (plan_id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, file_limit INTEGER, price TEXT, duration INTEGER, buy_link TEXT)"""
        )
        c.execute(
            """CREATE TABLE IF NOT EXISTS force_sub_channels
                     (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, chat_id TEXT, url TEXT)"""
        )
        c.execute(
            """CREATE TABLE IF NOT EXISTS bot_settings
                     (key TEXT PRIMARY KEY, value TEXT)"""
        )
        c.execute(
            """CREATE TABLE IF NOT EXISTS user_limits
                     (user_id INTEGER PRIMARY KEY, file_limit INTEGER)"""
        )
        c.execute(
            """CREATE TABLE IF NOT EXISTS user_profiles
                     (user_id INTEGER PRIMARY KEY, name TEXT, username TEXT, last_seen TEXT)"""
        )
        try:
            c.execute("ALTER TABLE user_profiles ADD COLUMN joined_at TEXT")
        except sqlite3.OperationalError:
            pass  # Column already exists
        c.execute(
            """CREATE TABLE IF NOT EXISTS ban_log
                     (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER,
                      action TEXT, reason TEXT, admin_id INTEGER, timestamp TEXT)"""
        )
        c.execute(
            """CREATE TABLE IF NOT EXISTS sales_log
                     (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER,
                      plan_name TEXT, price TEXT, admin_id INTEGER, timestamp TEXT)"""
        )
        c.execute(
            """CREATE TABLE IF NOT EXISTS banned_users
                     (user_id INTEGER PRIMARY KEY, banned_at TEXT, reason TEXT)"""
        )

        # Seed force-sub channels table with the existing default (only if empty)
        c.execute("SELECT COUNT(*) FROM force_sub_channels")
        if c.fetchone()[0] == 0:
            for ch in FORCE_SUB_CHANNELS:
                c.execute(
                    "INSERT INTO force_sub_channels (name, chat_id, url) VALUES (?, ?, ?)",
                    (ch["name"], ch["chat_id"], ch["url"]),
                )

        # Seed update channel setting (only if not already set)
        c.execute(
            "INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('update_channel', ?)",
            (UPDATE_CHANNEL,),
        )
        c.execute(
            "INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('faq_text', 'No FAQ available yet.')"
        )
        c.execute(
            "INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('terms_text', 'No Terms & Conditions set yet.')"
        )
        c.execute(
            "INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('free_user_limit', ?)",
            (str(FREE_USER_LIMIT),),
        )
        c.execute(
            "INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('bot_off_message', '🔴 Bot is currently off. Please try again later.')"
        )
        c.execute(
            "INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('auto_approve_paid', 'false')"
        )
        c.execute(
            "INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('contact_owner_username', ?)",
            (YOUR_USERNAME,),
        )

        c.execute(
            "INSERT OR IGNORE INTO admins (user_id) VALUES (?)", (OWNER_ID,)
        )
        if ADMIN_ID != OWNER_ID:
            c.execute(
                "INSERT OR IGNORE INTO admins (user_id) VALUES (?)", (ADMIN_ID,)
            )

        conn.commit()
        conn.close()
        logger.info("Database initialized successfully.")
    except Exception as e:
        logger.error(f"❌ Database initialization error: {e}", exc_info=True)


def load_data():
    """Load data from database into memory"""
    logger.info("Loading data from database...")
    try:
        conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
        c = conn.cursor()

        c.execute("SELECT user_id, plan_name, expiry FROM subscriptions")
        for row in c.fetchall():
            user_id = row[0]
            plan_name = row[1] if len(row) > 2 else "Premium"
            expiry = row[-1]
            try:
                user_subscriptions[user_id] = {
                    "plan_name": plan_name,
                    "expiry": datetime.fromisoformat(expiry),
                }
            except ValueError:
                logger.warning(
                    f"⚠️ Invalid expiry date format for user {user_id}: {expiry}. Skipping."
                )

        c.execute(
            "SELECT user_id, file_name, file_type, COALESCE(status, 'approved') FROM user_files"
        )
        for user_id, file_name, file_type, status in c.fetchall():
            if user_id not in user_files:
                user_files[user_id] = []
            user_files[user_id].append((file_name, file_type, status))

        c.execute("SELECT user_id FROM active_users")
        active_users.update(user_id for (user_id,) in c.fetchall())

        c.execute("SELECT user_id FROM admins")
        admin_ids.update(user_id for (user_id,) in c.fetchall())

        c.execute("SELECT id, name, chat_id, url FROM force_sub_channels")
        rows = c.fetchall()
        if rows:
            FORCE_SUB_CHANNELS.clear()
            for ch_id, name, chat_id, url in rows:
                FORCE_SUB_CHANNELS.append(
                    {"db_id": ch_id, "name": name, "chat_id": chat_id, "url": url}
                )

        global UPDATE_CHANNEL
        c.execute(
            "SELECT value FROM bot_settings WHERE key = 'update_channel'"
        )
        row = c.fetchone()
        if row:
            UPDATE_CHANNEL = row[0]

        c.execute("SELECT key, value FROM bot_settings")
        bot_settings_cache.update(dict(c.fetchall()))

        c.execute("SELECT user_id, file_limit FROM user_limits")
        for uid, lim in c.fetchall():
            user_limit_overrides[uid] = lim

        c.execute(
            "SELECT user_id, name, username, last_seen, joined_at FROM user_profiles"
        )
        for uid, name, uname, last_seen, joined_at in c.fetchall():
            user_profiles[uid] = {
                "name": name,
                "username": uname,
                "last_seen": last_seen,
                "joined_at": joined_at,
            }

        c.execute("SELECT user_id FROM banned_users")
        banned_users.update(uid for (uid,) in c.fetchall())

        conn.close()
        logger.info(f"Data loaded successfully.")
    except Exception as e:
        logger.error(f"❌ Error loading data: {e}", exc_info=True)


init_db()
load_data()


# --- Database Helper Operations ---
def add_plan_db(name, file_limit, price, duration, buy_link):
    with DB_LOCK:
        conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
        c = conn.cursor()
        c.execute(
            "INSERT INTO plans (name, file_limit, price, duration, buy_link) VALUES (?, ?, ?, ?, ?)",
            (name, file_limit, price, duration, buy_link),
        )
        conn.commit()
        conn.close()


def get_all_plans():
    conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
    c = conn.cursor()
    c.execute(
        "SELECT plan_id, name, file_limit, price, duration, buy_link FROM plans"
    )
    plans = c.fetchall()
    conn.close()
    return plans


def get_plan_by_id(plan_id):
    conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
    c = conn.cursor()
    c.execute(
        "SELECT plan_id, name, file_limit, price, duration, buy_link FROM plans WHERE plan_id = ?",
        (plan_id,),
    )
    plan = c.fetchone()
    conn.close()
    return plan


def delete_plan_db(plan_id):
    with DB_LOCK:
        conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
        c = conn.cursor()
        c.execute("DELETE FROM plans WHERE plan_id = ?", (plan_id,))
        conn.commit()
        conn.close()


# --- Malware Detection Functions ---
def is_suspicious_file(file_content, file_name):
    file_lower = file_name.lower()
    suspicious_extensions = [
        ".exe",
        ".dll",
        ".bat",
        ".cmd",
        ".scr",
        ".com",
        ".pif",
        ".application",
        ".gadget",
        ".msi",
        ".msp",
        ".com",
        ".scr",
        ".hta",
        ".cpl",
        ".msc",
        ".jar",
        ".bin",
        ".deb",
        ".rpm",
        ".apk",
        ".app",
        ".dmg",
        ".iso",
        ".img",
    ]
    if any(file_lower.endswith(ext) for ext in suspicious_extensions):
        return True, f"Suspicious file extension: {file_name}"
    for signature in MALWARE_SIGNATURES:
        if file_content.startswith(signature):
            return True, f"Malware signature detected: {signature}"
    sample_size = min(len(file_content), 4096)
    file_sample = file_content[:sample_size]
    for indicator in ENCRYPTED_FILE_INDICATORS:
        if indicator in file_sample:
            return (
                True,
                f"Encrypted file indicator: {indicator.decode('utf-8', errors='ignore')}",
            )
    sample_text = file_sample.decode("utf-8", errors="ignore").lower()
    for keyword in SUSPICIOUS_KEYWORDS:
        if keyword.decode("utf-8").lower() in sample_text:
            return True, f"Suspicious keyword found: {keyword.decode('utf-8')}"
    return False, "File appears safe"


def scan_file_for_malware(file_content, file_name, user_id):
    if user_id == OWNER_ID:
        return True, "Owner bypassed security check"
    is_suspicious, reason = is_suspicious_file(file_content, file_name)
    if is_suspicious:
        logger.warning(
            f"🚨 Malware detected in {file_name} from user {user_id}: {reason}"
        )
        return False, f"Security violation: {reason}"
    return True, "File passed security check"


# --- Helper Functions ---
def get_user_folder(user_id):
    user_folder = os.path.join(UPLOAD_BOTS_DIR, str(user_id))
    os.makedirs(user_folder, exist_ok=True)
    return user_folder


# --- Force Subscribe Helpers ---
def get_unjoined_channels(user_id):
    """Returns the list of FORCE_SUB_CHANNELS the user has NOT joined.
    If membership can't be verified (e.g. bot isn't admin there), that
    channel is skipped from the check instead of blocking everyone."""
    unjoined = []
    for ch in FORCE_SUB_CHANNELS:
        try:
            member = bot.get_chat_member(ch["chat_id"], user_id)
            if member.status in ("left", "kicked"):
                unjoined.append(ch)
        except Exception as e:
            logger.warning(
                f"Force-sub check failed for {ch['chat_id']} (bot may not be admin there): {e}"
            )
    return unjoined


def send_force_sub_prompt(chat_id, unjoined_channels):
    markup = types.InlineKeyboardMarkup(row_width=1)
    for ch in unjoined_channels:
        markup.add(types.InlineKeyboardButton(ch["name"], url=ch["url"]))
    markup.add(
        types.InlineKeyboardButton("✅ VERIFY", callback_data="verify_fsub", style="success")
    )
    bot.send_message(
        chat_id,
        "📢 **IMPORTANT: JOIN OUR CHANNEL FIRST**\n\n"
        "👉 Tap **JOIN** below, then tap **VERIFY**.",
        reply_markup=markup,
        parse_mode="Markdown",
    )


def enforce_force_sub(user_id, chat_id):
    """Returns True if the user has joined all required channels.
    Otherwise sends the join prompt and returns False.
    Owner/Admins always bypass this check."""
    if user_id == OWNER_ID or user_id in admin_ids:
        return True
    unjoined = get_unjoined_channels(user_id)
    if unjoined:
        send_force_sub_prompt(chat_id, unjoined)
        return False
    return True


def get_user_file_limit(user_id):
    if user_id in user_limit_overrides:
        return user_limit_overrides[user_id]
    if user_id == OWNER_ID:
        return OWNER_LIMIT
    if user_id in admin_ids:
        return ADMIN_LIMIT
    if (
        user_id in user_subscriptions
        and user_subscriptions[user_id]["expiry"] > datetime.now()
    ):
        return SUBSCRIBED_USER_LIMIT
    return get_free_user_limit()


def get_user_file_count(user_id):
    return len(user_files.get(user_id, []))


def get_free_port():
    """Finds a free OS-assigned TCP port. Used to give each hosted script
    its own PORT env var, so scripts that run their own keep-alive web
    server (reading os.environ.get('PORT', 8080), a very common pattern)
    don't all try to bind the same port and crash on startup."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("", 0))
        return s.getsockname()[1]


def is_bot_running(script_owner_id, file_name):
    script_key = f"{script_owner_id}_{file_name}"
    script_info = bot_scripts.get(script_key)
    if script_info and script_info.get("process"):
        try:
            proc = psutil.Process(script_info["process"].pid)
            is_running = (
                proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE
            )
            if not is_running:
                if (
                    "log_file" in script_info
                    and hasattr(script_info["log_file"], "close")
                    and not script_info["log_file"].closed
                ):
                    try:
                        script_info["log_file"].close()
                    except Exception:
                        pass
                if script_key in bot_scripts:
                    del bot_scripts[script_key]
            return is_running
        except psutil.NoSuchProcess:
            if script_key in bot_scripts:
                del bot_scripts[script_key]
            return False
        except Exception:
            return False
    return False


def kill_process_tree(process_info):
    try:
        if (
            "log_file" in process_info
            and hasattr(process_info["log_file"], "close")
            and not process_info["log_file"].closed
        ):
            try:
                process_info["log_file"].close()
            except Exception:
                pass
        process = process_info.get("process")
        if process and hasattr(process, "pid"):
            pid = process.pid
            if pid:
                parent = psutil.Process(pid)
                for child in parent.children(recursive=True):
                    try:
                        child.terminate()
                    except Exception:
                        pass
                try:
                    parent.terminate()
                except Exception:
                    pass
    except Exception as e:
        logger.error(f"❌ Error killing process: {e}")


# --- Module / Package Mapping ---
TELEGRAM_MODULES = {
    "telebot": "pyTelegramBotAPI",
    "telegram": "python-telegram-bot",
    "python_telegram_bot": "python-telegram-bot",
    "aiogram": "aiogram",
    "pyrogram": "pyrogram",
    "telethon": "telethon",
    "bs4": "beautifulsoup4",
    "requests": "requests",
    "pillow": "Pillow",
    "cv2": "opencv-python",
    "flask": "Flask",
    "psutil": "psutil",
}


# --- Automatic & Guided Script Running ---
def monitor_and_guide_error(
    process, log_file_path, script_owner_id, file_name, message_obj_for_reply
):
    """Checks the running script in the background and, if there is an error, informs the user with a button"""
    time.sleep(3)
    if process.poll() is not None:
        try:
            with open(log_file_path, "r", encoding="utf-8", errors="ignore") as f:
                log_content = f.read()

            match_py = re.search(
                r"(?:ModuleNotFoundError|ImportError): No module named '(.+?)'",
                log_content,
            )
            match_js = re.search(r"Cannot find module '(.+?)'", log_content)

            missing_module = None
            if match_py:
                missing_module = match_py.group(1).split(".")[0].strip("'\"")
            elif match_js:
                missing_module = match_js.group(1).split("/")[0].strip("'\"")

            if missing_module:
                pkg_name = TELEGRAM_MODULES.get(
                    missing_module.lower(), missing_module
                )
                ext = os.path.splitext(file_name)[1].lower()
                cmd_text = (
                    f"npm install {pkg_name}"
                    if ext == ".js"
                    else f"pip install {pkg_name}"
                )

                error_msg = (
                    f"⚠️ **File failed to run!**\n\n"
                    f"📄 **File:** `{file_name}`\n"
                    f"❌ **Problem:** The `{missing_module}` module is missing in your code.\n"
                    f"💻 **Required command:** `{cmd_text}`\n\n"
                    f"👇 *Press the button below to install the module directly:*"
                )

                markup = types.InlineKeyboardMarkup()
                markup.add(
                    types.InlineKeyboardButton(
                        f"📦 Install {pkg_name}",
                        callback_data=f"instmod_{script_owner_id}_{missing_module}_{file_name}", style="primary")
                )
                markup.add(
                    types.InlineKeyboardButton(
                        "📄 View Error Logs",
                        callback_data=f"viewlog_{script_owner_id}_{file_name}", style="primary")
                )

                safe_send(script_owner_id, error_msg, reply_markup=markup)
            else:
                error_msg = (
                    f"⚠️ **An error (Syntax/Runtime Error) was found in your code!**\n\n"
                    f"📄 **File:** `{file_name}`\n"
                    f"Click the **View Logs** button below to see the specific error."
                )
                markup = types.InlineKeyboardMarkup()
                markup.add(
                    types.InlineKeyboardButton(
                        "📄 View Error Logs",
                        callback_data=f"viewlog_{script_owner_id}_{file_name}", style="primary")
                )
                safe_send(script_owner_id, error_msg, reply_markup=markup)
        except Exception as e:
            logger.error(f"Error checking log file: {e}")


def safe_next_step(msg, callback):
    """Wraps register_next_step_handler so that if the user taps a menu
    button (or sends a slash command) instead of answering the prompt,
    the pending action is silently cancelled and that button/command
    runs directly instead of being fed into the waiting parser as raw
    text — no extra 'cancelled' message, just the command itself."""

    def wrapper(message):
        text = message.text or ""
        user_id = message.from_user.id

        if text in BUTTON_MAPPING or text.startswith("/"):
            if is_banned(user_id):
                bot.reply_to(message, "🚫 **You are banned from using this bot.**")
                return
            if bot_locked and user_id not in admin_ids:
                bot.reply_to(message, get_bot_off_message())
                return
            if text == "/start":
                _logic_send_welcome(message)
            elif text == "/plans":
                if enforce_force_sub(user_id, message.chat.id):
                    _logic_view_plans(message)
            elif text == "/checkfiles":
                if enforce_force_sub(user_id, message.chat.id):
                    _logic_check_files(message)
            elif text in BUTTON_MAPPING:
                if enforce_force_sub(user_id, message.chat.id):
                    touch_last_seen(user_id)
                    BUTTON_MAPPING[text](message)
            return

        callback(message)

    bot.register_next_step_handler(msg, wrapper)


def notify_admin_log(text):
    """Sends an activity log message to the Owner and all Admins."""
    for aid in admin_ids | {OWNER_ID}:
        try:
            safe_send(aid, text)
        except Exception as e:
            logger.warning(f"Could not send admin log to {aid}: {e}")


def run_script(
    script_path, script_owner_id, user_folder, file_name, message_obj_for_reply
):
    script_key = f"{script_owner_id}_{file_name}"
    try:
        log_file_path = os.path.join(
            user_folder, f"{os.path.splitext(file_name)[0]}.log"
        )
        log_file = open(log_file_path, "w", encoding="utf-8", errors="ignore")
        script_env = os.environ.copy()
        script_env["PORT"] = str(get_free_port())
        process = subprocess.Popen(
            [sys.executable, script_path],
            cwd=user_folder,
            stdout=log_file,
            stderr=log_file,
            stdin=subprocess.PIPE,
            env=script_env,
        )

        bot_scripts[script_key] = {
            "process": process,
            "log_file": log_file,
            "file_name": file_name,
            "script_owner_id": script_owner_id,
            "start_time": datetime.now(),
            "user_folder": user_folder,
            "type": "py",
            "script_key": script_key,
        }

        # Always notify the actual file owner directly — message_obj_for_reply
        # may belong to an admin's chat (e.g. when an admin approves someone
        # else's file), so replying to it would send the confirmation to the
        # wrong person and leave the real owner with no visible response.
        safe_send(
            script_owner_id,
            f"🚀 **Python script '{file_name}' started!** (PID: `{process.pid}`)",
        )

        notify_admin_log(
            f"🟢 **Bot Started**\n\n"
            f"👤 **User:** `{script_owner_id}`\n"
            f"📄 **File:** `{file_name}`\n"
            f"🕒 **Time:** `{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}`"
        )

        threading.Thread(
            target=monitor_and_guide_error,
            args=(
                process,
                log_file_path,
                script_owner_id,
                file_name,
                message_obj_for_reply,
            ),
        ).start()

    except Exception as e:
        safe_send(script_owner_id, f"❌ **Error running script:** {str(e)}")


def run_js_script(
    script_path, script_owner_id, user_folder, file_name, message_obj_for_reply
):
    script_key = f"{script_owner_id}_{file_name}"
    try:
        log_file_path = os.path.join(
            user_folder, f"{os.path.splitext(file_name)[0]}.log"
        )
        log_file = open(log_file_path, "w", encoding="utf-8", errors="ignore")
        script_env = os.environ.copy()
        script_env["PORT"] = str(get_free_port())
        process = subprocess.Popen(
            ["node", script_path],
            cwd=user_folder,
            stdout=log_file,
            stderr=log_file,
            stdin=subprocess.PIPE,
            env=script_env,
        )

        bot_scripts[script_key] = {
            "process": process,
            "log_file": log_file,
            "file_name": file_name,
            "script_owner_id": script_owner_id,
            "start_time": datetime.now(),
            "user_folder": user_folder,
            "type": "js",
            "script_key": script_key,
        }

        safe_send(
            script_owner_id,
            f"🚀 **JS script '{file_name}' started!** (PID: `{process.pid}`)",
        )

        notify_admin_log(
            f"🟢 **Bot Started**\n\n"
            f"👤 **User:** `{script_owner_id}`\n"
            f"📄 **File:** `{file_name}`\n"
            f"🕒 **Time:** `{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}`"
        )

        threading.Thread(
            target=monitor_and_guide_error,
            args=(
                process,
                log_file_path,
                script_owner_id,
                file_name,
                message_obj_for_reply,
            ),
        ).start()

    except Exception as e:
        safe_send(script_owner_id, f"❌ **Error running JS script:** {str(e)}")


# --- Database Operations ---
def save_user_file(user_id, file_name, file_type="py", status="approved"):
    with DB_LOCK:
        conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
        c = conn.cursor()
        c.execute(
            "INSERT OR REPLACE INTO user_files (user_id, file_name, file_type, status) VALUES (?, ?, ?, ?)",
            (user_id, file_name, file_type, status),
        )
        conn.commit()
        conn.close()
        if user_id not in user_files:
            user_files[user_id] = []
        user_files[user_id] = [
            (fn, ft, st) for fn, ft, st in user_files[user_id] if fn != file_name
        ]
        user_files[user_id].append((file_name, file_type, status))


def update_file_status_db(user_id, file_name, status):
    with DB_LOCK:
        conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
        c = conn.cursor()
        c.execute(
            "UPDATE user_files SET status=? WHERE user_id=? AND file_name=?",
            (status, user_id, file_name),
        )
        conn.commit()
        conn.close()
        if user_id in user_files:
            user_files[user_id] = [
                (fn, ft, status) if fn == file_name else (fn, ft, st)
                for fn, ft, st in user_files[user_id]
            ]


def get_file_record(user_id, file_name):
    """Returns (file_type, status) for a given file, or (None, None) if not found."""
    for fn, ft, st in user_files.get(user_id, []):
        if fn == file_name:
            return ft, st
    return None, None


def remove_user_file_db(user_id, file_name):
    with DB_LOCK:
        conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
        c = conn.cursor()
        c.execute(
            "DELETE FROM user_files WHERE user_id = ? AND file_name = ?",
            (user_id, file_name),
        )
        conn.commit()
        conn.close()
        if user_id in user_files:
            user_files[user_id] = [
                f for f in user_files[user_id] if f[0] != file_name
            ]


def add_active_user(user_id):
    active_users.add(user_id)
    with DB_LOCK:
        conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
        c = conn.cursor()
        c.execute(
            "INSERT OR IGNORE INTO active_users (user_id) VALUES (?)", (user_id,)
        )
        conn.commit()
        conn.close()


def save_subscription(user_id, plan_name, expiry):
    with DB_LOCK:
        conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
        c = conn.cursor()
        c.execute(
            "INSERT OR REPLACE INTO subscriptions (user_id, plan_name, expiry, warned, expired_notified) VALUES (?, ?, ?, 0, 0)",
            (user_id, plan_name, expiry.isoformat()),
        )
        conn.commit()
        conn.close()
        user_subscriptions[user_id] = {"plan_name": plan_name, "expiry": expiry}


def remove_subscription_db(user_id):
    with DB_LOCK:
        conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
        c = conn.cursor()
        c.execute("DELETE FROM subscriptions WHERE user_id = ?", (user_id,))
        conn.commit()
        conn.close()
        if user_id in user_subscriptions:
            del user_subscriptions[user_id]


def add_force_sub_channel_db(name, chat_id, url):
    with DB_LOCK:
        conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
        c = conn.cursor()
        c.execute(
            "INSERT INTO force_sub_channels (name, chat_id, url) VALUES (?, ?, ?)",
            (name, chat_id, url),
        )
        new_id = c.lastrowid
        conn.commit()
        conn.close()
        FORCE_SUB_CHANNELS.append(
            {"db_id": new_id, "name": name, "chat_id": chat_id, "url": url}
        )


def remove_force_sub_channel_db(db_id):
    with DB_LOCK:
        conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
        c = conn.cursor()
        c.execute("DELETE FROM force_sub_channels WHERE id = ?", (db_id,))
        conn.commit()
        conn.close()
        FORCE_SUB_CHANNELS[:] = [
            ch for ch in FORCE_SUB_CHANNELS if ch.get("db_id") != db_id
        ]


def set_update_channel_db(new_link):
    global UPDATE_CHANNEL
    with DB_LOCK:
        conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
        c = conn.cursor()
        c.execute(
            "INSERT OR REPLACE INTO bot_settings (key, value) VALUES ('update_channel', ?)",
            (new_link,),
        )
        conn.commit()
        conn.close()
        UPDATE_CHANNEL = new_link


def get_setting(key, default=""):
    return bot_settings_cache.get(key, default)


def set_setting(key, value):
    with DB_LOCK:
        conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
        c = conn.cursor()
        c.execute(
            "INSERT OR REPLACE INTO bot_settings (key, value) VALUES (?, ?)",
            (key, value),
        )
        conn.commit()
        conn.close()
        bot_settings_cache[key] = value


def get_faq_text():
    return f"❓ **FAQ**\n\n{get_setting('faq_text', 'No FAQ available yet.')}"


def get_terms_text():
    return f"📄 **Terms & Conditions**\n\n{get_setting('terms_text', 'No Terms & Conditions set yet.')}"


def get_free_user_limit():
    try:
        return int(get_setting("free_user_limit", str(FREE_USER_LIMIT)))
    except (TypeError, ValueError):
        return FREE_USER_LIMIT


def get_bot_off_message():
    return get_setting(
        "bot_off_message", "🔴 Bot is currently off. Please try again later."
    )


def is_auto_approve_paid_enabled():
    return get_setting("auto_approve_paid", "false") == "true"


def get_contact_owner_username():
    return get_setting("contact_owner_username", YOUR_USERNAME)


def has_active_subscription(user_id):
    return (
        user_id in user_subscriptions
        and user_subscriptions[user_id]["expiry"] > datetime.now()
    )


def set_user_limit_override(user_id, limit):
    with DB_LOCK:
        conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
        c = conn.cursor()
        c.execute(
            "INSERT OR REPLACE INTO user_limits (user_id, file_limit) VALUES (?, ?)",
            (user_id, limit),
        )
        conn.commit()
        conn.close()
        user_limit_overrides[user_id] = limit


def remove_user_limit_override(user_id):
    with DB_LOCK:
        conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
        c = conn.cursor()
        c.execute("DELETE FROM user_limits WHERE user_id = ?", (user_id,))
        conn.commit()
        conn.close()
        user_limit_overrides.pop(user_id, None)


def ban_user_db(user_id, reason=None, admin_id=None):
    now = datetime.now().isoformat()
    with DB_LOCK:
        conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
        c = conn.cursor()
        c.execute(
            "INSERT OR REPLACE INTO banned_users (user_id, banned_at, reason) VALUES (?, ?, ?)",
            (user_id, now, reason),
        )
        c.execute(
            "INSERT INTO ban_log (user_id, action, reason, admin_id, timestamp) VALUES (?, 'ban', ?, ?, ?)",
            (user_id, reason, admin_id, now),
        )
        conn.commit()
        conn.close()
        banned_users.add(user_id)


def unban_user_db(user_id, admin_id=None):
    now = datetime.now().isoformat()
    with DB_LOCK:
        conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
        c = conn.cursor()
        c.execute("DELETE FROM banned_users WHERE user_id = ?", (user_id,))
        c.execute(
            "INSERT INTO ban_log (user_id, action, reason, admin_id, timestamp) VALUES (?, 'unban', NULL, ?, ?)",
            (user_id, admin_id, now),
        )
        conn.commit()
        conn.close()
        banned_users.discard(user_id)


def get_ban_log(user_id=None, limit=20):
    conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
    c = conn.cursor()
    if user_id is not None:
        c.execute(
            "SELECT user_id, action, reason, admin_id, timestamp FROM ban_log WHERE user_id = ? ORDER BY id DESC LIMIT ?",
            (user_id, limit),
        )
    else:
        c.execute(
            "SELECT user_id, action, reason, admin_id, timestamp FROM ban_log ORDER BY id DESC LIMIT ?",
            (limit,),
        )
    rows = c.fetchall()
    conn.close()
    return rows


def log_sale(user_id, plan_name, price, admin_id):
    with DB_LOCK:
        conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
        c = conn.cursor()
        c.execute(
            "INSERT INTO sales_log (user_id, plan_name, price, admin_id, timestamp) VALUES (?, ?, ?, ?, ?)",
            (user_id, plan_name, price, admin_id, datetime.now().isoformat()),
        )
        conn.commit()
        conn.close()


def get_sales_log(limit=200):
    conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
    c = conn.cursor()
    c.execute(
        "SELECT user_id, plan_name, price, admin_id, timestamp FROM sales_log ORDER BY id DESC LIMIT ?",
        (limit,),
    )
    rows = c.fetchall()
    conn.close()
    return rows


def is_banned(user_id):
    return user_id in banned_users and user_id != OWNER_ID


def save_user_profile(user_id, name, username):
    now = datetime.now().isoformat()
    with DB_LOCK:
        conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
        c = conn.cursor()
        c.execute("SELECT joined_at FROM user_profiles WHERE user_id = ?", (user_id,))
        row = c.fetchone()
        joined_at = row[0] if row and row[0] else now
        c.execute(
            "INSERT OR REPLACE INTO user_profiles (user_id, name, username, last_seen, joined_at) VALUES (?, ?, ?, ?, ?)",
            (user_id, name, username, now, joined_at),
        )
        conn.commit()
        conn.close()
        user_profiles[user_id] = {
            "name": name,
            "username": username,
            "last_seen": now,
            "joined_at": joined_at,
        }


def touch_last_seen(user_id):
    """Lightweight update of last_seen only, called on every interaction
    (button click, callback) so Activity/Inactive reports stay accurate
    without rewriting name/username each time."""
    if user_id not in user_profiles:
        return  # Profile will be created on their next /start
    now = datetime.now().isoformat()
    with DB_LOCK:
        conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
        c = conn.cursor()
        c.execute(
            "UPDATE user_profiles SET last_seen = ? WHERE user_id = ?", (now, user_id)
        )
        conn.commit()
        conn.close()
        user_profiles[user_id]["last_seen"] = now


def add_admin_db(user_id):
    with DB_LOCK:
        conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
        c = conn.cursor()
        c.execute(
            "INSERT OR IGNORE INTO admins (user_id) VALUES (?)", (user_id,)
        )
        conn.commit()
        conn.close()
        admin_ids.add(user_id)


def remove_admin_db(user_id):
    with DB_LOCK:
        conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
        c = conn.cursor()
        c.execute("DELETE FROM admins WHERE user_id = ?", (user_id,))
        conn.commit()
        conn.close()
        admin_ids.discard(user_id)


# --- Menu Creation ---
def create_reply_keyboard_main_menu(user_id):
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    layout_to_use = (
        ADMIN_COMMAND_BUTTONS_LAYOUT_USER_SPEC
        if user_id in admin_ids
        else COMMAND_BUTTONS_LAYOUT_USER_SPEC
    )
    for row in layout_to_use:
        markup.add(*[types.KeyboardButton(text, style="primary") for text in row])
    return markup


def create_admin_panel_inline():
    pending_count = sum(
        1
        for files in user_files.values()
        for _, _, status in files
        if status == "pending"
    )
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton("➕ 𝗔𝗱𝗱 𝗣𝗹𝗮𝗻", callback_data="add_plan_init", style="success"),
        types.InlineKeyboardButton(
            "🗑️ 𝗠𝗮𝗻𝗮𝗴𝗲 𝗣𝗹𝗮𝗻𝘀", callback_data="manage_plans", style="danger"),
    )
    markup.add(
        types.InlineKeyboardButton(
            "💎 𝗔𝗱𝗱 𝗦𝘂𝗯𝘀𝗰𝗿𝗶𝗽𝘁𝗶𝗼𝗻", callback_data="add_subscription", style="primary"),
        types.InlineKeyboardButton(
            "❌ 𝗥𝗲𝗺𝗼𝘃𝗲 𝗦𝘂𝗯", callback_data="remove_subscription", style="danger"),
    )
    markup.add(
        types.InlineKeyboardButton("👑 𝗔𝗱𝗱 𝗔𝗱𝗺𝗶𝗻", callback_data="add_admin", style="primary"),
        types.InlineKeyboardButton(
            "➖ 𝗥𝗲𝗺𝗼𝘃𝗲 𝗔𝗱𝗺𝗶𝗻", callback_data="remove_admin", style="primary"),
    )
    markup.add(
        types.InlineKeyboardButton("📣 𝗕𝗿𝗼𝗮𝗱𝗰𝗮𝘀𝘁", callback_data="broadcast", style="primary"),
        types.InlineKeyboardButton(
            "📩 𝗠𝗲𝘀𝘀𝗮𝗴𝗲 𝗢𝗻𝗲 𝗨𝘀𝗲𝗿", callback_data="broadcast_one_init", style="primary"),
    )
    markup.add(
        types.InlineKeyboardButton(
            "🔐 𝗟𝗼𝗰𝗸/𝗨𝗻𝗹𝗼𝗰𝗸", callback_data="toggle_lock", style="primary"),
    )
    markup.add(
        types.InlineKeyboardButton(
            "⚙️ 𝗥𝘂𝗻 𝗔𝗹𝗹 𝗦𝗰𝗿𝗶𝗽𝘁𝘀", callback_data="run_all_scripts", style="primary"),
        types.InlineKeyboardButton("📊 𝗕𝗼𝘁 𝗦𝘁𝗮𝘁𝘀", callback_data="stats", style="primary"),
    )
    markup.add(
        types.InlineKeyboardButton(
            "➕ 𝗔𝗱𝗱 𝗙𝗼𝗿𝗰𝗲 𝗖𝗵𝗮𝗻𝗻𝗲𝗹", callback_data="add_force_channel", style="success"),
        types.InlineKeyboardButton(
            "🗑️ 𝗠𝗮𝗻𝗮𝗴𝗲 𝗙𝗼𝗿𝗰𝗲 𝗖𝗵𝗮𝗻𝗻𝗲𝗹𝘀", callback_data="manage_force_channels", style="danger"),
    )
    markup.add(
        types.InlineKeyboardButton(
            "✏️ 𝗖𝗵𝗮𝗻𝗴𝗲 𝗨𝗽𝗱𝗮𝘁𝗲 𝗖𝗵𝗮𝗻𝗻𝗲𝗹", callback_data="change_update_channel", style="primary"),
    )
    markup.add(
        types.InlineKeyboardButton(
            "✏️ 𝗖𝗵𝗮𝗻𝗴𝗲 𝗢𝘄𝗻𝗲𝗿 𝗨𝘀𝗲𝗿𝗻𝗮𝗺𝗲", callback_data="change_owner_username_init", style="primary"),
    )
    markup.add(
        types.InlineKeyboardButton("👥 𝗔𝗹𝗹 𝗨𝘀𝗲𝗿𝘀", callback_data="all_users", style="primary"),
        types.InlineKeyboardButton("🔍 𝗖𝗵𝗲𝗰𝗸 𝗨𝘀𝗲𝗿", callback_data="check_user_init", style="primary"),
    )
    markup.add(
        types.InlineKeyboardButton("🚫 𝗕𝗮𝗻 𝗨𝘀𝗲𝗿", callback_data="ban_user_init", style="danger"),
        types.InlineKeyboardButton("✅ 𝗨𝗻𝗯𝗮𝗻 𝗨𝘀𝗲𝗿", callback_data="unban_user_init", style="success"),
    )
    markup.add(
        types.InlineKeyboardButton("📝 𝗕𝗮𝗻 𝗟𝗼𝗴", callback_data="ban_log_init", style="primary"),
    )
    markup.add(
        types.InlineKeyboardButton(
            "🗑️ 𝗕𝘂𝗹𝗸 𝗗𝗲𝗹𝗲𝘁𝗲", callback_data="bulk_delete_init", style="danger"),
        types.InlineKeyboardButton(
            "✅ 𝗕𝘂𝗹𝗸 𝗔𝗽𝗽𝗿𝗼𝘃𝗲", callback_data="bulk_approve", style="success"),
    )
    markup.add(
        types.InlineKeyboardButton(
            f"📋 𝗣𝗲𝗻𝗱𝗶𝗻𝗴 𝗔𝗽𝗽𝗿𝗼𝘃𝗮𝗹𝘀 ({pending_count})", callback_data="pending_approvals", style="primary"),
    )
    markup.add(
        types.InlineKeyboardButton("📂 𝗔𝗹𝗹 𝗙𝗶𝗹𝗲𝘀", callback_data="all_files", style="primary"),
        types.InlineKeyboardButton(
            "🟢 𝗥𝘂𝗻𝗻𝗶𝗻𝗴 𝗕𝗼𝘁𝘀", callback_data="running_bots", style="primary"),
    )
    markup.add(
        types.InlineKeyboardButton(
            "🔴 𝗦𝘁𝗼𝗽 𝗔𝗹𝗹 𝗕𝗼𝘁𝘀", callback_data="stop_all_bots", style="primary"),
    )
    markup.add(
        types.InlineKeyboardButton("📈 𝗚𝗿𝗼𝘄𝘁𝗵 𝗦𝘁𝗮𝘁𝘀", callback_data="growth_stats", style="primary"),
        types.InlineKeyboardButton(
            "📉 𝗜𝗻𝗮𝗰𝘁𝗶𝘃𝗲 𝗨𝘀𝗲𝗿𝘀", callback_data="inactive_users", style="primary"),
    )
    markup.add(
        types.InlineKeyboardButton(
            "💰 𝗥𝗲𝘃𝗲𝗻𝘂𝗲 𝗥𝗲𝗽𝗼𝗿𝘁", callback_data="revenue_report", style="primary"),
    )
    markup.add(
        types.InlineKeyboardButton("✏️ 𝗘𝗱𝗶𝘁 𝗙𝗔𝗤", callback_data="edit_faq_init", style="primary"),
        types.InlineKeyboardButton(
            "✏️ 𝗘𝗱𝗶𝘁 𝗧𝗲𝗿𝗺𝘀", callback_data="edit_terms_init", style="primary"),
    )
    markup.add(
        types.InlineKeyboardButton(
            "✏️ 𝗘𝗱𝗶𝘁 𝗕𝗼𝘁 𝗢𝗳𝗳 𝗠𝗲𝘀𝘀𝗮𝗴𝗲", callback_data="edit_bot_off_msg_init", style="primary"),
    )
    markup.add(
        types.InlineKeyboardButton(
            f"⚙️ 𝗔𝘂𝘁𝗼-𝗔𝗽𝗽𝗿𝗼𝘃𝗲 𝗣𝗮𝗶𝗱: {'✅ ON' if is_auto_approve_paid_enabled() else '❌ OFF'}",
            callback_data="toggle_auto_approve_paid", style="success" if is_auto_approve_paid_enabled() else "danger",
        ),
    )
    markup.add(
        types.InlineKeyboardButton(
            "✏️ 𝗖𝗵𝗮𝗻𝗴𝗲 𝗙𝗿𝗲𝗲 𝗟𝗶𝗺𝗶𝘁", callback_data="change_free_limit_init", style="primary"),
    )
    markup.add(
        types.InlineKeyboardButton(
            "✏️ 𝗦𝗲𝘁 𝗨𝘀𝗲𝗿 𝗙𝗶𝗹𝗲 𝗟𝗶𝗺𝗶𝘁", callback_data="set_user_limit_init", style="primary"),
    )
    return markup


# --- Core User Logic ---
def _logic_send_welcome(message):
    user_id = message.from_user.id
    chat_id = message.chat.id
    user_name = message.from_user.first_name
    username = message.from_user.username

    if is_banned(user_id):
        bot.send_message(chat_id, "🚫 **You are banned from using this bot.**")
        return

    if bot_locked and user_id not in admin_ids:
        bot.send_message(chat_id, get_bot_off_message())
        return

    if not enforce_force_sub(user_id, chat_id):
        return

    _send_actual_welcome(user_id, chat_id, user_name, username)


def get_user_status_line(user_id):
    if user_id == OWNER_ID:
        return "👑 Owner"
    elif user_id in admin_ids:
        return "🛡️ Admin"
    elif (
        user_id in user_subscriptions
        and user_subscriptions[user_id]["expiry"] > datetime.now()
    ):
        sub = user_subscriptions[user_id]
        days_left = (sub["expiry"] - datetime.now()).days
        safe_plan_name = md_escape(sub.get("plan_name", "Premium"))
        return f"💎 {safe_plan_name} User ({days_left} Days left)"
    else:
        return "🆓 Free User"


def _send_actual_welcome(user_id, chat_id, user_name, username):
    is_new_user = user_id not in active_users
    save_user_profile(user_id, user_name, username)
    if is_new_user:
        add_active_user(user_id)
        now = datetime.now()
        safe_name = md_escape(user_name) or "Unknown"
        username_display = f"@{md_escape(username)}" if username else "N/A"
        notify_admin_log(
            f"🆕 **New User Started Bot!**\n\n"
            f"👤 **Name:** {safe_name}\n"
            f"🔗 **Username:** {username_display}\n"
            f"🆔 **User ID:** `{user_id}`\n"
            f"📅 **Date:** `{now.strftime('%Y-%m-%d')}`\n"
            f"🕒 **Time:** `{now.strftime('%H:%M:%S')}`"
        )

    status_line = get_user_status_line(user_id)

    welcome_msg = (
        f"🏔️ Welcome To our Hosting Bot!!\n\n"
        f"🆔 Your User ID: {user_id}\n"
        f"🔰 Your Status: {status_line}\n"
        f"📁 Files Uploaded: {get_user_file_count(user_id)} / {get_user_file_limit(user_id)}\n\n"
        f"🤖 Host & run Python (.py) or JS (.js) scripts.\n"
        f"   Upload single scripts or .zip archives.\n"
        f"📦 Manual module installation available\n\n"
        f"👇 Use buttons or type commands."
    )

    safe_send(
        chat_id,
        welcome_msg,
        reply_markup=create_reply_keyboard_main_menu(user_id),
    )


def _logic_view_plans(message_or_call):
    chat_id = (
        message_or_call.chat.id
        if isinstance(message_or_call, telebot.types.Message)
        else message_or_call.message.chat.id
    )
    plans = get_all_plans()

    if not plans:
        bot.send_message(
            chat_id,
            "ℹ️ **No plans are currently available.**",
            parse_mode="Markdown",
        )
        return

    bot.send_message(
        chat_id, "💳 **𝗔𝘃𝗮𝗶𝗹𝗮𝗯𝗹𝗲 𝗛𝗼𝘀𝘁𝗶𝗻𝗴 𝗣𝗹𝗮𝗻𝘀:**", parse_mode="Markdown"
    )

    # Each plan is shown as a separate message card
    for plan in plans:
        plan_id, name, limit, price, duration, buy_link = plan

        card_text = (
            f"📦 **𝗣𝗹𝗮𝗻:** `{name}`\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"📁 **File Limit:** `{limit} Files`\n"
            f"⏱️ **Duration:** `{duration} Days`\n"
            f"💰 **Price:** `{price}`\n"
            f"👉 **To purchase, please contact the owner.**\n"
            f"━━━━━━━━━━━━━━━━━━━"
        )

        markup = types.InlineKeyboardMarkup()
        markup.add(
            types.InlineKeyboardButton(
                "👑 Contact Owner to Buy",
                url=f"https://t.me/{get_contact_owner_username().lstrip('@')}",
            )
        )

        bot.send_message(chat_id, card_text, reply_markup=markup, parse_mode="Markdown")


def _logic_upload_file(message):
    user_id = message.from_user.id
    if bot_locked and user_id not in admin_ids:
        bot.reply_to(message, get_bot_off_message())
        return

    current_count = get_user_file_count(user_id)
    limit = get_user_file_limit(user_id)

    if current_count >= limit:
        markup = types.InlineKeyboardMarkup()
        markup.add(
            types.InlineKeyboardButton(
                "💳 View Plans & Buy", callback_data="view_plans_cb", style="primary")
        )
        bot.reply_to(
            message,
            f"❌ **File limit reached! (`{current_count}/{limit}`)**\n\n"
            "Upgrade your plan to upload more files.",
            reply_markup=markup,
            parse_mode="Markdown",
        )
        return

    bot.reply_to(
        message,
        "Send your Python (`.py`), JS (`.js`), or ZIP (`.zip`) file.\n\n"
        "⚠️ **Note:** All files require admin approval before running.",
        parse_mode="Markdown",
    )


def _build_global_file_chunks(filter_running_only=False, chunk_size=20):
    """Returns a list of chunks (lists of (owner_id, fname, ftype, status))
    for building paginated system-wide file browser messages."""
    items = []
    for owner_id, files in user_files.items():
        for fname, ftype, status in files:
            if filter_running_only and not (
                status == "approved" and is_bot_running(owner_id, fname)
            ):
                continue
            items.append((owner_id, fname, ftype, status))
    items.sort(key=lambda x: (x[0], x[1]))
    if not items:
        return []
    return [items[i : i + chunk_size] for i in range(0, len(items), chunk_size)]


def _build_check_files_chunks(user_id, chunk_size=25):
    """Splits a user's file list into chunks safe for Telegram's limits
    (message length + ~100 buttons per keyboard), so users with many
    files don't silently fail to get a response."""
    user_files_list = sorted(user_files.get(user_id, []))
    if not user_files_list:
        return []
    return [
        user_files_list[i : i + chunk_size]
        for i in range(0, len(user_files_list), chunk_size)
    ]


def _build_check_files_view(user_id, files_chunk=None, page=1, total_pages=1):
    if files_chunk is None:
        chunks = _build_check_files_chunks(user_id)
        if not chunks:
            return "📁 **Your Files:**\n\n*(No files uploaded yet)*", None
        files_chunk = chunks[0]
        total_pages = len(chunks)

    header = "📁 **Your Files:**"
    if total_pages > 1:
        header += f" (Page {page}/{total_pages})"
    lines = [header + "\n"]

    markup = types.InlineKeyboardMarkup(row_width=1)
    for file_name, file_type, status in files_chunk:
        if status == "pending":
            approval_icon = "⏳"
            lines.append(f"⏳ {file_name} - Pending")
        else:
            approval_icon = "✅"
            lines.append(f"✅ {file_name} - Approved")

        if status == "approved" and is_bot_running(user_id, file_name):
            run_icon = "🟢"
        else:
            run_icon = "⚪"

        btn_text = f"{approval_icon} {file_name} ({file_type}) - {run_icon}"
        markup.add(
            types.InlineKeyboardButton(
                btn_text, callback_data=f"file_{user_id}_{file_name}", style="primary"
            )
        )
    return "\n".join(lines), markup


def _logic_check_files(message):
    user_id = message.from_user.id
    chunks = _build_check_files_chunks(user_id)
    if not chunks:
        bot.reply_to(
            message,
            "📁 **Your Files:**\n\n*(No files uploaded yet)*",
            parse_mode="Markdown",
        )
        return
    for i, chunk in enumerate(chunks, 1):
        text, markup = _build_check_files_view(
            user_id, files_chunk=chunk, page=i, total_pages=len(chunks)
        )
        safe_send(message.chat.id, text, reply_markup=markup)


# --- Document Upload Processing ---
@bot.message_handler(content_types=["document"])
def handle_file_upload_doc(message):
    user_id = message.from_user.id
    chat_id = message.chat.id
    doc = message.document

    if is_banned(user_id):
        bot.reply_to(message, "🚫 **You are banned from using this bot.**")
        return

    if bot_locked and user_id not in admin_ids:
        bot.reply_to(message, get_bot_off_message())
        return

    if not enforce_force_sub(user_id, chat_id):
        return

    is_privileged = user_id == OWNER_ID or user_id in admin_ids
    is_paid_auto_approved = (
        not is_privileged
        and is_auto_approve_paid_enabled()
        and has_active_subscription(user_id)
    )
    if not is_privileged:
        current_count = get_user_file_count(user_id)
        limit = get_user_file_limit(user_id)
        if current_count >= limit:
            bot.reply_to(
                message,
                f"❌ **File limit reached! (`{current_count}/{limit}`)**\nPurchase a plan to upload more files.",
                parse_mode="Markdown",
            )
            return

    file_name = doc.file_name
    file_ext = os.path.splitext(file_name)[1].lower()
    if file_ext not in [".py", ".js", ".zip"]:
        bot.reply_to(
            message,
            "⚠️ **Only `.py`, `.js`, and `.zip` files are supported!**",
            parse_mode="Markdown",
        )
        return

    # Telegram's Bot API cannot download files larger than 20MB via getFile.
    # Catch this up front instead of letting a partial/corrupt download
    # through, which would crash the moment the file is run.
    TELEGRAM_DOWNLOAD_LIMIT = 20 * 1024 * 1024
    if doc.file_size and doc.file_size > TELEGRAM_DOWNLOAD_LIMIT:
        bot.reply_to(
            message,
            f"⚠️ **File too large!** (`{doc.file_size / 1024 / 1024:.1f} MB`)\n"
            f"Telegram bots can only download files up to **20 MB**. "
            f"Please split or compress your file and try again.",
            parse_mode="Markdown",
        )
        return

    try:
        download_wait_msg = bot.reply_to(
            message,
            f"📥 **Downloaded `{file_name}`.** Processing...",
            parse_mode="Markdown",
        )
        file_info_tg_doc = bot.get_file(doc.file_id)
        downloaded_file_content = bot.download_file(file_info_tg_doc.file_path)

        # Verify the download wasn't cut short (network hiccup, timeout,
        # etc.) — saving a truncated file would let it "upload successfully"
        # but crash the instant it's run, with no obvious cause.
        if doc.file_size and len(downloaded_file_content) != doc.file_size:
            bot.edit_message_text(
                f"❌ **Download incomplete!** Got `{len(downloaded_file_content)}` "
                f"bytes, expected `{doc.file_size}` bytes.\n"
                f"This is usually a temporary network issue — please try "
                f"uploading the file again.",
                chat_id,
                download_wait_msg.message_id,
                parse_mode="Markdown",
            )
            return

        if user_id != OWNER_ID:
            is_safe, reason = scan_file_for_malware(
                downloaded_file_content, file_name, user_id
            )
            if not is_safe:
                bot.edit_message_text(
                    f"🚨 **Security Alert:** {reason}",
                    chat_id,
                    download_wait_msg.message_id,
                    parse_mode="Markdown",
                )
                return

        user_folder = get_user_folder(user_id)
        file_path = os.path.join(user_folder, file_name)
        with open(file_path, "wb") as f:
            f.write(downloaded_file_content)

        file_type = "js" if file_ext == ".js" else "py"

        if is_privileged or is_paid_auto_approved:
            # Owner/Admin uploads, and paid-subscriber uploads (if the
            # Auto-Approve Paid Users setting is on), skip the approval
            # queue and run immediately.
            file_type_label = "JS" if file_ext == ".js" else "Python"
            bot.edit_message_text(
                f"✅ **{file_type_label} file `{file_name}` uploaded successfully!**\n"
                f"📋 **Status:** `APPROVED`",
                chat_id,
                download_wait_msg.message_id,
                parse_mode="Markdown",
            )
            if file_ext == ".js":
                save_user_file(user_id, file_name, "js", "approved")
                threading.Thread(
                    target=run_js_script,
                    args=(file_path, user_id, user_folder, file_name, message),
                ).start()
            elif file_ext == ".py":
                save_user_file(user_id, file_name, "py", "approved")
                threading.Thread(
                    target=run_script,
                    args=(file_path, user_id, user_folder, file_name, message),
                ).start()

            if is_paid_auto_approved:
                uploader_name = md_escape(message.from_user.first_name or "User")
                sub_plan = md_escape(
                    user_subscriptions[user_id].get("plan_name", "Paid")
                )
                notify_admin_log(
                    f"📥 **New File (Auto-Approved — Paid User)**\n\n"
                    f"👤 **User:** {uploader_name} (`{user_id}`)\n"
                    f"💎 **Plan:** {sub_plan}\n"
                    f"📄 **File:** `{file_name}` ({file_type})\n"
                    f"✅ No action needed — this ran automatically."
                )
        else:
            # Regular users: file waits for admin approval before it can run
            save_user_file(user_id, file_name, file_type, "pending")
            file_type_label = "JS" if file_ext == ".js" else "Python"
            bot.edit_message_text(
                f"✅ **{file_type_label} file `{file_name}` uploaded successfully!**\n"
                f"📋 **Status:** `PENDING APPROVAL`\n"
                f"👤 **Admins have been notified.** You'll receive a notification when approved.",
                chat_id,
                download_wait_msg.message_id,
                parse_mode="Markdown",
            )

            uploader_name = md_escape(message.from_user.first_name or "User")
            uploader_username = (
                f"@{md_escape(message.from_user.username)}"
                if message.from_user.username
                else "N/A"
            )
            review_markup = types.InlineKeyboardMarkup(row_width=2)
            review_markup.add(
                types.InlineKeyboardButton(
                    "✅ Approve", callback_data=f"approve_{user_id}_{file_name}", style="success"),
                types.InlineKeyboardButton(
                    "❌ Reject", callback_data=f"reject_{user_id}_{file_name}", style="danger"),
            )
            review_text = (
                f"🆕 **New File Pending Approval**\n\n"
                f"👤 **User:** {uploader_name} (`{user_id}`)\n"
                f"🔗 **Username:** {uploader_username}\n"
                f"📄 **File:** `{file_name}` ({file_type})"
            )
            notified = set()
            for aid in admin_ids | {OWNER_ID}:
                if aid in notified:
                    continue
                notified.add(aid)
                try:
                    with open(file_path, "rb") as f:
                        bot.send_document(
                            aid,
                            f,
                            caption=review_text,
                            reply_markup=review_markup,
                            parse_mode="Markdown",
                        )
                except Exception as e:
                    logger.warning(f"Could not notify admin {aid}: {e}")
                    # Fall back to a text-only notice if the file itself can't be sent
                    try:
                        safe_send(aid, review_text, reply_markup=review_markup)
                    except Exception as e2:
                        logger.warning(f"Fallback notify also failed for {aid}: {e2}")

    except Exception as e:
        bot.reply_to(message, f"❌ **Error:** {str(e)}")


# --- Callback Routing ---
@bot.callback_query_handler(func=lambda call: True)
def handle_callbacks(call):
    global bot_locked
    user_id = call.from_user.id
    data = call.data
    chat_id = call.message.chat.id

    if is_banned(user_id):
        bot.answer_callback_query(
            call.id, "🚫 You are banned from using this bot.", show_alert=True
        )
        return

    if bot_locked and user_id not in admin_ids:
        bot.answer_callback_query(
            call.id, get_bot_off_message().replace("**", ""), show_alert=True
        )
        return

    if data == "verify_fsub":
        unjoined = (
            []
            if (user_id == OWNER_ID or user_id in admin_ids)
            else get_unjoined_channels(user_id)
        )
        if unjoined:
            bot.answer_callback_query(
                call.id,
                "❌ You haven't joined the channel yet! Join then tap Verify.",
                show_alert=True,
            )
            return
        bot.answer_callback_query(call.id, "✅ Verified!")
        try:
            bot.delete_message(chat_id, call.message.message_id)
        except Exception:
            pass
        _send_actual_welcome(
            user_id, chat_id, call.from_user.first_name, call.from_user.username
        )
        return

    if not enforce_force_sub(user_id, chat_id):
        bot.answer_callback_query(
            call.id, "❌ Please join the channel first!", show_alert=True
        )
        return

    if data == "view_plans_cb":
        bot.answer_callback_query(call.id)
        _logic_view_plans(call)

    elif data == "help_faq":
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, get_faq_text(), parse_mode="Markdown")

    elif data == "help_terms":
        bot.answer_callback_query(call.id)
        bot.send_message(chat_id, get_terms_text(), parse_mode="Markdown")

    elif data == "write_message_init":
        bot.answer_callback_query(call.id)
        msg = bot.send_message(
            chat_id,
            "📝 **Please type your message:**\n\n"
            "You can send text, a photo, or a video.",
            parse_mode="Markdown",
        )
        safe_next_step(msg, process_write_message)

    # --- Interactive Module Installer Handler ---
    elif data.startswith("instmod_"):
        _, owner_id, mod_name, fname = data.split("_", 3)
        if user_id != int(owner_id) and user_id not in admin_ids:
            bot.answer_callback_query(
                call.id,
                "❌ You cannot customize another user's file!",
                show_alert=True,
            )
            return

        bot.answer_callback_query(call.id)
        pkg_name = TELEGRAM_MODULES.get(mod_name.lower(), mod_name)
        ext = os.path.splitext(fname)[1].lower()

        status_msg = bot.send_message(
            call.message.chat.id,
            f"⏳ **Installing the `{pkg_name}` module...**",
            parse_mode="Markdown",
        )

        def do_pip_install():
            if ext == ".js":
                cmd = ["npm", "install", pkg_name]
            else:
                cmd = [
                    sys.executable,
                    "-m",
                    "pip",
                    "install",
                    "--break-system-packages",
                    pkg_name,
                ]

            res = subprocess.run(cmd, capture_output=True, text=True)
            if res.returncode == 0:
                bot.edit_message_text(
                    f"✅ **`{pkg_name}` module was installed successfully!**\n🚀 Restarting the file...",
                    call.message.chat.id,
                    status_msg.message_id,
                    parse_mode="Markdown",
                )
                time.sleep(1)
                ufolder = get_user_folder(int(owner_id))
                fpath = os.path.join(ufolder, fname)
                if ext == ".js":
                    run_js_script(
                        fpath, int(owner_id), ufolder, fname, call.message
                    )
                else:
                    run_script(
                        fpath, int(owner_id), ufolder, fname, call.message
                    )
            else:
                bot.edit_message_text(
                    f"❌ **Installation failed!**\n\n```\n{res.stderr[:300]}\n```",
                    call.message.chat.id,
                    status_msg.message_id,
                    parse_mode="Markdown",
                )

        threading.Thread(target=do_pip_install).start()

    # --- Error Log Viewer Handler ---
    elif data.startswith("viewlog_"):
        _, owner_id, fname = data.split("_", 2)
        ufolder = get_user_folder(int(owner_id))
        log_fpath = os.path.join(
            ufolder, f"{os.path.splitext(fname)[0]}.log"
        )
        if os.path.exists(log_fpath):
            with open(log_fpath, "r", encoding="utf-8", errors="ignore") as f:
                logs = f.read()[-2000:]
            bot.send_message(
                call.message.chat.id,
                f"📜 **Error Log for `{fname}`:**\n\n```\n{logs if logs else 'No logs recorded.'}\n```",
                parse_mode="Markdown",
            )
        else:
            bot.answer_callback_query(
                call.id, "No log file found!", show_alert=True
            )

    # --- Admin Callbacks ---
    elif data == "add_plan_init" and user_id in admin_ids:
        bot.answer_callback_query(call.id)
        msg = bot.send_message(
            call.message.chat.id,
            "📝 **Enter Plan Details in format:**\n`Name | FileLimit | Price | DurationInDays | BuyLink`\n\n*Example (in Rupees):* `Basic | 5 | ₹150 INR | 30 | https://t.me/shiyam744`\n*Example (in Rupees):* `VIP | 10 | ₹300 INR | 30 | https://t.me/shiyam744`",
            parse_mode="Markdown",
        )
        safe_next_step(msg, process_add_plan)

    elif data == "manage_plans" and user_id in admin_ids:
        bot.answer_callback_query(call.id)
        plans = get_all_plans()
        if not plans:
            bot.send_message(call.message.chat.id, "No plans found.")
            return
        markup = types.InlineKeyboardMarkup()
        for p in plans:
            markup.add(
                types.InlineKeyboardButton(
                    f"🗑️ Delete {p[1]}", callback_data=f"del_plan_{p[0]}", style="danger")
            )
        bot.send_message(
            call.message.chat.id,
            "🗑️ **Select a Plan to Delete:**",
            reply_markup=markup,
        )

    elif data.startswith("del_plan_") and user_id in admin_ids:
        pid = int(data.split("_")[2])
        delete_plan_db(pid)
        bot.answer_callback_query(call.id, "Plan Deleted!")
        bot.send_message(call.message.chat.id, "✅ Plan successfully deleted.")

    elif data == "add_subscription" and user_id in admin_ids:
        bot.answer_callback_query(call.id)
        msg = bot.send_message(
            call.message.chat.id,
            "💎 **Add Subscription**\n\nSend the Username (e.g. `@example`) or User ID to grant a plan to:",
            parse_mode="Markdown",
        )
        safe_next_step(msg, process_add_subscription_target)

    elif data.startswith("grantsub_") and user_id in admin_ids:
        _, target_uid, plan_id = data.split("_", 2)
        target_uid, plan_id = int(target_uid), int(plan_id)
        plan = get_plan_by_id(plan_id)
        if not plan:
            bot.answer_callback_query(call.id, "❌ Plan not found.")
            return
        _, pname, limit, price, duration, _ = plan
        exp = datetime.now() + timedelta(days=duration)
        save_subscription(target_uid, pname, exp)
        set_user_limit_override(target_uid, limit)
        log_sale(target_uid, pname, price, user_id)
        bot.answer_callback_query(call.id, "Granted!")
        bot.send_message(
            call.message.chat.id,
            f"✅ **Subscription active for User `{target_uid}` under Plan `{md_escape(pname)}`!**\n"
            f"📁 File Limit: `{limit}`\n📅 Validity: `{duration}` days",
            parse_mode="Markdown",
        )
        try:
            bot.send_message(
                target_uid,
                f"🎉 **Your plan is now active!**\n\n"
                f"💎 **Active Plan:** `{pname}`\n"
                f"📁 **File Limit:** `{limit}`\n"
                f"📅 **Validity:** `{duration}` days\n"
                f"⏰ **Expires on:** `{exp.strftime('%Y-%m-%d %H:%M')}`",
                parse_mode="Markdown",
            )
        except Exception:
            pass

    elif data.startswith("customsub_") and user_id in admin_ids:
        target_uid = int(data.split("_", 1)[1])
        bot.answer_callback_query(call.id)
        msg = bot.send_message(
            call.message.chat.id,
            f"✏️ **Custom Subscription for User `{target_uid}`**\n\n"
            f"Send in format: `FileLimit Days`\n*Example:* `20 30`",
            parse_mode="Markdown",
        )
        safe_next_step(msg, lambda m: process_custom_subscription(m, target_uid))

    elif data == "toggle_lock" and user_id in admin_ids:
        bot_locked = not bot_locked
        bot.answer_callback_query(call.id, f"Bot Locked: {bot_locked}")
        bot.send_message(
            call.message.chat.id,
            f"🔐 **Bot status changed to:** `{'Locked' if bot_locked else 'Unlocked'}`",
            parse_mode="Markdown",
        )

        def notify_all_users():
            notice = (
                get_bot_off_message()
                if bot_locked
                else "🟢 **Bot is back online!** You can use it again."
            )
            for uid in list(active_users):
                if uid in admin_ids:
                    continue
                safe_send(uid, notice)

        threading.Thread(target=notify_all_users).start()

    elif data == "remove_subscription" and user_id in admin_ids:
        bot.answer_callback_query(call.id)
        active_subs = {
            uid: sub
            for uid, sub in user_subscriptions.items()
            if sub["expiry"] > datetime.now()
        }
        if not active_subs:
            bot.send_message(
                call.message.chat.id,
                "📋 **No active subscriptions to remove.**",
                parse_mode="Markdown",
            )
        else:
            markup = types.InlineKeyboardMarkup(row_width=1)
            for uid, sub in active_subs.items():
                profile = user_profiles.get(uid, {})
                name = profile.get("name") or str(uid)
                markup.add(
                    types.InlineKeyboardButton(
                        f"❌ {name} — {sub.get('plan_name', 'Plan')} (`{uid}`)",
                        callback_data=f"rmsub_{uid}", style="danger",
                    )
                )
            bot.send_message(
                call.message.chat.id,
                "❌ **Select a subscription to remove:**",
                reply_markup=markup,
                parse_mode="Markdown",
            )

    elif data.startswith("rmsub_") and user_id in admin_ids:
        target_uid = int(data.split("_", 1)[1])
        remove_subscription_db(target_uid)
        bot.answer_callback_query(call.id, "Removed!")
        bot.send_message(
            call.message.chat.id,
            f"✅ **Subscription removed for User `{target_uid}`.**",
            parse_mode="Markdown",
        )
        try:
            bot.send_message(
                target_uid,
                "⚠️ **Your subscription has been removed by an admin.**",
                parse_mode="Markdown",
            )
        except Exception:
            pass

    elif data == "add_admin" and user_id in admin_ids:
        bot.answer_callback_query(call.id)
        msg = bot.send_message(
            call.message.chat.id,
            "👑 **Enter the User ID to make Admin:**",
            parse_mode="Markdown",
        )
        safe_next_step(msg, process_add_admin)

    elif data == "remove_admin" and user_id in admin_ids:
        bot.answer_callback_query(call.id)
        removable = [aid for aid in admin_ids if aid != OWNER_ID]
        if not removable:
            bot.send_message(
                call.message.chat.id,
                "📋 **No removable admins (Owner is protected).**",
                parse_mode="Markdown",
            )
        else:
            markup = types.InlineKeyboardMarkup(row_width=1)
            for aid in removable:
                profile = user_profiles.get(aid, {})
                name = profile.get("name") or str(aid)
                markup.add(
                    types.InlineKeyboardButton(
                        f"➖ {name} (`{aid}`)", callback_data=f"rmadmin_{aid}", style="primary")
                )
            bot.send_message(
                call.message.chat.id,
                "➖ **Select an Admin to remove:**",
                reply_markup=markup,
                parse_mode="Markdown",
            )

    elif data.startswith("rmadmin_") and user_id in admin_ids:
        target_uid = int(data.split("_", 1)[1])
        if target_uid == OWNER_ID:
            bot.answer_callback_query(call.id, "❌ Cannot remove the Owner!")
            return
        remove_admin_db(target_uid)
        bot.answer_callback_query(call.id, "Removed!")
        bot.send_message(
            call.message.chat.id,
            f"✅ **User `{target_uid}` has been removed from Admins.**",
            parse_mode="Markdown",
        )
        try:
            bot.send_message(
                target_uid,
                "⚠️ **Your Admin access has been removed.**",
                parse_mode="Markdown",
            )
        except Exception:
            pass

    elif data == "broadcast" and user_id in admin_ids:
        bot.answer_callback_query(call.id)
        msg = bot.send_message(
            call.message.chat.id,
            "📣 **Send the message you want to broadcast to all users:**",
            parse_mode="Markdown",
        )
        safe_next_step(msg, process_broadcast)

    elif data == "broadcast_one_init" and user_id in admin_ids:
        bot.answer_callback_query(call.id)
        msg = bot.send_message(
            call.message.chat.id,
            "📩 **Message One User**\n\nSend the Username (e.g. `@example`) or User ID:",
            parse_mode="Markdown",
        )
        safe_next_step(msg, process_broadcast_one_target)

    elif data == "run_all_scripts" and user_id in admin_ids:
        bot.answer_callback_query(call.id, "Starting all approved scripts...")
        started = 0
        for owner_id, files in user_files.items():
            for fname, ftype, status in files:
                if status != "approved":
                    continue
                if is_bot_running(owner_id, fname):
                    continue
                ufolder = get_user_folder(owner_id)
                fpath = os.path.join(ufolder, fname)
                if not os.path.exists(fpath):
                    continue
                started += 1
                if ftype == "js":
                    threading.Thread(
                        target=run_js_script,
                        args=(fpath, owner_id, ufolder, fname, call.message),
                    ).start()
                else:
                    threading.Thread(
                        target=run_script,
                        args=(fpath, owner_id, ufolder, fname, call.message),
                    ).start()
        bot.send_message(
            call.message.chat.id,
            f"⚙️ **Run All Scripts:** Started `{started}` stopped/approved script(s).",
            parse_mode="Markdown",
        )

    elif data == "all_files" and user_id in admin_ids:
        bot.answer_callback_query(call.id)
        chunks = _build_global_file_chunks(filter_running_only=False)
        total = sum(len(c) for c in chunks)
        if total == 0:
            safe_send(call.message.chat.id, "📂 **No files uploaded by anyone yet.**")
        else:
            for i, chunk in enumerate(chunks, 1):
                markup = types.InlineKeyboardMarkup(row_width=1)
                for owner_id, fname, ftype, status in chunk:
                    profile = user_profiles.get(owner_id, {})
                    name = md_escape(profile.get("name") or str(owner_id))
                    approval_icon = "✅" if status == "approved" else "⏳"
                    run_icon = (
                        "🟢"
                        if (status == "approved" and is_bot_running(owner_id, fname))
                        else "⚪"
                    )
                    btn_text = f"{approval_icon}{run_icon} {name} — {fname}"
                    markup.add(
                        types.InlineKeyboardButton(
                            btn_text, callback_data=f"file_{owner_id}_{fname}", style="primary"
                        )
                    )
                header = f"📂 **All Files ({total} total) — Page {i}/{len(chunks)}:**"
                safe_send(call.message.chat.id, header, reply_markup=markup)

    elif data == "running_bots" and user_id in admin_ids:
        bot.answer_callback_query(call.id)
        chunks = _build_global_file_chunks(filter_running_only=True)
        total = sum(len(c) for c in chunks)
        if total == 0:
            safe_send(call.message.chat.id, "🟢 **No bots are currently running.**")
        else:
            for i, chunk in enumerate(chunks, 1):
                markup = types.InlineKeyboardMarkup(row_width=1)
                for owner_id, fname, ftype, status in chunk:
                    profile = user_profiles.get(owner_id, {})
                    name = md_escape(profile.get("name") or str(owner_id))
                    markup.add(
                        types.InlineKeyboardButton(
                            f"🟢 {name} — {fname}",
                            callback_data=f"file_{owner_id}_{fname}", style="primary")
                    )
                header = f"🟢 **Running Bots ({total} total) — Page {i}/{len(chunks)}:**"
                safe_send(call.message.chat.id, header, reply_markup=markup)

    elif data == "stop_all_bots" and user_id in admin_ids:
        bot.answer_callback_query(call.id, "Stopping all bots...")
        stopped = 0
        for skey in list(bot_scripts.keys()):
            owner_id_str, fname = skey.split("_", 1)
            kill_process_tree(bot_scripts[skey])
            del bot_scripts[skey]
            stopped += 1
            try:
                bot.send_message(
                    int(owner_id_str),
                    f"🛑 **Your bot `{fname}` was stopped by an admin.**",
                    parse_mode="Markdown",
                )
            except Exception:
                pass
        safe_send(
            call.message.chat.id,
            f"🔴 **Stop All Bots:** `{stopped}` bot(s) stopped.",
        )

    elif data == "bulk_delete_init" and user_id in admin_ids:
        bot.answer_callback_query(call.id)
        msg = bot.send_message(
            call.message.chat.id,
            "🗑️ **Bulk Delete Files**\n\n"
            "Send the Username (e.g. `@example`) or User ID whose files you want to delete **all** of:",
            parse_mode="Markdown",
        )
        safe_next_step(msg, process_bulk_delete)

    elif data == "bulk_approve" and user_id in admin_ids:
        bot.answer_callback_query(call.id, "Approving all pending files...")
        approved = 0
        for owner_id, files in list(user_files.items()):
            for fname, ftype, status in list(files):
                if status != "pending":
                    continue
                update_file_status_db(owner_id, fname, "approved")
                approved += 1
                ufolder = get_user_folder(owner_id)
                fpath = os.path.join(ufolder, fname)
                if os.path.exists(fpath):
                    if ftype == "js":
                        threading.Thread(
                            target=run_js_script,
                            args=(fpath, owner_id, ufolder, fname, call.message),
                        ).start()
                    else:
                        threading.Thread(
                            target=run_script,
                            args=(fpath, owner_id, ufolder, fname, call.message),
                        ).start()
                try:
                    bot.send_message(
                        owner_id,
                        f"✅ **Your file `{fname}` was approved and has started running!**",
                        parse_mode="Markdown",
                    )
                except Exception:
                    pass
        bot.send_message(
            call.message.chat.id,
            f"✅ **Bulk Approve complete:** `{approved}` file(s) approved & started.",
            parse_mode="Markdown",
        )

    elif data == "pending_approvals" and user_id in admin_ids:
        bot.answer_callback_query(call.id)
        pending_items = [
            (owner_id, fname, ftype)
            for owner_id, files in user_files.items()
            for fname, ftype, status in files
            if status == "pending"
        ]
        if not pending_items:
            safe_send(call.message.chat.id, "📋 **No pending approvals.**")
        else:
            safe_send(
                call.message.chat.id,
                f"📋 **Pending Approvals ({len(pending_items)}):**",
            )
            for owner_id, fname, ftype in pending_items:
                profile = user_profiles.get(owner_id, {})
                name = md_escape(profile.get("name") or str(owner_id))
                markup = types.InlineKeyboardMarkup(row_width=2)
                markup.add(
                    types.InlineKeyboardButton(
                        "✅ Approve", callback_data=f"approve_{owner_id}_{fname}", style="success"),
                    types.InlineKeyboardButton(
                        "❌ Reject", callback_data=f"reject_{owner_id}_{fname}", style="danger"),
                )
                safe_send(
                    call.message.chat.id,
                    f"📄 **File:** `{fname}` ({ftype})\n👤 **User:** {name} (`{owner_id}`)",
                    reply_markup=markup,
                )

    elif data == "growth_stats" and user_id in admin_ids:
        bot.answer_callback_query(call.id)
        now = datetime.now()
        last_7, last_30 = 0, 0
        for profile in user_profiles.values():
            ja = profile.get("joined_at")
            if not ja:
                continue
            try:
                jdt = datetime.fromisoformat(ja)
            except Exception:
                continue
            delta_days = (now - jdt).days
            if delta_days <= 7:
                last_7 += 1
            if delta_days <= 30:
                last_30 += 1
        safe_send(
            call.message.chat.id,
            f"📈 **Growth Stats**\n\n"
            f"🆕 **New users (last 7 days):** `{last_7}`\n"
            f"🆕 **New users (last 30 days):** `{last_30}`\n"
            f"👥 **Total users:** `{len(active_users)}`",
        )

    elif data == "inactive_users" and user_id in admin_ids:
        bot.answer_callback_query(call.id)
        now = datetime.now()
        inactive = []
        for uid in active_users:
            profile = user_profiles.get(uid, {})
            ls = profile.get("last_seen")
            if not ls:
                continue
            try:
                ldt = datetime.fromisoformat(ls)
            except Exception:
                continue
            days_inactive = (now - ldt).days
            if days_inactive >= 7:
                inactive.append((uid, days_inactive))

        if not inactive:
            safe_send(call.message.chat.id, "📉 **No inactive users (7+ days).**")
        else:
            inactive.sort(key=lambda x: -x[1])
            lines = [f"📉 **Inactive Users (7+ days): {len(inactive)}**\n"]
            for uid, days in inactive[:50]:
                profile = user_profiles.get(uid, {})
                name = md_escape(profile.get("name") or str(uid))
                lines.append(f"• {name} (`{uid}`) — {days}d inactive")
            chunk = ""
            for line in lines:
                if len(chunk) + len(line) + 1 > 3500:
                    safe_send(call.message.chat.id, chunk)
                    chunk = ""
                chunk += line + "\n"
            if chunk:
                safe_send(call.message.chat.id, chunk)

    elif data == "revenue_report" and user_id in admin_ids:
        bot.answer_callback_query(call.id)
        sales = get_sales_log(limit=200)
        if not sales:
            safe_send(call.message.chat.id, "💰 **No sales recorded yet.**")
        else:
            plan_counts = {}
            for _, pname, _, _, _ in sales:
                plan_counts[pname] = plan_counts.get(pname, 0) + 1

            lines = [f"💰 **Revenue Report (last {len(sales)} sales):**\n"]
            lines.append("**By Plan:**")
            for pname, count in sorted(plan_counts.items(), key=lambda x: -x[1]):
                lines.append(f"• {md_escape(pname)}: sold `{count}` time(s)")

            lines.append("\n**Recent Sales:**")
            for uid, pname, price, admin_id_, ts in sales[:20]:
                date_str = ts.split("T")[0] if ts else "?"
                lines.append(
                    f"• `{uid}` — {md_escape(pname)} — {md_escape(str(price))} — {date_str}"
                )

            chunk = ""
            for line in lines:
                if len(chunk) + len(line) + 1 > 3500:
                    safe_send(call.message.chat.id, chunk)
                    chunk = ""
                chunk += line + "\n"
            if chunk:
                safe_send(call.message.chat.id, chunk)

    elif data == "ban_log_init" and user_id in admin_ids:
        bot.answer_callback_query(call.id)
        msg = bot.send_message(
            call.message.chat.id,
            "📝 **Ban Log**\n\n"
            "Send a Username/User ID to see their ban history, or send `all` for the most recent bans/unbans:",
            parse_mode="Markdown",
        )
        safe_next_step(msg, process_ban_log_query)

    elif data == "edit_faq_init" and user_id in admin_ids:
        bot.answer_callback_query(call.id)
        msg = bot.send_message(
            call.message.chat.id,
            f"✏️ **Edit FAQ**\n\n"
            f"Current:\n{get_setting('faq_text', 'No FAQ available yet.')}\n\n"
            f"Send the new FAQ text:",
            parse_mode="Markdown",
        )
        safe_next_step(msg, process_edit_faq)

    elif data == "edit_terms_init" and user_id in admin_ids:
        bot.answer_callback_query(call.id)
        msg = bot.send_message(
            call.message.chat.id,
            f"✏️ **Edit Terms & Conditions**\n\n"
            f"Current:\n{get_setting('terms_text', 'No Terms & Conditions set yet.')}\n\n"
            f"Send the new Terms & Conditions text:",
            parse_mode="Markdown",
        )
        safe_next_step(msg, process_edit_terms)

    elif data == "edit_bot_off_msg_init" and user_id in admin_ids:
        bot.answer_callback_query(call.id)
        msg = bot.send_message(
            call.message.chat.id,
            f"✏️ **Edit Bot Off Message**\n\n"
            f"This is shown to all users when the bot is Locked (Off).\n\n"
            f"Current:\n{get_bot_off_message()}\n\n"
            f"Send the new message:",
            parse_mode="Markdown",
        )
        safe_next_step(msg, process_edit_bot_off_msg)

    elif data == "toggle_auto_approve_paid" and user_id in admin_ids:
        new_val = "false" if is_auto_approve_paid_enabled() else "true"
        set_setting("auto_approve_paid", new_val)
        bot.answer_callback_query(
            call.id, f"Auto-Approve Paid Users: {'ON' if new_val == 'true' else 'OFF'}"
        )
        bot.send_message(
            call.message.chat.id,
            f"⚙️ **Auto-Approve Paid Users is now:** `{'✅ ON' if new_val == 'true' else '❌ OFF'}`\n\n"
            + (
                "Users with an active paid subscription will now have their uploads "
                "run automatically — no manual approval needed. Free users still "
                "require approval as usual."
                if new_val == "true"
                else "All non-admin uploads (including paid users) will now require "
                "manual approval again."
            ),
            parse_mode="Markdown",
        )

    elif data == "change_free_limit_init" and user_id in admin_ids:
        bot.answer_callback_query(call.id)
        markup = types.InlineKeyboardMarkup(row_width=3)
        presets = [0, 3, 5, 10, 15, 20, 30, 50]
        markup.add(
            *[
                types.InlineKeyboardButton(
                    str(p), callback_data=f"setfreelimit_{p}", style="primary"
                )
                for p in presets
            ]
        )
        markup.add(
            types.InlineKeyboardButton(
                "✏️ Custom", callback_data="setfreelimit_custom", style="primary")
        )
        bot.send_message(
            call.message.chat.id,
            f"✏️ **Change Free User File Limit**\n\n"
            f"Current: `{get_free_user_limit()}`\n\n"
            f"Select a new limit:",
            reply_markup=markup,
            parse_mode="Markdown",
        )

    elif data.startswith("setfreelimit_") and user_id in admin_ids:
        val = data.split("_", 1)[1]
        if val == "custom":
            bot.answer_callback_query(call.id)
            msg = bot.send_message(
                call.message.chat.id,
                "✏️ **Send the new free limit (a number):**",
                parse_mode="Markdown",
            )
            safe_next_step(msg, process_change_free_limit)
            return
        new_limit = int(val)
        set_setting("free_user_limit", str(new_limit))
        bot.answer_callback_query(call.id, "Updated!")
        bot.send_message(
            call.message.chat.id,
            f"✅ **Free user file limit changed to `{new_limit}`.**",
            parse_mode="Markdown",
        )

    elif data == "set_user_limit_init" and user_id in admin_ids:
        bot.answer_callback_query(call.id)
        msg = bot.send_message(
            call.message.chat.id,
            "✏️ **Set User File Limit**\n\nSend the Username (e.g. `@example`) or User ID:",
            parse_mode="Markdown",
        )
        safe_next_step(msg, process_set_user_limit_target)

    elif data.startswith("setulimit_") and user_id in admin_ids:
        _, target_uid, val = data.split("_", 2)
        target_uid = int(target_uid)

        if val == "custom":
            bot.answer_callback_query(call.id)
            msg = bot.send_message(
                call.message.chat.id,
                f"✏️ **Type the custom file limit for `{target_uid}`:**",
                parse_mode="Markdown",
            )
            safe_next_step(msg, lambda m: process_set_user_limit_apply(m, target_uid))
            return

        if val == "reset":
            remove_user_limit_override(target_uid)
            bot.answer_callback_query(call.id, "Reset!")
            bot.send_message(
                call.message.chat.id,
                f"✅ **Custom limit removed for User `{target_uid}`.** Back to default tier limit.",
                parse_mode="Markdown",
            )
            return

        new_limit = int(val)
        set_user_limit_override(target_uid, new_limit)
        bot.answer_callback_query(call.id, "Set!")
        bot.send_message(
            call.message.chat.id,
            f"✅ **User `{target_uid}`'s file limit set to `{new_limit}`.**",
            parse_mode="Markdown",
        )
        try:
            bot.send_message(
                target_uid,
                f"ℹ️ **Your file upload limit has been changed to `{new_limit}` by an admin.**",
                parse_mode="Markdown",
            )
        except Exception:
            pass

    elif data == "stats" and user_id in admin_ids:
        bot.answer_callback_query(call.id)
        total_file_records = sum(len(files) for files in user_files.values())
        pending_files = sum(
            1
            for files in user_files.values()
            for _, _, st in files
            if st == "pending"
        )
        total_active_bots = len(bot_scripts)
        total_subs = sum(
            1
            for sub in user_subscriptions.values()
            if sub["expiry"] > datetime.now()
        )
        bot.send_message(
            call.message.chat.id,
            f"📊 **𝗔𝗱𝗺𝗶𝗻 𝗕𝗼𝘁 𝗦𝘁𝗮𝘁𝘀:**\n\n"
            f"👥 **Total Users:** `{len(active_users)}`\n"
            f"🛡️ **Total Admins:** `{len(admin_ids)}`\n"
            f"💎 **Active Subscriptions:** `{total_subs}`\n"
            f"📁 **Total File Records:** `{total_file_records}`\n"
            f"⏳ **Pending Approvals:** `{pending_files}`\n"
            f"🟢 **Total Active Bots:** `{total_active_bots}`\n"
            f"🚫 **Banned Users:** `{len(banned_users)}`",
            parse_mode="Markdown",
        )

    elif data == "add_force_channel" and user_id in admin_ids:
        bot.answer_callback_query(call.id)
        msg = bot.send_message(
            call.message.chat.id,
            "➕ **Add Force-Subscribe Channel**\n\n"
            "Send in format:\n`DisplayName | https://t.me/ChannelUsername`\n\n"
            "*Example:* `Main Updates | https://t.me/Digital_Income_Chat`\n\n"
            "⚠️ Make sure the bot is an **admin** in that channel, or the join check won't work.",
            parse_mode="Markdown",
        )
        safe_next_step(msg, process_add_force_channel)

    elif data == "manage_force_channels" and user_id in admin_ids:
        bot.answer_callback_query(call.id)
        if not FORCE_SUB_CHANNELS:
            bot.send_message(
                call.message.chat.id,
                "📋 **No force-subscribe channels configured.**",
                parse_mode="Markdown",
            )
        else:
            markup = types.InlineKeyboardMarkup(row_width=1)
            for ch in FORCE_SUB_CHANNELS:
                markup.add(
                    types.InlineKeyboardButton(
                        f"🗑️ {ch['name']} ({ch['chat_id']})",
                        callback_data=f"delforcech_{ch['db_id']}", style="danger",
                    )
                )
            bot.send_message(
                call.message.chat.id,
                "📋 **Force-Subscribe Channels:**\nTap to remove:",
                reply_markup=markup,
                parse_mode="Markdown",
            )

    elif data.startswith("delforcech_") and user_id in admin_ids:
        db_id = int(data.split("_", 1)[1])
        removed = next(
            (ch for ch in FORCE_SUB_CHANNELS if ch.get("db_id") == db_id), None
        )
        remove_force_sub_channel_db(db_id)
        bot.answer_callback_query(call.id, "Removed!")
        name = removed["name"] if removed else str(db_id)
        bot.send_message(
            call.message.chat.id,
            f"🗑️ **Force-subscribe channel `{name}` removed.**",
            parse_mode="Markdown",
        )

    elif data == "change_update_channel" and user_id in admin_ids:
        bot.answer_callback_query(call.id)
        msg = bot.send_message(
            call.message.chat.id,
            f"✏️ **Change Update Channel**\n\n"
            f"Current: {UPDATE_CHANNEL}\n\n"
            f"Send the new Updates Channel link:",
            parse_mode="Markdown",
        )
        safe_next_step(msg, process_change_update_channel)

    elif data == "change_owner_username_init" and user_id in admin_ids:
        bot.answer_callback_query(call.id)
        msg = bot.send_message(
            call.message.chat.id,
            f"✏️ **Change Owner Username**\n\n"
            f"Used for the 📞 Contact Owner button and expiry notices.\n\n"
            f"Current: {get_contact_owner_username()}\n\n"
            f"Send the new username (e.g. `@example`):",
            parse_mode="Markdown",
        )
        safe_next_step(msg, process_change_owner_username)

    elif data == "all_users" and user_id in admin_ids:
        bot.answer_callback_query(call.id)
        if not active_users:
            safe_send(call.message.chat.id, "👥 **No users yet.**")
        else:
            lines = [f"👥 **All Users ({len(active_users)}):**\n"]
            for uid in sorted(active_users):
                profile = user_profiles.get(uid, {})
                name = md_escape(profile.get("name") or "Unknown")
                uname = (
                    f"@{md_escape(profile['username'])}"
                    if profile.get("username")
                    else "N/A"
                )
                file_count = len(user_files.get(uid, []))
                running_count = sum(
                    1
                    for skey in bot_scripts
                    if skey.startswith(f"{uid}_")
                )
                lines.append(
                    f"• {name} ({uname}) | ID: `{uid}` | Files: {file_count} | Running: {running_count}"
                )

            chunk = ""
            for line in lines:
                if len(chunk) + len(line) + 1 > 3500:
                    safe_send(call.message.chat.id, chunk)
                    chunk = ""
                chunk += line + "\n"
            if chunk:
                safe_send(call.message.chat.id, chunk)

    elif data == "check_user_init" and user_id in admin_ids:
        bot.answer_callback_query(call.id)
        msg = bot.send_message(
            call.message.chat.id,
            "🔍 **Check User**\n\nSend the Username (e.g. `@example`) or User ID:",
            parse_mode="Markdown",
        )
        safe_next_step(msg, process_check_user)

    elif data == "ban_user_init" and user_id in admin_ids:
        bot.answer_callback_query(call.id)
        msg = bot.send_message(
            call.message.chat.id,
            "🚫 **Ban User**\n\nSend the Username (e.g. `@example`) or User ID to ban:",
            parse_mode="Markdown",
        )
        safe_next_step(msg, process_ban_user)

    elif data == "unban_user_init" and user_id in admin_ids:
        bot.answer_callback_query(call.id)
        if not banned_users:
            bot.send_message(
                call.message.chat.id,
                "📋 **No banned users.**",
                parse_mode="Markdown",
            )
        else:
            markup = types.InlineKeyboardMarkup(row_width=1)
            for buid in banned_users:
                profile = user_profiles.get(buid, {})
                name = profile.get("name") or str(buid)
                markup.add(
                    types.InlineKeyboardButton(
                        f"✅ {name} (`{buid}`)", callback_data=f"unban_{buid}", style="success")
                )
            bot.send_message(
                call.message.chat.id,
                "✅ **Select a user to unban:**",
                reply_markup=markup,
                parse_mode="Markdown",
            )

    elif data.startswith("unban_") and user_id in admin_ids:
        target_uid = int(data.split("_", 1)[1])
        unban_user_db(target_uid, admin_id=user_id)
        bot.answer_callback_query(call.id, "Unbanned!")
        bot.send_message(
            call.message.chat.id,
            f"✅ **User `{target_uid}` has been unbanned.**",
            parse_mode="Markdown",
        )
        try:
            bot.send_message(
                target_uid,
                "✅ **You have been unbanned. You can use the bot again.**",
                parse_mode="Markdown",
            )
        except Exception:
            pass

    elif data.startswith("banreason_") and user_id in admin_ids:
        _, target_uid, reason_code = data.split("_", 2)
        target_uid = int(target_uid)

        if reason_code == "custom":
            bot.answer_callback_query(call.id)
            msg = bot.send_message(
                call.message.chat.id,
                f"📝 **Type the ban reason for `{target_uid}`:**",
                parse_mode="Markdown",
            )
            safe_next_step(msg, lambda m: process_ban_user_reason(m, target_uid))
            return

        reason_map = {
            "Spam": "Spam",
            "Abuse": "Abuse",
            "Scam": "Scam/Fraud",
            "Violation": "Rule Violation",
            "none": None,
        }
        reason = reason_map.get(reason_code)
        bot.answer_callback_query(call.id, "Banned!")
        finalize_ban(call.message.chat.id, target_uid, reason, user_id)

    # --- File Management Callbacks ---
    elif data.startswith("file_"):
        _, owner_id, fname = data.split("_", 2)
        owner_id = int(owner_id)
        file_type, status = get_file_record(owner_id, fname)

        if file_type is None:
            bot.answer_callback_query(call.id, "❌ File not found.")
            return

        is_running = status == "approved" and is_bot_running(owner_id, fname)
        approval_text = "✅ Approved" if status == "approved" else "⏳ Pending"

        card_text = (
            f"📋 **File Controls**\n\n"
            f"📁 **File:** `{fname}`\n"
            f"📊 **Type:** `{file_type}`\n"
            f"👤 **User:** `{owner_id}`\n"
            f"🔄 **Status:** `{'Running' if is_running else 'Stopped'}`\n"
            f"📝 **Approval:** {approval_text}"
        )

        markup = types.InlineKeyboardMarkup(row_width=2)
        if is_running:
            markup.add(
                types.InlineKeyboardButton(
                    "🛑 Stop", callback_data=f"stop_{owner_id}_{fname}", style="primary"),
                types.InlineKeyboardButton(
                    "🗑️ Delete", callback_data=f"del_{owner_id}_{fname}", style="danger"),
            )
        else:
            markup.add(
                types.InlineKeyboardButton(
                    "🟢 Start", callback_data=f"start_{owner_id}_{fname}", style="primary"),
                types.InlineKeyboardButton(
                    "🗑️ Delete", callback_data=f"del_{owner_id}_{fname}", style="danger"),
            )
        markup.add(
            types.InlineKeyboardButton(
                "📜 View Logs", callback_data=f"viewlog_{owner_id}_{fname}", style="primary")
        )
        if user_id in admin_ids:
            markup.add(
                types.InlineKeyboardButton(
                    "⬇️ Download", callback_data=f"download_{owner_id}_{fname}", style="primary")
            )
        markup.add(
            types.InlineKeyboardButton(
                f"Status: {approval_text}", callback_data=f"statuslbl_{owner_id}_{fname}", style="primary")
        )
        markup.add(
            types.InlineKeyboardButton(
                "⬅️ Back to Files", callback_data=f"backfiles_{owner_id}", style="primary")
        )

        bot.send_message(
            call.message.chat.id, card_text, reply_markup=markup, parse_mode="Markdown"
        )

    elif data.startswith("download_") and user_id in admin_ids:
        _, owner_id, fname = data.split("_", 2)
        owner_id = int(owner_id)
        fpath = os.path.join(get_user_folder(owner_id), fname)
        if not os.path.exists(fpath):
            bot.answer_callback_query(call.id, "❌ File not found on disk.")
            return
        bot.answer_callback_query(call.id, "Sending file...")
        try:
            with open(fpath, "rb") as f:
                bot.send_document(
                    call.message.chat.id,
                    f,
                    caption=f"📄 `{fname}` — User `{owner_id}`",
                    parse_mode="Markdown",
                )
        except Exception as e:
            bot.send_message(
                call.message.chat.id, f"❌ **Failed to send file:** {e}"
            )

    elif data.startswith("statuslbl_"):
        _, owner_id, fname = data.split("_", 2)
        _, status = get_file_record(int(owner_id), fname)
        label = "✅ This file is approved." if status == "approved" else "⏳ This file is pending admin approval."
        bot.answer_callback_query(call.id, label, show_alert=True)

    elif data.startswith("backfiles_"):
        _, owner_id = data.split("_", 1)
        owner_id = int(owner_id)
        bot.answer_callback_query(call.id)
        chunks = _build_check_files_chunks(owner_id)
        if not chunks:
            safe_send(
                call.message.chat.id, "📁 **Your Files:**\n\n*(No files uploaded yet)*"
            )
        else:
            for i, chunk in enumerate(chunks, 1):
                text, markup = _build_check_files_view(
                    owner_id, files_chunk=chunk, page=i, total_pages=len(chunks)
                )
                safe_send(call.message.chat.id, text, reply_markup=markup)

    elif data.startswith("start_"):
        _, owner_id, fname = data.split("_", 2)
        owner_id = int(owner_id)
        file_type, status = get_file_record(owner_id, fname)

        if file_type is None:
            bot.answer_callback_query(call.id, "❌ File not found.")
            return
        if status == "pending":
            bot.answer_callback_query(call.id, "⏳ Awaiting admin approval.")
            return
        if is_bot_running(owner_id, fname):
            bot.answer_callback_query(call.id, "Already running.")
            return

        user_folder = get_user_folder(owner_id)
        file_path = os.path.join(user_folder, fname)
        if not os.path.exists(file_path):
            bot.answer_callback_query(call.id, "❌ File not found on disk.")
            return

        bot.answer_callback_query(call.id, "Starting...")
        if file_type == "js":
            threading.Thread(
                target=run_js_script,
                args=(file_path, owner_id, user_folder, fname, call.message),
            ).start()
        else:
            threading.Thread(
                target=run_script,
                args=(file_path, owner_id, user_folder, fname, call.message),
            ).start()

    elif data.startswith("approve_"):
        if user_id not in admin_ids and user_id != OWNER_ID:
            bot.answer_callback_query(call.id, "⛔ Not authorized.")
            return
        _, owner_id, fname = data.split("_", 2)
        owner_id = int(owner_id)
        file_type, status = get_file_record(owner_id, fname)
        if file_type is None:
            bot.answer_callback_query(call.id, "❌ File no longer exists.")
            return

        update_file_status_db(owner_id, fname, "approved")
        bot.answer_callback_query(call.id, "✅ Successfully Approved!")

        admin_profile = user_profiles.get(user_id, {})
        admin_name = md_escape(admin_profile.get("name") or "Admin")
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        edit_action_message(
            call,
            f"✅ **Successfully Approved**\n\n"
            f"📁 **File:** `{fname}`\n"
            f"👤 **User:** `{owner_id}`\n"
            f"👮‍♂️ **Approved by:** {admin_name}\n"
            f"⏰ **Time:** `{now_str}`",
        )

        user_folder = get_user_folder(owner_id)
        file_path = os.path.join(user_folder, fname)
        if file_type == "js":
            threading.Thread(
                target=run_js_script,
                args=(file_path, owner_id, user_folder, fname, call.message),
            ).start()
        else:
            threading.Thread(
                target=run_script,
                args=(file_path, owner_id, user_folder, fname, call.message),
            ).start()

        try:
            safe_send(
                owner_id,
                f"✅ **File Approved!**\n\n"
                f"📁 **File:** `{fname}`\n"
                f"👮‍♂️ **Approved by:** {admin_name}\n"
                f"⏰ **Time:** `{now_str}`\n\n"
                f"You can now run this file using /checkfiles",
            )
        except Exception as e:
            logger.warning(f"Could not notify user {owner_id}: {e}")

    elif data.startswith("reject_"):
        if user_id not in admin_ids and user_id != OWNER_ID:
            bot.answer_callback_query(call.id, "⛔ Not authorized.")
            return
        _, owner_id, fname = data.split("_", 2)
        owner_id = int(owner_id)

        remove_user_file_db(owner_id, fname)
        ufolder = get_user_folder(owner_id)
        fpath = os.path.join(ufolder, fname)
        if os.path.exists(fpath):
            os.remove(fpath)

        bot.answer_callback_query(call.id, "❌ Successfully Rejected!")

        admin_profile = user_profiles.get(user_id, {})
        admin_name = md_escape(admin_profile.get("name") or "Admin")
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        edit_action_message(
            call,
            f"❌ **Successfully Rejected**\n\n"
            f"📁 **File:** `{fname}`\n"
            f"👤 **User:** `{owner_id}`\n"
            f"👮‍♂️ **Rejected by:** {admin_name}\n"
            f"⏰ **Time:** `{now_str}`",
        )
        try:
            safe_send(
                owner_id,
                f"❌ **File Rejected!**\n\n"
                f"📁 **File:** `{fname}`\n"
                f"👮‍♂️ **Rejected by:** {admin_name}\n"
                f"⏰ **Time:** `{now_str}`\n\n"
                f"Reason: File rejected by admin. Please upload a valid file.",
            )
        except Exception as e:
            logger.warning(f"Could not notify user {owner_id}: {e}")

    elif data.startswith("stop_"):
        _, owner_id, fname = data.split("_", 2)
        skey = f"{owner_id}_{fname}"
        was_running = skey in bot_scripts
        if was_running:
            kill_process_tree(bot_scripts[skey])
            del bot_scripts[skey]
        bot.answer_callback_query(call.id, "Stopped!")
        bot.send_message(
            call.message.chat.id,
            f"🛑 **Script '{fname}' stopped!** (For User: `{owner_id}`)",
            parse_mode="Markdown",
        )
        if was_running:
            notify_admin_log(
                f"🔴 **Bot Stopped**\n\n"
                f"👤 **User:** `{owner_id}`\n"
                f"📄 **File:** `{fname}`\n"
                f"🕒 **Time:** `{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}`"
            )

    elif data.startswith("del_"):
        _, owner_id, fname = data.split("_", 2)
        skey = f"{owner_id}_{fname}"
        was_running = skey in bot_scripts
        if was_running:
            kill_process_tree(bot_scripts[skey])
            del bot_scripts[skey]
        remove_user_file_db(int(owner_id), fname)
        ufolder = get_user_folder(int(owner_id))
        fpath = os.path.join(ufolder, fname)
        if os.path.exists(fpath):
            os.remove(fpath)
        bot.answer_callback_query(call.id, "Deleted!")
        bot.send_message(
            call.message.chat.id,
            f"🗑️ **Record `{fname}` (User `{owner_id}`) and file `{fname}` deleted!**",
            parse_mode="Markdown",
        )
        if was_running:
            notify_admin_log(
                f"🔴 **Bot Stopped (Deleted)**\n\n"
                f"👤 **User:** `{owner_id}`\n"
                f"📄 **File:** `{fname}`\n"
                f"🕒 **Time:** `{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}`"
            )


# --- Step Handlers ---
def process_add_plan(message):
    try:
        parts = [p.strip() for p in message.text.split("|")]
        name, limit, price, duration, buy_link = (
            parts[0],
            int(parts[1]),
            parts[2],
            int(parts[3]),
            parts[4],
        )
        add_plan_db(name, limit, price, duration, buy_link)
        bot.reply_to(
            message,
            f"✅ **Plan `{name}` added successfully!**",
            parse_mode="Markdown",
        )
    except Exception as e:
        bot.reply_to(message, f"❌ Invalid Format! Error: {e}")


def process_ban_user(message):
    identifier = message.text.strip()
    uid = resolve_user_identifier(identifier)
    if uid is None:
        # Allow banning a raw numeric ID even if we have no profile on file
        if identifier.lstrip("-").isdigit():
            uid = int(identifier)
        else:
            bot.reply_to(
                message,
                f"❌ **No user found matching `{identifier}`.**",
                parse_mode="Markdown",
            )
            return

    if uid == OWNER_ID:
        bot.reply_to(message, "❌ **You cannot ban the Owner!**")
        return

    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton("Spam", callback_data=f"banreason_{uid}_Spam", style="primary"),
        types.InlineKeyboardButton("Abuse", callback_data=f"banreason_{uid}_Abuse", style="primary"),
    )
    markup.add(
        types.InlineKeyboardButton(
            "Scam/Fraud", callback_data=f"banreason_{uid}_Scam", style="primary"),
        types.InlineKeyboardButton(
            "Rule Violation", callback_data=f"banreason_{uid}_Violation", style="primary"),
    )
    markup.add(
        types.InlineKeyboardButton(
            "✏️ Custom Reason", callback_data=f"banreason_{uid}_custom", style="primary"),
        types.InlineKeyboardButton(
            "⏭️ No Reason", callback_data=f"banreason_{uid}_none", style="primary"),
    )
    bot.reply_to(
        message,
        f"📝 **Select a reason for banning `{uid}`:**",
        reply_markup=markup,
        parse_mode="Markdown",
    )


def finalize_ban(chat_id, target_uid, reason, admin_id):
    ban_user_db(target_uid, reason=reason, admin_id=admin_id)
    bot.send_message(
        chat_id,
        f"🚫 **User `{target_uid}` has been banned.**"
        + (f"\n📝 Reason: {md_escape(reason)}" if reason else ""),
        parse_mode="Markdown",
    )
    try:
        ban_msg = "🚫 **You have been banned from using this bot.**"
        if reason:
            ban_msg += f"\n📝 Reason: {reason}"
        bot.send_message(target_uid, ban_msg, parse_mode="Markdown")
    except Exception:
        pass


def process_ban_user_reason(message, target_uid):
    reason_text = message.text.strip()
    reason = None if reason_text.lower() == "skip" else reason_text
    finalize_ban(message.chat.id, target_uid, reason, message.from_user.id)


def process_bulk_delete(message):
    identifier = message.text.strip()
    uid = resolve_user_identifier(identifier)
    if uid is None:
        if identifier.lstrip("-").isdigit():
            uid = int(identifier)
        else:
            bot.reply_to(
                message,
                f"❌ **No user found matching `{identifier}`.**",
                parse_mode="Markdown",
            )
            return

    files = list(user_files.get(uid, []))
    if not files:
        bot.reply_to(
            message, f"📋 **User `{uid}` has no files.**", parse_mode="Markdown"
        )
        return

    deleted = 0
    for fname, ftype, status in files:
        skey = f"{uid}_{fname}"
        if skey in bot_scripts:
            kill_process_tree(bot_scripts[skey])
            del bot_scripts[skey]
        remove_user_file_db(uid, fname)
        fpath = os.path.join(get_user_folder(uid), fname)
        if os.path.exists(fpath):
            os.remove(fpath)
        deleted += 1

    bot.reply_to(
        message,
        f"🗑️ **Deleted `{deleted}` file(s) for User `{uid}`.**",
        parse_mode="Markdown",
    )
    try:
        bot.send_message(
            uid,
            f"⚠️ **All your hosted files (`{deleted}`) have been removed by an admin.**",
            parse_mode="Markdown",
        )
    except Exception:
        pass


def process_ban_log_query(message):
    query = message.text.strip()
    if query.lower() == "all":
        rows = get_ban_log(limit=30)
    else:
        uid = resolve_user_identifier(query)
        if uid is None and query.lstrip("-").isdigit():
            uid = int(query)
        if uid is None:
            bot.reply_to(
                message,
                f"❌ **No user found matching `{query}`.**",
                parse_mode="Markdown",
            )
            return
        rows = get_ban_log(user_id=uid, limit=30)

    if not rows:
        bot.reply_to(
            message, "📋 **No ban history found.**", parse_mode="Markdown"
        )
        return

    lines = ["📝 **Ban Log:**\n"]
    for uid, action, reason, admin_id_, ts in rows:
        date_str = ts.split("T")[0] if ts else "?"
        icon = "🚫" if action == "ban" else "✅"
        line = f"{icon} `{uid}` — {action} by `{admin_id_}` on {date_str}"
        if reason:
            line += f" — {md_escape(reason)}"
        lines.append(line)

    chunk = ""
    for line in lines:
        if len(chunk) + len(line) + 1 > 3500:
            safe_send(message.chat.id, chunk)
            chunk = ""
        chunk += line + "\n"
    if chunk:
        safe_send(message.chat.id, chunk)


def process_edit_faq(message):
    set_setting("faq_text", message.text)
    bot.reply_to(message, "✅ **FAQ updated!**", parse_mode="Markdown")


def process_edit_terms(message):
    set_setting("terms_text", message.text)
    bot.reply_to(
        message, "✅ **Terms & Conditions updated!**", parse_mode="Markdown"
    )


def process_edit_bot_off_msg(message):
    set_setting("bot_off_message", message.text)
    bot.reply_to(message, "✅ **Bot Off Message updated!**", parse_mode="Markdown")


def process_change_free_limit(message):
    try:
        new_limit = int(message.text.strip())
        if new_limit < 0:
            raise ValueError("Limit cannot be negative")
        set_setting("free_user_limit", str(new_limit))
        bot.reply_to(
            message,
            f"✅ **Free user file limit changed to `{new_limit}`.**",
            parse_mode="Markdown",
        )
    except ValueError as e:
        bot.reply_to(message, f"❌ **Invalid number.** {e}")


def process_set_user_limit_target(message):
    identifier = message.text.strip()
    uid = resolve_user_identifier(identifier)
    if uid is None and identifier.lstrip("-").isdigit():
        uid = int(identifier)
    if uid is None:
        bot.reply_to(
            message,
            f"❌ **No user found matching `{identifier}`.**",
            parse_mode="Markdown",
        )
        return

    markup = types.InlineKeyboardMarkup(row_width=3)
    presets = [0, 3, 5, 10, 15, 20, 30, 50]
    markup.add(
        *[
            types.InlineKeyboardButton(
                str(p), callback_data=f"setulimit_{uid}_{p}", style="primary"
            )
            for p in presets
        ]
    )
    markup.add(
        types.InlineKeyboardButton(
            "✏️ Custom", callback_data=f"setulimit_{uid}_custom", style="primary"),
        types.InlineKeyboardButton(
            "♻️ Reset to Default", callback_data=f"setulimit_{uid}_reset", style="primary"),
    )
    bot.reply_to(
        message,
        f"✏️ **Select a file limit for User `{uid}`:**",
        reply_markup=markup,
        parse_mode="Markdown",
    )


def process_set_user_limit_apply(message, target_uid):
    try:
        new_limit = int(message.text.strip())
        if new_limit < 0:
            raise ValueError("Limit cannot be negative")
        set_user_limit_override(target_uid, new_limit)
        bot.reply_to(
            message,
            f"✅ **User `{target_uid}`'s file limit set to `{new_limit}`.**",
            parse_mode="Markdown",
        )
        try:
            bot.send_message(
                target_uid,
                f"ℹ️ **Your file upload limit has been changed to `{new_limit}` by an admin.**",
                parse_mode="Markdown",
            )
        except Exception:
            pass
    except ValueError as e:
        bot.reply_to(message, f"❌ **Invalid number.** {e}")


def process_write_message(message):
    user_id = message.from_user.id
    profile = user_profiles.get(user_id, {})
    name = md_escape(profile.get("name") or message.from_user.first_name or "Unknown")
    username = (
        f"@{md_escape(profile['username'])}"
        if profile.get("username")
        else "N/A"
    )

    header = (
        f"📩 **New Support Message**\n\n"
        f"👤 **From:** {name} ({username})\n"
        f"🆔 **User ID:** `{user_id}`"
    )

    sent_to_any = False
    for aid in admin_ids | {OWNER_ID}:
        try:
            safe_send(aid, header)
            bot.copy_message(aid, message.chat.id, message.message_id)
            sent_to_any = True
        except Exception as e:
            logger.warning(f"Could not relay support message to {aid}: {e}")

    if sent_to_any:
        bot.reply_to(
            message,
            "✅ **Your message has been sent to the admin. We'll get back to you soon!**",
            parse_mode="Markdown",
        )
    else:
        bot.reply_to(
            message,
            "❌ **Failed to send your message. Please try again later.**",
            parse_mode="Markdown",
        )


def process_check_user(message):
    identifier = message.text.strip()
    uid = resolve_user_identifier(identifier)
    if uid is None:
        bot.reply_to(
            message,
            f"❌ **No user found matching `{identifier}`.**",
            parse_mode="Markdown",
        )
        return
    safe_send(message.chat.id, build_user_detail_text(uid))


def process_add_force_channel(message):
    try:
        parts = [p.strip() for p in message.text.split("|")]
        name, url = parts[0], parts[1]
        chat_id = "@" + url.rstrip("/").split("/")[-1].lstrip("@")
        add_force_sub_channel_db(name, chat_id, url)
        bot.reply_to(
            message,
            f"✅ **Force-subscribe channel added!**\n📛 Name: `{name}`\n🔗 `{chat_id}`",
            parse_mode="Markdown",
        )
    except Exception as e:
        bot.reply_to(
            message,
            f"❌ **Error:** {e}\nFormat: `DisplayName | https://t.me/ChannelUsername`",
            parse_mode="Markdown",
        )


def process_change_update_channel(message):
    new_link = message.text.strip()
    set_update_channel_db(new_link)
    bot.reply_to(
        message,
        f"✅ **Updates Channel changed to:** {new_link}",
        parse_mode="Markdown",
    )


def process_change_owner_username(message):
    new_username = message.text.strip()
    if not new_username.startswith("@"):
        new_username = "@" + new_username
    set_setting("contact_owner_username", new_username)
    bot.reply_to(
        message,
        f"✅ **Owner username changed to:** {new_username}",
        parse_mode="Markdown",
    )


def process_custom_subscription(message, target_uid):
    try:
        parts = message.text.split()
        limit, days = int(parts[0]), int(parts[1])
        if limit < 0 or days <= 0:
            raise ValueError("Limit must be >= 0 and Days must be > 0")

        exp = datetime.now() + timedelta(days=days)
        save_subscription(target_uid, "Custom", exp)
        set_user_limit_override(target_uid, limit)
        log_sale(target_uid, "Custom", "N/A", message.from_user.id)

        bot.reply_to(
            message,
            f"✅ **Custom subscription active for User `{target_uid}`!**\n"
            f"📁 File Limit: `{limit}`\n📅 Validity: `{days}` days",
            parse_mode="Markdown",
        )
        try:
            bot.send_message(
                target_uid,
                f"🎉 **Your plan is now active!**\n\n"
                f"💎 **Active Plan:** `Custom`\n"
                f"📁 **File Limit:** `{limit}`\n"
                f"📅 **Validity:** `{days}` days\n"
                f"⏰ **Expires on:** `{exp.strftime('%Y-%m-%d %H:%M')}`",
                parse_mode="Markdown",
            )
        except Exception:
            pass
    except (IndexError, ValueError) as e:
        bot.reply_to(
            message,
            f"❌ **Invalid format.** {e}\nFormat: `FileLimit Days` (e.g. `20 30`)",
        )


def process_add_subscription_target(message):
    identifier = message.text.strip()
    uid = resolve_user_identifier(identifier)
    if uid is None and identifier.lstrip("-").isdigit():
        uid = int(identifier)
    if uid is None:
        bot.reply_to(
            message,
            f"❌ **No user found matching `{identifier}`.**",
            parse_mode="Markdown",
        )
        return

    plans = get_all_plans()
    markup = types.InlineKeyboardMarkup(row_width=1)
    for plan_id, name, limit, price, duration, buy_link in plans:
        markup.add(
            types.InlineKeyboardButton(
                f"💎 {name} — {limit} files, {duration}d, {price}",
                callback_data=f"grantsub_{uid}_{plan_id}", style="primary")
        )
    markup.add(
        types.InlineKeyboardButton(
            "✏️ Custom (Set File Limit & Days)",
            callback_data=f"customsub_{uid}", style="primary")
    )
    bot.reply_to(
        message,
        f"💎 **Select a plan to grant User `{uid}`**, or set a custom limit/validity:",
        reply_markup=markup,
        parse_mode="Markdown",
    )





def process_add_admin(message):
    try:
        target_uid = int(message.text.strip())
        add_admin_db(target_uid)
        bot.reply_to(
            message,
            f"✅ **User `{target_uid}` is now an Admin!**",
            parse_mode="Markdown",
        )
        try:
            bot.send_message(
                target_uid,
                "🛡️ **You have been promoted to Admin!**",
                parse_mode="Markdown",
            )
        except Exception:
            pass
    except Exception as e:
        bot.reply_to(message, f"❌ Error: {e}")





def process_broadcast(message):
    broadcast_text = message.text
    status_msg = bot.reply_to(
        message, "📣 **Broadcasting message...**", parse_mode="Markdown"
    )

    def run_broadcast():
        sent, failed = 0, 0
        for uid in list(active_users):
            try:
                result = safe_send(uid, f"📣 **Announcement:**\n\n{broadcast_text}")
                if result:
                    sent += 1
                else:
                    failed += 1
            except Exception:
                failed += 1
        bot.edit_message_text(
            f"✅ **Broadcast complete!**\n📤 Sent: `{sent}`\n❌ Failed: `{failed}`",
            message.chat.id,
            status_msg.message_id,
            parse_mode="Markdown",
        )

    threading.Thread(target=run_broadcast).start()


def process_broadcast_one_target(message):
    identifier = message.text.strip()
    uid = resolve_user_identifier(identifier)
    if uid is None:
        bot.reply_to(
            message,
            f"❌ **No user found matching `{identifier}`.**",
            parse_mode="Markdown",
        )
        return
    profile = user_profiles.get(uid, {})
    name = md_escape(profile.get("name") or str(uid))
    msg = bot.reply_to(
        message,
        f"✍️ **Send the message to deliver to {name} (`{uid}`):**",
        parse_mode="Markdown",
    )
    safe_next_step(msg, lambda m: process_broadcast_one_send(m, uid))


def process_broadcast_one_send(message, target_uid):
    text = message.text
    result = safe_send(target_uid, f"📩 **Message from Admin:**\n\n{text}")
    if result:
        bot.reply_to(
            message,
            f"✅ **Message sent to `{target_uid}`.**",
            parse_mode="Markdown",
        )
    else:
        bot.reply_to(
            message,
            f"❌ **Failed to send message to `{target_uid}`.** (They may have blocked the bot.)",
            parse_mode="Markdown",
        )


# --- Text Handler Mapping ---
def _logic_manual_install(message):
    msg = bot.reply_to(
        message,
        "📦 **Manual Module Install**\n\n"
        "Send the package name you want to install:\n"
        "• Python package → just the name, e.g. `requests`\n"
        "• Node.js package → prefix with `npm:`, e.g. `npm:axios`",
        parse_mode="Markdown",
    )
    safe_next_step(msg, process_manual_install)


def process_manual_install(message):
    pkg_input = message.text.strip()
    status_msg = bot.reply_to(
        message, f"⏳ **Installing `{pkg_input}`...**", parse_mode="Markdown"
    )

    if pkg_input.lower().startswith("npm:"):
        pkg_name = pkg_input[4:].strip()
        cmd = ["npm", "install", "-g", pkg_name]
    else:
        pkg_name = pkg_input
        cmd = [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--break-system-packages",
            pkg_name,
        ]

    def run_install():
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
            if res.returncode == 0:
                bot.edit_message_text(
                    f"✅ **`{pkg_name}` installed successfully!**",
                    message.chat.id,
                    status_msg.message_id,
                    parse_mode="Markdown",
                )
            else:
                err = (res.stderr or "Unknown error")[-500:]
                bot.edit_message_text(
                    f"❌ **Failed to install `{pkg_name}`.**\n\n`{err}`",
                    message.chat.id,
                    status_msg.message_id,
                    parse_mode="Markdown",
                )
        except Exception as e:
            bot.edit_message_text(
                f"❌ **Error:** {str(e)}",
                message.chat.id,
                status_msg.message_id,
                parse_mode="Markdown",
            )

    threading.Thread(target=run_install).start()





def _logic_help(message):
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton(
            "✍️ Write Message", callback_data="write_message_init", style="primary")
    )
    markup.row(
        types.InlineKeyboardButton("❓ FAQ", callback_data="help_faq", style="primary"),
        types.InlineKeyboardButton("📄 Terms", callback_data="help_terms", style="primary"),
    )
    bot.reply_to(
        message,
        "🆘 **Support**\n\nNeed help? Send us a message.",
        reply_markup=markup,
        parse_mode="Markdown",
    )


@bot.message_handler(commands=["plans"])
def plans_cmd(message):
    if is_banned(message.from_user.id):
        bot.reply_to(message, "🚫 **You are banned from using this bot.**")
        return
    if not enforce_force_sub(message.from_user.id, message.chat.id):
        return
    _logic_view_plans(message)


@bot.message_handler(commands=["checkfiles"])
def checkfiles_cmd(message):
    if is_banned(message.from_user.id):
        bot.reply_to(message, "🚫 **You are banned from using this bot.**")
        return
    if bot_locked and message.from_user.id not in admin_ids:
        bot.reply_to(message, get_bot_off_message())
        return
    if not enforce_force_sub(message.from_user.id, message.chat.id):
        return
    touch_last_seen(message.from_user.id)
    _logic_check_files(message)


def _logic_updates_channel(message):
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton("📣 Updates Channel", url=UPDATE_CHANNEL, style="primary")
    )
    bot.reply_to(
        message,
        "📣 **Updates Channel**\n\nVisit our Updates Channel:",
        reply_markup=markup,
        parse_mode="Markdown",
    )


def _logic_bot_speed(message):
    user_id = message.from_user.id
    start = time.time()
    try:
        bot.get_me()
    except Exception:
        pass
    elapsed_ms = round((time.time() - start) * 1000, 2)

    lock_status = "🔒 Locked" if bot_locked else "🔓 Unlocked"
    status_line = get_user_status_line(user_id)

    bot.reply_to(
        message,
        f"⚡ **Bot Speed & Status:**\n\n"
        f"⏰ **API Response Time:** `{elapsed_ms} ms`\n"
        f"🚦 **Bot Status:** {lock_status}\n"
        f"👤 **Your Level:** {status_line}",
        parse_mode="Markdown",
    )


def _logic_statistics(message):
    user_id = message.from_user.id

    total_file_records = sum(len(files) for files in user_files.values())
    total_active_bots = len(bot_scripts)
    your_running_bots = sum(
        1
        for skey, info in bot_scripts.items()
        if info.get("script_owner_id") == user_id
    )

    bot.reply_to(
        message,
        f"📊 **Bot Statistics:**\n\n"
        f"👥 **Total Users:** `{len(active_users)}`\n"
        f"🚫 **Banned Users:** `{len(banned_users)}`\n"
        f"📁 **Total File Records:** `{total_file_records}`\n"
        f"🟢 **Total Active Bots:** `{total_active_bots}`\n"
        f"🤖 **Your Running Bots:** `{your_running_bots}`",
        parse_mode="Markdown",
    )


def _logic_contact_owner(message):
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton(
            "📞 Contact Owner",
            url=f"https://t.me/{get_contact_owner_username().lstrip('@')}",
        )
    )
    bot.reply_to(
        message,
        "📞 **Contact Owner**\n\nClick to contact Owner:",
        reply_markup=markup,
        parse_mode="Markdown",
    )


def safe_send(chat_id, text, reply_markup=None):
    """Sends a Markdown message; if Telegram rejects it (e.g. due to
    special characters in an interpolated name), retries as plain text
    instead of failing silently."""
    try:
        return bot.send_message(
            chat_id, text, reply_markup=reply_markup, parse_mode="Markdown"
        )
    except Exception as e:
        logger.warning(f"Markdown send failed, retrying as plain text: {e}")
        try:
            return bot.send_message(chat_id, text, reply_markup=reply_markup)
        except Exception as e2:
            logger.error(f"Plain text send also failed: {e2}")
            return None


def edit_action_message(call, new_text):
    """Updates the admin's approval-request message in place after they
    act on it. The request may be a document (file attached) or plain
    text, so this tries caption-edit first and falls back to text-edit."""
    chat_id = call.message.chat.id
    message_id = call.message.message_id
    try:
        bot.edit_message_caption(
            caption=new_text,
            chat_id=chat_id,
            message_id=message_id,
            parse_mode="Markdown",
        )
        return
    except Exception:
        pass
    try:
        bot.edit_message_text(
            new_text, chat_id, message_id, parse_mode="Markdown"
        )
    except Exception as e:
        logger.warning(f"Could not update action message: {e}")
        safe_send(chat_id, new_text)


def md_escape(text):
    """Escapes Markdown special characters in user-supplied text (like
    Telegram display names) so they can't break parse_mode='Markdown'
    sends. Without this, a name containing _, *, `, or [ silently
    crashes the send and the admin sees nothing happen."""
    if not text:
        return text
    for ch in ("\\", "_", "*", "`", "["):
        text = text.replace(ch, "\\" + ch)
    return text


def format_duration(td):
    total_seconds = int(td.total_seconds())
    days, rem = divmod(total_seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, _ = divmod(rem, 60)
    if days > 0:
        return f"{days}d {hours}h"
    elif hours > 0:
        return f"{hours}h {minutes}m"
    else:
        return f"{minutes}m"


def resolve_user_identifier(identifier):
    """Resolve a username (with or without @) or numeric user ID to a user_id."""
    identifier = identifier.strip()
    if identifier.lstrip("-").isdigit():
        uid = int(identifier)
        return uid if uid in active_users or uid in user_profiles else None
    uname = identifier.lstrip("@").lower()
    for uid, profile in user_profiles.items():
        if profile.get("username") and profile["username"].lower() == uname:
            return uid
    return None


def build_user_detail_text(user_id):
    profile = user_profiles.get(user_id, {})
    name = md_escape(profile.get("name") or "Unknown")
    username = profile.get("username")
    username_display = f"@{md_escape(username)}" if username else "N/A"
    status_line = get_user_status_line(user_id)
    files_list = user_files.get(user_id, [])

    joined_at = profile.get("joined_at")
    joined_display = joined_at.split("T")[0] if joined_at else "Unknown"
    last_seen = profile.get("last_seen")
    if last_seen:
        try:
            delta = datetime.now() - datetime.fromisoformat(last_seen)
            last_seen_display = f"{format_duration(delta)} ago"
        except Exception:
            last_seen_display = last_seen.split("T")[0]
    else:
        last_seen_display = "Unknown"

    limit_note = " (custom)" if user_id in user_limit_overrides else ""

    text = (
        f"👤 **User Details**\n\n"
        f"📛 **Name:** {name}\n"
        f"🔗 **Username:** {username_display}\n"
        f"🆔 **User ID:** `{user_id}`\n"
        f"🔰 **Status:** {status_line}\n"
        f"📁 **Files:** `{len(files_list)}/{get_user_file_limit(user_id)}`{limit_note}\n"
        f"📅 **Joined:** `{joined_display}`\n"
        f"🕒 **Last Seen:** `{last_seen_display}`\n"
    )

    if files_list:
        text += "\n**Files:**\n"
        for fname, ftype, fstatus in sorted(files_list):
            skey = f"{user_id}_{fname}"
            if skey in bot_scripts:
                elapsed = datetime.now() - bot_scripts[skey]["start_time"]
                run_info = f"🟢 Running ({format_duration(elapsed)})"
            else:
                run_info = "⚪ Stopped"
            approval = "✅ Approved" if fstatus == "approved" else "⏳ Pending"
            text += f"• `{fname}` ({ftype}) - {run_info} - {approval}\n"

    return text


BUTTON_MAPPING = {
    "📣 Updates Channel": _logic_updates_channel,
    "📤 Upload File": _logic_upload_file,
    "📁 Check Files": _logic_check_files,
    "⚡ Bot Speed": _logic_bot_speed,
    "📊 Statistics": _logic_statistics,
    "📞 Contact Owner": _logic_contact_owner,
    "📦 Manual Install": _logic_manual_install,
    "🆘 Help": _logic_help,
    "🛡️ Admin Panel": lambda m: bot.reply_to(
        m,
        "🛡️ **𝗔𝗱𝗺𝗶𝗻 𝗖𝗼𝗻𝘁𝗿𝗼𝗹 𝗣𝗮𝗻𝗲𝗹:**",
        reply_markup=create_admin_panel_inline(),
        parse_mode="Markdown",
    ),
}


@bot.message_handler(func=lambda m: m.text in BUTTON_MAPPING)
def handle_main_buttons(message):
    if is_banned(message.from_user.id):
        bot.reply_to(message, "🚫 **You are banned from using this bot.**")
        return
    if bot_locked and message.from_user.id not in admin_ids:
        bot.reply_to(message, get_bot_off_message())
        return
    if not enforce_force_sub(message.from_user.id, message.chat.id):
        return
    touch_last_seen(message.from_user.id)
    BUTTON_MAPPING[message.text](message)


@bot.message_handler(commands=["start"])
def start_cmd(message):
    _logic_send_welcome(message)


# --- Cleanup & Start ---
def cleanup():
    for key in list(bot_scripts.keys()):
        kill_process_tree(bot_scripts[key])


def expiry_warning_loop():
    """Runs in the background, checking every hour for two things:
    1. Subscriptions expiring within 24 hours → send a warning once.
    2. Subscriptions that have already expired → notify the user their
       plan has expired (with the admin's contact to renew), remove
       their custom file-limit override so they drop back to the Free
       tier automatically, and mark it so this only fires once."""
    while True:
        try:
            conn = sqlite3.connect(DATABASE_PATH, check_same_thread=False)
            c = conn.cursor()
            now = datetime.now()
            window_end = now + timedelta(hours=24)

            # --- 24h-before warning ---
            c.execute(
                "SELECT user_id, plan_name, expiry FROM subscriptions WHERE warned = 0"
            )
            warn_rows = c.fetchall()

            # --- Already-expired notification ---
            c.execute(
                "SELECT user_id, plan_name, expiry FROM subscriptions WHERE expired_notified = 0"
            )
            expired_rows = c.fetchall()
            conn.close()

            for uid, pname, expiry_str in warn_rows:
                try:
                    expiry = datetime.fromisoformat(expiry_str)
                except Exception:
                    continue
                if now < expiry <= window_end:
                    hours_left = round((expiry - now).total_seconds() / 3600, 1)
                    safe_send(
                        uid,
                        f"⏰ **Subscription Expiring Soon!**\n\n"
                        f"💎 **Plan:** {md_escape(pname)}\n"
                        f"⌛ **Expires in:** `{hours_left}` hours\n\n"
                        f"Renew soon to avoid losing access to file hosting.",
                    )
                    with DB_LOCK:
                        conn2 = sqlite3.connect(
                            DATABASE_PATH, check_same_thread=False
                        )
                        c2 = conn2.cursor()
                        c2.execute(
                            "UPDATE subscriptions SET warned = 1 WHERE user_id = ?",
                            (uid,),
                        )
                        conn2.commit()
                        conn2.close()

            for uid, pname, expiry_str in expired_rows:
                try:
                    expiry = datetime.fromisoformat(expiry_str)
                except Exception:
                    continue
                if now > expiry:
                    safe_send(
                        uid,
                        f"❌ **Your `{md_escape(pname)}` plan expired!**\n\n"
                        f"You're now on the Free plan (`{get_free_user_limit()}` files).\n"
                        f"👤 **Contact Admin to renew:** {get_contact_owner_username()}",
                    )
                    remove_user_limit_override(uid)
                    with DB_LOCK:
                        conn3 = sqlite3.connect(
                            DATABASE_PATH, check_same_thread=False
                        )
                        c3 = conn3.cursor()
                        c3.execute(
                            "UPDATE subscriptions SET expired_notified = 1 WHERE user_id = ?",
                            (uid,),
                        )
                        conn3.commit()
                        conn3.close()
        except Exception as e:
            logger.error(f"Expiry warning loop error: {e}")
        time.sleep(3600)  # check once per hour


atexit.register(cleanup)
threading.Thread(target=expiry_warning_loop, daemon=True).start()

if __name__ == "__main__":
    logger.info("🤖 Starting Bot with Auto Module Guide...")
    keep_alive()
    bot.infinity_polling(timeout=60, long_polling_timeout=30)
