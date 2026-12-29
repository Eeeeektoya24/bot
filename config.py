"""Configuration and constants for VECTRA BOT."""

from __future__ import annotations

import os
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()

# ==========================
# CORE BOT CONFIGURATION
# ==========================

BOT_NAME = os.getenv("BOT_NAME", "VECTRA BOT")
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_ID = int(os.getenv("OWNER_ID", "8912727930") or "0")
DB_PATH = os.getenv("DB_PATH", "vectra.db")
TIMEZONE_NAME = os.getenv("TIMEZONE", "Asia/Almaty")

try:
    TZ = ZoneInfo(TIMEZONE_NAME)
except Exception:
    TZ = ZoneInfo("UTC")
    TIMEZONE_NAME = "UTC"

DEFAULT_WARN_LIMIT = int(os.getenv("WARN_LIMIT", "3"))
DEFAULT_WARN_ACTION = os.getenv("WARN_ACTION", "mute")  # mute | kick | ban
DEFAULT_WARN_MUTE_MINUTES = int(os.getenv("WARN_MUTE_MINUTES", "1440"))
SHIFT_REMINDER_MINUTES = int(os.getenv("SHIFT_REMINDER_MINUTES", "10"))

# ==========================
# STAFF RANKS & PERMISSIONS
# ==========================

RANKS: dict[int, str] = {
    0: "Участник",
    1: "Младший модератор",
    2: "Старший модератор",
    3: "Младший администратор",
    4: "Старший администратор",
    5: "Создатель",
}

RANK_EMOJIS: dict[int, str] = {
    0: "👤",
    1: "🔹",
    2: "🔸",
    3: "⭐",
    4: "🛡️",
    5: "👑",
}

ACTIONS: dict[str, str] = {
    "punish": "Наказания (варн/мут/бан/кик)",
    "info": "Инфо о пользователях (/info)",
    "tickets": "Тикеты (поддержка/жалобы/идеи)",
    "notes": "Заметки по пользователям",
    "stats": "Статистика и PNG-графики",
    "schedule": "Управление графиком смен",
    "purge": "Очистка сообщений / чат-локи",
    "automod": "Настройки автомодерации",
    "promote": "Назначение и повышение персонала",
    "demote": "Понижение персонала",
    "remove_staff": "Снятие с должности",
}

DEFAULT_RANK_PERMS: dict[int, set[str]] = {
    1: {"punish", "info", "tickets", "notes", "stats"},
    2: {"punish", "info", "tickets", "notes", "stats", "purge", "schedule"},
    3: {
        "punish", "info", "tickets", "notes", "stats",
        "purge", "schedule", "automod", "promote", "demote",
    },
    4: set(ACTIONS.keys()),
}

# ==========================
# DAYS OF WEEK
# ==========================

WEEKDAYS_SHORT: list[str] = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
WEEKDAYS_FULL: list[str] = [
    "Понедельник", "Вторник", "Среда", "Четверг",
    "Пятница", "Суббота", "Воскресенье",
]
DAY_ALIASES: dict[str, int] = {
    "пн": 0, "пон": 0, "понедельник": 0, "mon": 0, "1": 0,
    "вт": 1, "вто": 1, "вторник": 1, "tue": 1, "2": 1,
    "ср": 2, "сре": 2, "среда": 2, "wed": 2, "3": 2,
    "чт": 3, "чет": 3, "четверг": 3, "thu": 3, "4": 3,
    "пт": 4, "пят": 4, "пятница": 4, "fri": 4, "5": 4,
    "сб": 5, "суб": 5, "суббота": 5, "sat": 5, "6": 5,
    "вс": 6, "вос": 6, "воскресенье": 6, "sun": 6, "7": 6,
}

# ==========================
# FARM CATALOG
# ==========================

CROPS: dict[str, dict] = {
    "wheat": {
        "name": "Пшеница",
        "emoji": "🌾",
        "seed_cost": 40,
        "sell_price": 85,
        "grow_seconds": 180,  # 3 мин
        "xp": 10,
    },
    "tomato": {
        "name": "Помидор",
        "emoji": "🍅",
        "seed_cost": 80,
        "sell_price": 175,
        "grow_seconds": 600,  # 10 мин
        "xp": 22,
    },
    "watermelon": {
        "name": "Арбуз",
        "emoji": "🍉",
        "seed_cost": 200,
        "sell_price": 460,
        "grow_seconds": 1800,  # 30 мин
        "xp": 55,
    },
    "dragon": {
        "name": "Драконий фрукт",
        "emoji": "🐉",
        "seed_cost": 500,
        "sell_price": 1250,
        "grow_seconds": 3600,  # 60 мин
        "xp": 130,
    },
}

CROP_ALIASES: dict[str, str] = {
    "wheat": "wheat", "пшеница": "wheat", "пш": "wheat", "1": "wheat",
    "tomato": "tomato", "помидор": "tomato", "томат": "tomato", "2": "tomato",
    "watermelon": "watermelon", "арбуз": "watermelon", "3": "watermelon",
    "dragon": "dragon", "дракон": "dragon", "драконий": "dragon", "4": "dragon",
}

MAX_PLOTS = 12
BASE_PLOTS = 3
PLOT_BASE_COST = 350
DAILY_REWARD_BASE = 250
DAILY_STREAK_BONUS = 50
WORK_COOLDOWN_SECONDS = 1800  # 30 мин
WATER_BOOST_RATIO = 0.30  # полив ускоряет на 30%
