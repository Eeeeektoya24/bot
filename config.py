"""Configuration and constants for Vectrabot-2.0 (ranks 1-6 + Iris-style commands)."""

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


def _parse_owner_ids() -> tuple[int, ...]:
    raw_multi = os.getenv("OWNER_IDS", "").strip()
    raw_single = os.getenv("OWNER_ID", "").strip()
    ids: list[int] = []
    for source in (raw_multi, raw_single):
        for part in source.replace(";", ",").split(","):
            token = part.strip()
            if token.isdigit():
                val = int(token)
                if val > 0 and val not in ids:
                    ids.append(val)
    if not ids:
        ids = [8587954062, 8912727930]
    return tuple(ids)


OWNER_IDS: tuple[int, ...] = _parse_owner_ids()
OWNER_ID: int = OWNER_IDS[0] if OWNER_IDS else 0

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

# ==========================
# STAFF RANKS (1-6, Iris-style)
# ==========================

CREATOR_RANK = 6
STAFF_RANKS = (1, 2, 3, 4, 5)

RANKS: dict[int, str] = {
    0: "Участник",
    1: "Младший модератор",
    2: "Модератор",
    3: "Старший модератор",
    4: "Младший администратор",
    5: "Старший администратор",
    6: "Создатель",
}

RANK_EMOJIS: dict[int, str] = {
    0: "👤",
    1: "🔹",
    2: "🔸",
    3: "🔰",
    4: "⭐",
    5: "🛡",
    6: "👑",
}

ACTIONS: dict[str, str] = {
    "punish": "Наказания (варн/мут/бан/кик)",
    "info": "Инфо о пользователях (/info)",
    "tickets": "Тикеты (поддержка/жалобы/идеи)",
    "notes": "Заметки по пользователям",
    "stats": "Статистика и PNG-графики",
    "purge": "Чистка смс и -чат/+чат",
    "automod": "Автомодерация и правила",
    "promote": "Повышение персонала",
    "demote": "Понижение персонала",
    "remove_staff": "Разжалование персонала",
}

ACTION_ALIASES: dict[str, str] = {
    "punish": "punish", "наказания": "punish", "варн": "punish", "мут": "punish", "бан": "punish", "кик": "punish",
    "info": "info", "инфо": "info", "инфа": "info", "досье": "info",
    "tickets": "tickets", "тикеты": "tickets", "тикет": "tickets", "поддержка": "tickets",
    "notes": "notes", "заметки": "notes", "заметка": "notes",
    "stats": "stats", "стата": "stats", "статистика": "stats", "графики": "stats",
    "purge": "purge", "очистка": "purge", "чистка": "purge", "смс": "purge", "чат": "purge", "пург": "purge",
    "automod": "automod", "автомод": "automod", "правила": "automod",
    "promote": "promote", "повысить": "promote", "повышение": "promote", "назначить": "promote",
    "demote": "demote", "понизить": "demote", "понижение": "demote",
    "remove_staff": "remove_staff", "снять": "remove_staff", "разжаловать": "remove_staff", "снятие": "remove_staff",
}

DEFAULT_RANK_PERMS: dict[int, set[str]] = {
    1: {"punish", "info", "tickets", "notes"},
    2: {"punish", "info", "tickets", "notes", "stats"},
    3: {"punish", "info", "tickets", "notes", "stats", "purge"},
    4: {"punish", "info", "tickets", "notes", "stats", "purge", "automod", "promote", "demote"},
    5: set(ACTIONS.keys()),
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
        "grow_seconds": 180,
        "xp": 10,
    },
    "tomato": {
        "name": "Помидор",
        "emoji": "🍅",
        "seed_cost": 80,
        "sell_price": 175,
        "grow_seconds": 600,
        "xp": 22,
    },
    "watermelon": {
        "name": "Арбуз",
        "emoji": "🍉",
        "seed_cost": 200,
        "sell_price": 460,
        "grow_seconds": 1800,
        "xp": 55,
    },
    "dragon": {
        "name": "Драконий фрукт",
        "emoji": "🐉",
        "seed_cost": 500,
        "sell_price": 1250,
        "grow_seconds": 3600,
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
WORK_COOLDOWN_SECONDS = 1800
WATER_BOOST_RATIO = 0.30
