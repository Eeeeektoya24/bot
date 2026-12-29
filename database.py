"""Thread-safe SQLite database layer for VECTRA BOT."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from typing import Any

from config import (
    ACTIONS,
    BASE_PLOTS,
    DB_PATH,
    DEFAULT_RANK_PERMS,
    DEFAULT_WARN_ACTION,
    DEFAULT_WARN_LIMIT,
    DEFAULT_WARN_MUTE_MINUTES,
    OWNER_ID,
)

_LOCK = threading.RLock()


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_iso(dt: datetime | None = None) -> str:
    return (dt or utc_now()).replace(microsecond=0).isoformat()


class Database:
    """Thin, safe SQLite wrapper supporting WAL mode and clean schema init."""

    def __init__(self, path: str = DB_PATH) -> None:
        self.path = path
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with _LOCK:
            self.conn.execute("PRAGMA journal_mode=WAL;")
            self.conn.execute("PRAGMA foreign_keys=ON;")
            self.conn.execute("PRAGMA busy_timeout=5000;")
        self.init_schema()

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Cursor:
        with _LOCK:
            cur = self.conn.execute(sql, params)
            self.conn.commit()
            return cur

    def fetchone(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Row | None:
        with _LOCK:
            return self.conn.execute(sql, params).fetchone()

    def fetchall(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        with _LOCK:
            return self.conn.execute(sql, params).fetchall()

    def close(self) -> None:
        with _LOCK:
            self.conn.close()

    def init_schema(self) -> None:
        with _LOCK:
            self.conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id INTEGER PRIMARY KEY,
                    full_name TEXT NOT NULL DEFAULT '',
                    username TEXT,
                    first_seen TEXT NOT NULL,
                    last_seen TEXT NOT NULL,
                    messages_total INTEGER NOT NULL DEFAULT 0,
                    is_bot INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS chats (
                    chat_id INTEGER PRIMARY KEY,
                    title TEXT NOT NULL DEFAULT '',
                    chat_type TEXT NOT NULL DEFAULT 'supergroup',
                    added_at TEXT NOT NULL,
                    last_activity TEXT NOT NULL,
                    automod_flood INTEGER NOT NULL DEFAULT 1,
                    flood_max_msgs INTEGER NOT NULL DEFAULT 6,
                    flood_window_sec INTEGER NOT NULL DEFAULT 8,
                    automod_links INTEGER NOT NULL DEFAULT 0,
                    automod_caps INTEGER NOT NULL DEFAULT 0,
                    automod_words INTEGER NOT NULL DEFAULT 1,
                    welcome_enabled INTEGER NOT NULL DEFAULT 0,
                    welcome_text TEXT NOT NULL DEFAULT '👋 Добро пожаловать, {name}!',
                    fun_enabled INTEGER NOT NULL DEFAULT 1,
                    warn_limit INTEGER NOT NULL DEFAULT 3,
                    warn_action TEXT NOT NULL DEFAULT 'mute',
                    warn_mute_minutes INTEGER NOT NULL DEFAULT 1440
                );

                CREATE TABLE IF NOT EXISTS banned_words (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    word TEXT NOT NULL,
                    added_by INTEGER,
                    created_at TEXT NOT NULL,
                    UNIQUE(chat_id, word)
                );

                CREATE TABLE IF NOT EXISTS message_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    hour INTEGER NOT NULL,
                    day_key TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_msg_day ON message_events(day_key);
                CREATE INDEX IF NOT EXISTS idx_msg_user ON message_events(user_id, day_key);
                CREATE INDEX IF NOT EXISTS idx_msg_chat ON message_events(chat_id, day_key);

                CREATE TABLE IF NOT EXISTS staff (
                    user_id INTEGER PRIMARY KEY,
                    rank INTEGER NOT NULL,
                    assigned_by INTEGER,
                    assigned_at TEXT NOT NULL,
                    title TEXT
                );

                CREATE TABLE IF NOT EXISTS staff_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    actor_id INTEGER NOT NULL,
                    target_id INTEGER NOT NULL,
                    action TEXT NOT NULL,
                    old_rank INTEGER,
                    new_rank INTEGER,
                    reason TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS permissions (
                    rank INTEGER NOT NULL,
                    action TEXT NOT NULL,
                    enabled INTEGER NOT NULL,
                    PRIMARY KEY(rank, action)
                );

                CREATE TABLE IF NOT EXISTS warnings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL DEFAULT 0,
                    user_id INTEGER NOT NULL,
                    admin_id INTEGER NOT NULL,
                    reason TEXT NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_warn_user ON warnings(user_id, active);

                CREATE TABLE IF NOT EXISTS mod_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL DEFAULT 0,
                    target_id INTEGER NOT NULL,
                    admin_id INTEGER NOT NULL,
                    action TEXT NOT NULL,
                    duration_min INTEGER,
                    reason TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    day_key TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_mod_day ON mod_logs(day_key);
                CREATE INDEX IF NOT EXISTS idx_mod_target ON mod_logs(target_id);
                CREATE INDEX IF NOT EXISTS idx_mod_admin ON mod_logs(admin_id);

                CREATE TABLE IF NOT EXISTS user_notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    author_id INTEGER NOT NULL,
                    text TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS shifts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    day_of_week INTEGER NOT NULL,
                    start_min INTEGER NOT NULL,
                    end_min INTEGER NOT NULL,
                    role_note TEXT NOT NULL DEFAULT 'Дежурство',
                    created_by INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_shift_day ON shifts(day_of_week, start_min);

                CREATE TABLE IF NOT EXISTS duty_sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    started_at TEXT NOT NULL,
                    ended_at TEXT,
                    duration_min INTEGER
                );
                CREATE INDEX IF NOT EXISTS idx_duty_user ON duty_sessions(user_id, ended_at);

                CREATE TABLE IF NOT EXISTS shift_reminders (
                    shift_id INTEGER NOT NULL,
                    date_key TEXT NOT NULL,
                    PRIMARY KEY(shift_id, date_key)
                );

                CREATE TABLE IF NOT EXISTS tickets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL,
                    user_id INTEGER NOT NULL,
                    chat_id INTEGER NOT NULL DEFAULT 0,
                    text TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open',
                    claimed_by INTEGER,
                    reply_text TEXT,
                    replied_by INTEGER,
                    staff_msg_id INTEGER,
                    staff_chat_id INTEGER,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_ticket_status ON tickets(status);

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT
                );

                CREATE TABLE IF NOT EXISTS farm (
                    user_id INTEGER PRIMARY KEY,
                    money INTEGER NOT NULL DEFAULT 500,
                    xp INTEGER NOT NULL DEFAULT 0,
                    level INTEGER NOT NULL DEFAULT 1,
                    plots_count INTEGER NOT NULL DEFAULT 3,
                    seeds_json TEXT NOT NULL DEFAULT '{"wheat": 3, "tomato": 1}',
                    crops_json TEXT NOT NULL DEFAULT '{}',
                    daily_streak INTEGER NOT NULL DEFAULT 0,
                    last_daily TEXT,
                    last_work TEXT,
                    total_earned INTEGER NOT NULL DEFAULT 0,
                    quiz_wins INTEGER NOT NULL DEFAULT 0,
                    games_won INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS farm_plots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    slot INTEGER NOT NULL,
                    crop_key TEXT,
                    planted_at TEXT,
                    ready_at TEXT,
                    watered INTEGER NOT NULL DEFAULT 0,
                    UNIQUE(user_id, slot)
                );
                """
            )
            self.conn.commit()
        self._seed_default_permissions()

    def _seed_default_permissions(self) -> None:
        with _LOCK:
            for rank in range(1, 5):
                allowed_set = DEFAULT_RANK_PERMS.get(rank, set())
                for action in ACTIONS:
                    enabled = 1 if action in allowed_set else 0
                    self.conn.execute(
                        "INSERT OR IGNORE INTO permissions(rank, action, enabled) VALUES (?, ?, ?)",
                        (rank, action, enabled),
                    )
            self.conn.commit()

    # ----------------------
    # Settings
    # ----------------------

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        row = self.fetchone("SELECT value FROM settings WHERE key=?", (key,))
        return row["value"] if row and row["value"] is not None else default

    def set_setting(self, key: str, value: str) -> None:
        self.execute(
            "INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)",
            (key, str(value)),
        )

    # ----------------------
    # Users & Chats
    # ----------------------

    def touch_user(
        self,
        user_id: int,
        full_name: str,
        username: str | None,
        is_bot: bool = False,
        inc_message: bool = False,
        chat_id: int | None = None,
        local_dt: datetime | None = None,
    ) -> None:
        now = utc_iso()
        uname = (username or "").lstrip("@") or None
        existing = self.fetchone("SELECT user_id FROM users WHERE user_id=?", (user_id,))
        if existing:
            if inc_message:
                self.execute(
                    """
                    UPDATE users
                    SET full_name=?, username=?, last_seen=?, messages_total=messages_total+1, is_bot=?
                    WHERE user_id=?
                    """,
                    (full_name, uname, now, 1 if is_bot else 0, user_id),
                )
            else:
                self.execute(
                    """
                    UPDATE users
                    SET full_name=?, username=?, last_seen=?, is_bot=?
                    WHERE user_id=?
                    """,
                    (full_name, uname, now, 1 if is_bot else 0, user_id),
                )
        else:
            self.execute(
                """
                INSERT INTO users(user_id, full_name, username, first_seen, last_seen, messages_total, is_bot)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (user_id, full_name, uname, now, now, 1 if inc_message else 0, 1 if is_bot else 0),
            )

        if inc_message and chat_id is not None and not is_bot:
            dt = local_dt or utc_now()
            self.execute(
                """
                INSERT INTO message_events(chat_id, user_id, created_at, hour, day_key)
                VALUES (?, ?, ?, ?, ?)
                """,
                (chat_id, user_id, now, dt.hour, dt.strftime("%Y-%m-%d")),
            )

    def ensure_chat(self, chat_id: int, title: str = "", chat_type: str = "supergroup") -> sqlite3.Row:
        now = utc_iso()
        row = self.fetchone("SELECT * FROM chats WHERE chat_id=?", (chat_id,))
        if not row:
            self.execute(
                """
                INSERT INTO chats(
                    chat_id, title, chat_type, added_at, last_activity,
                    warn_limit, warn_action, warn_mute_minutes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    chat_id, title, chat_type, now, now,
                    DEFAULT_WARN_LIMIT, DEFAULT_WARN_ACTION, DEFAULT_WARN_MUTE_MINUTES,
                ),
            )
            row = self.fetchone("SELECT * FROM chats WHERE chat_id=?", (chat_id,))
        else:
            if title and title != row["title"]:
                self.execute(
                    "UPDATE chats SET title=?, chat_type=?, last_activity=? WHERE chat_id=?",
                    (title, chat_type, now, chat_id),
                )
            else:
                self.execute(
                    "UPDATE chats SET last_activity=? WHERE chat_id=?",
                    (now, chat_id),
                )
            row = self.fetchone("SELECT * FROM chats WHERE chat_id=?", (chat_id,))
        return row  # type: ignore[return-value]

    def find_user_by_username(self, username: str) -> sqlite3.Row | None:
        uname = username.lstrip("@").lower()
        return self.fetchone(
            "SELECT * FROM users WHERE LOWER(username)=? LIMIT 1",
            (uname,),
        )

    def get_user_display(self, user_id: int) -> str:
        row = self.fetchone("SELECT full_name, username FROM users WHERE user_id=?", (user_id,))
        if not row:
            return f"ID {user_id}"
        name = row["full_name"] or f"ID {user_id}"
        if row["username"]:
            return f"{name} (@{row['username']})"
        return name

    # ----------------------
    # Staff & Permissions
    # ----------------------

    def get_rank(self, user_id: int) -> int:
        if OWNER_ID and user_id == OWNER_ID:
            return 5
        row = self.fetchone("SELECT rank FROM staff WHERE user_id=?", (user_id,))
        return int(row["rank"]) if row else 0

    def is_allowed(self, user_id: int, action: str) -> bool:
        rank = self.get_rank(user_id)
        if rank == 5:
            return True
        if rank == 0:
            return False
        row = self.fetchone(
            "SELECT enabled FROM permissions WHERE rank=? AND action=?",
            (rank, action),
        )
        return bool(row["enabled"]) if row else False

    def list_staff_ids(self, min_rank: int = 1) -> list[int]:
        ids: set[int] = set()
        if OWNER_ID and 5 >= min_rank:
            ids.add(OWNER_ID)
        for row in self.fetchall("SELECT user_id FROM staff WHERE rank>=?", (min_rank,)):
            ids.add(int(row["user_id"]))
        return sorted(ids)

    # ----------------------
    # Moderation Logging
    # ----------------------

    def log_mod_action(
        self,
        chat_id: int,
        target_id: int,
        admin_id: int,
        action: str,
        reason: str = "",
        duration_min: int | None = None,
        local_dt: datetime | None = None,
    ) -> int:
        dt = local_dt or utc_now()
        cur = self.execute(
            """
            INSERT INTO mod_logs(chat_id, target_id, admin_id, action, duration_min, reason, created_at, day_key)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (chat_id, target_id, admin_id, action, duration_min, reason, utc_iso(), dt.strftime("%Y-%m-%d")),
        )
        return int(cur.lastrowid)

    # ----------------------
    # Duty Sessions
    # ----------------------

    def get_active_duty(self, user_id: int) -> sqlite3.Row | None:
        return self.fetchone(
            "SELECT * FROM duty_sessions WHERE user_id=? AND ended_at IS NULL ORDER BY id DESC LIMIT 1",
            (user_id,),
        )

    def get_all_active_duty(self) -> list[sqlite3.Row]:
        return self.fetchall(
            "SELECT * FROM duty_sessions WHERE ended_at IS NULL ORDER BY started_at ASC"
        )

    def start_duty(self, user_id: int) -> bool:
        if self.get_active_duty(user_id):
            return False
        self.execute(
            "INSERT INTO duty_sessions(user_id, started_at) VALUES (?, ?)",
            (user_id, utc_iso()),
        )
        return True

    def end_duty(self, user_id: int) -> int | None:
        row = self.get_active_duty(user_id)
        if not row:
            return None
        started = datetime.fromisoformat(row["started_at"])
        now = utc_now()
        minutes = max(1, int((now - started).total_seconds() // 60))
        self.execute(
            "UPDATE duty_sessions SET ended_at=?, duration_min=? WHERE id=?",
            (utc_iso(now), minutes, row["id"]),
        )
        return minutes

    # ----------------------
    # Farm helpers
    # ----------------------

    def ensure_farm(self, user_id: int) -> dict[str, Any]:
        row = self.fetchone("SELECT * FROM farm WHERE user_id=?", (user_id,))
        if not row:
            self.execute(
                "INSERT OR IGNORE INTO farm(user_id, plots_count) VALUES (?, ?)",
                (user_id, BASE_PLOTS),
            )
            row = self.fetchone("SELECT * FROM farm WHERE user_id=?", (user_id,))
        assert row is not None
        plots_count = int(row["plots_count"])
        for slot in range(1, plots_count + 1):
            self.execute(
                "INSERT OR IGNORE INTO farm_plots(user_id, slot) VALUES (?, ?)",
                (user_id, slot),
            )
        return {
            **dict(row),
            "seeds": json.loads(row["seeds_json"] or "{}"),
            "crops": json.loads(row["crops_json"] or "{}"),
        }

    def save_farm_inventory(self, user_id: int, seeds: dict[str, int], crops: dict[str, int]) -> None:
        clean_seeds = {k: int(v) for k, v in seeds.items() if int(v) > 0}
        clean_crops = {k: int(v) for k, v in crops.items() if int(v) > 0}
        self.execute(
            "UPDATE farm SET seeds_json=?, crops_json=? WHERE user_id=?",
            (json.dumps(clean_seeds, ensure_ascii=False), json.dumps(clean_crops, ensure_ascii=False), user_id),
        )

    def add_farm_reward(self, user_id: int, money: int = 0, xp: int = 0, won_game: bool = False, won_quiz: bool = False) -> tuple[int, bool]:
        data = self.ensure_farm(user_id)
        new_xp = int(data["xp"]) + xp
        old_level = int(data["level"])
        new_level = 1 + new_xp // 250
        leveled_up = new_level > old_level
        bonus = 100 * (new_level - old_level) if leveled_up else 0
        total_money_gain = max(0, money) + bonus
        self.execute(
            """
            UPDATE farm
            SET money = money + ?,
                xp = ?,
                level = ?,
                total_earned = total_earned + ?,
                games_won = games_won + ?,
                quiz_wins = quiz_wins + ?
            WHERE user_id = ?
            """,
            (
                money + bonus,
                new_xp,
                new_level,
                total_money_gain,
                1 if won_game else 0,
                1 if won_quiz else 0,
                user_id,
            ),
        )
        return new_level, leveled_up

    # ----------------------
    # Cleanup / Stats
    # ----------------------

    def get_user_message_counts(self, user_id: int, local_dt: datetime) -> tuple[int, int, int]:
        today_key = local_dt.strftime("%Y-%m-%d")
        week_keys = [(local_dt - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(7)]
        today = self.fetchone(
            "SELECT COUNT(*) AS c FROM message_events WHERE user_id=? AND day_key=?",
            (user_id, today_key),
        )["c"]
        placeholders = ",".join("?" * len(week_keys))
        week = self.fetchone(
            f"SELECT COUNT(*) AS c FROM message_events WHERE user_id=? AND day_key IN ({placeholders})",
            (user_id, *week_keys),
        )["c"]
        total_row = self.fetchone("SELECT messages_total FROM users WHERE user_id=?", (user_id,))
        total = int(total_row["messages_total"]) if total_row else 0
        return int(today), int(week), total


db = Database()
