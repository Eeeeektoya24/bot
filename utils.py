"""Shared helpers: formatting, permissions, time parsing, target resolution, logging."""

from __future__ import annotations

import html
import re
from datetime import datetime, timedelta, timezone

from telegram import ChatPermissions, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from config import BOT_NAME, DAY_ALIASES, DEFAULT_WARN_LIMIT, RANK_EMOJIS, RANKS, TZ
from database import db, utc_now


def local_now() -> datetime:
    return utc_now().astimezone(TZ)


def esc(text: object) -> str:
    return html.escape(str(text if text is not None else ""))


def user_link(user_id: int, name: str | None = None) -> str:
    label = name
    if not label:
        row = db.fetchone("SELECT full_name FROM users WHERE user_id=?", (user_id,))
        label = row["full_name"] if row and row["full_name"] else f"ID {user_id}"
    return f'<a href="tg://user?id={user_id}">{esc(label)}</a>'


def rank_badge(rank: int) -> str:
    return f"{RANK_EMOJIS.get(rank, '👤')} {RANKS.get(rank, 'Участник')}"


def format_duration_min(minutes: int) -> str:
    if minutes < 60:
        return f"{minutes} мин"
    hours, rem_m = divmod(minutes, 60)
    if hours < 24:
        return f"{hours} ч {rem_m} мин" if rem_m else f"{hours} ч"
    days, rem_h = divmod(hours, 24)
    parts = [f"{days} д"]
    if rem_h:
        parts.append(f"{rem_h} ч")
    if rem_m and days < 3:
        parts.append(f"{rem_m} мин")
    return " ".join(parts)


def format_seconds(seconds: int) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds} сек"
    m, s = divmod(seconds, 60)
    if m < 60:
        return f"{m} мин {s} сек" if s and m < 5 else f"{m} мин"
    h, m = divmod(m, 60)
    return f"{h} ч {m} мин" if m else f"{h} ч"


def format_local_dt(iso_str: str | None) -> str:
    if not iso_str:
        return "—"
    try:
        dt = datetime.fromisoformat(iso_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(TZ).strftime("%d.%m.%Y %H:%M")
    except Exception:
        return iso_str


_DUR_RE = re.compile(r"^(\d+)(m|мин|h|ч|d|д|w|н)?$", re.IGNORECASE)


def parse_duration_minutes(token: str) -> int | None:
    """Parse durations like '30', '30m', '2h', '1d', '1w', '2ч', '3д'."""
    m = _DUR_RE.match(token.strip())
    if not m:
        return None
    val = int(m.group(1))
    unit = (m.group(2) or "m").lower()
    if unit in ("m", "мин"):
        mins = val
    elif unit in ("h", "ч"):
        mins = val * 60
    elif unit in ("d", "д"):
        mins = val * 1440
    elif unit in ("w", "н"):
        mins = val * 10080
    else:
        return None
    if 1 <= mins <= 525600:
        return mins
    return None


def parse_time_hhmm(value: str) -> int | None:
    """Convert 'HH:MM' into minutes since midnight (0..1439)."""
    m = re.match(r"^(\d{1,2}):(\d{2})$", value.strip())
    if not m:
        return None
    h, mn = int(m.group(1)), int(m.group(2))
    if not (0 <= h <= 23 and 0 <= mn <= 59):
        return None
    return h * 60 + mn


def format_hhmm(minutes_from_midnight: int) -> str:
    minutes_from_midnight %= 1440
    return f"{minutes_from_midnight // 60:02d}:{minutes_from_midnight % 60:02d}"


def parse_day(token: str) -> list[int] | None:
    low = token.strip().lower()
    if low in ("ежедневно", "каждый", "все", "all", "daily"):
        return [0, 1, 2, 3, 4, 5, 6]
    if low in ("будни", "weekdays"):
        return [0, 1, 2, 3, 4]
    if low in ("выходные", "weekend"):
        return [5, 6]
    if "-" in low:
        parts = low.split("-", 1)
        if parts[0] in DAY_ALIASES and parts[1] in DAY_ALIASES:
            a, b = DAY_ALIASES[parts[0]], DAY_ALIASES[parts[1]]
            if a <= b:
                return list(range(a, b + 1))
            return list(range(a, 7)) + list(range(0, b + 1))
    if "," in low:
        days: list[int] = []
        for p in low.split(","):
            if p.strip() not in DAY_ALIASES:
                return None
            d = DAY_ALIASES[p.strip()]
            if d not in days:
                days.append(d)
        return days
    if low in DAY_ALIASES:
        return [DAY_ALIASES[low]]
    return None


def track_update(update: Update) -> None:
    """Persist user and chat metadata from any incoming update."""
    now_local = local_now()
    user = update.effective_user
    chat = update.effective_chat
    if chat and chat.type in ("group", "supergroup"):
        db.ensure_chat(chat.id, chat.title or "", chat.type)
    if user:
        db.touch_user(
            user.id,
            user.full_name or str(user.id),
            user.username,
            is_bot=bool(user.is_bot),
            inc_message=False,
            local_dt=now_local,
        )
    if update.message and update.message.reply_to_message and update.message.reply_to_message.from_user:
        ruser = update.message.reply_to_message.from_user
        db.touch_user(
            ruser.id,
            ruser.full_name or str(ruser.id),
            ruser.username,
            is_bot=bool(ruser.is_bot),
            inc_message=False,
            local_dt=now_local,
        )


def resolve_target(update: Update, args: list[str]) -> tuple[int | None, str, list[str]]:
    """
    Resolve target user from reply or first argument (numeric ID or @username).
    Returns: (target_id, display_name, remaining_args)
    """
    msg = update.message
    if msg and msg.reply_to_message and msg.reply_to_message.from_user:
        u = msg.reply_to_message.from_user
        return u.id, u.full_name or f"ID {u.id}", list(args)

    if args:
        first = args[0].strip()
        if first.lstrip("-").isdigit():
            uid = int(first)
            row = db.fetchone("SELECT full_name FROM users WHERE user_id=?", (uid,))
            name = row["full_name"] if row and row["full_name"] else f"ID {uid}"
            return uid, name, list(args[1:])
        if first.startswith("@") and len(first) > 1:
            row = db.find_user_by_username(first)
            if row:
                return int(row["user_id"]), row["full_name"] or first, list(args[1:])

    return None, "", list(args)


def muted_permissions() -> ChatPermissions:
    return ChatPermissions(
        can_send_messages=False,
        can_send_audios=False,
        can_send_documents=False,
        can_send_photos=False,
        can_send_videos=False,
        can_send_video_notes=False,
        can_send_voice_notes=False,
        can_send_polls=False,
        can_send_other_messages=False,
        can_add_web_page_previews=False,
    )


def full_permissions() -> ChatPermissions:
    return ChatPermissions(
        can_send_messages=True,
        can_send_audios=True,
        can_send_documents=True,
        can_send_photos=True,
        can_send_videos=True,
        can_send_video_notes=True,
        can_send_voice_notes=True,
        can_send_polls=True,
        can_send_other_messages=True,
        can_add_web_page_previews=True,
    )


def is_group_chat(update: Update) -> bool:
    return bool(update.effective_chat and update.effective_chat.type in ("group", "supergroup"))


async def send_log(context: ContextTypes.DEFAULT_TYPE, text: str, reply_markup: InlineKeyboardMarkup | None = None) -> None:
    """Send a moderation/audit log message to log_chat (or staff_chat fallback)."""
    chat_id = db.get_setting("log_chat") or db.get_setting("staff_chat")
    if not chat_id:
        return
    try:
        await context.bot.send_message(
            int(chat_id),
            text,
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
            reply_markup=reply_markup,
        )
    except Exception:
        pass


async def try_dm(
    context: ContextTypes.DEFAULT_TYPE,
    user_id: int,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> bool:
    try:
        await context.bot.send_message(
            user_id,
            text,
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
            reply_markup=reply_markup,
        )
        return True
    except Exception:
        return False


async def dm_open_bot_markup(context: ContextTypes.DEFAULT_TYPE, start_param: str = "start") -> InlineKeyboardMarkup | None:
    try:
        me = context.bot
        username = me.username
        if not username:
            info = await me.get_me()
            username = info.username
        if username:
            return InlineKeyboardMarkup(
                [[InlineKeyboardButton(f"📩 Открыть {BOT_NAME}", url=f"https://t.me/{username}?start={start_param}")]]
            )
    except Exception:
        pass
    return None


def scheduled_staff_now(dt: datetime | None = None) -> list[dict]:
    """Return shifts covering the given local datetime."""
    now = dt or local_now()
    day = now.weekday()
    cur_min = now.hour * 60 + now.minute
    prev_day = (day - 1) % 7
    rows = db.fetchall(
        """
        SELECT * FROM shifts
        WHERE (day_of_week=? AND start_min<=end_min AND start_min<=? AND ?<end_min)
           OR (day_of_week=? AND start_min>end_min AND start_min<=?)
           OR (day_of_week=? AND start_min>end_min AND ?<end_min)
        ORDER BY start_min ASC
        """,
        (day, cur_min, cur_min, day, cur_min, prev_day, cur_min),
    )
    return [dict(r) for r in rows]


def build_info_card(target_id: int, chat_id: int = 0) -> str:
    """Build a rich HTML dossier card for /info (sent to admin DM)."""
    user_row = db.fetchone("SELECT * FROM users WHERE user_id=?", (target_id,))
    full_name = user_row["full_name"] if user_row and user_row["full_name"] else f"ID {target_id}"
    username = f"@{user_row['username']}" if user_row and user_row["username"] else "нет"
    rank = db.get_rank(target_id)
    now_local = local_now()
    msg_today, msg_week, msg_total = db.get_user_message_counts(target_id, now_local)
    last_seen = format_local_dt(user_row["last_seen"]) if user_row else "неизвестно"
    first_seen = format_local_dt(user_row["first_seen"]) if user_row else "неизвестно"

    warn_limit = DEFAULT_WARN_LIMIT
    if chat_id:
        crow = db.fetchone("SELECT warn_limit FROM chats WHERE chat_id=?", (chat_id,))
        if crow:
            warn_limit = int(crow["warn_limit"])

    active_warns = db.fetchall(
        "SELECT reason, admin_id, created_at FROM warnings WHERE user_id=? AND active=1 ORDER BY id DESC",
        (target_id,),
    )
    total_warns = db.fetchone("SELECT COUNT(*) AS c FROM warnings WHERE user_id=?", (target_id,))["c"]
    mod_counts = {
        r["action"]: int(r["c"])
        for r in db.fetchall(
            "SELECT action, COUNT(*) AS c FROM mod_logs WHERE target_id=? GROUP BY action",
            (target_id,),
        )
    }
    notes = db.fetchall(
        "SELECT text, author_id, created_at FROM user_notes WHERE user_id=? ORDER BY id DESC LIMIT 3",
        (target_id,),
    )
    farm_row = db.fetchone("SELECT money, level, xp, plots_count FROM farm WHERE user_id=?", (target_id,))

    lines = [
        f"🛡 <b>{esc(BOT_NAME)} — ДОСЬЕ</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        f"👤 <b>Имя:</b> {user_link(target_id, full_name)}",
        f"🔖 <b>Username:</b> {esc(username)}",
        f"🆔 <b>ID:</b> <code>{target_id}</code>",
        f"🎖 <b>Роль:</b> {rank_badge(rank)}",
        f"🕒 <b>Был(а) активен:</b> {esc(last_seen)}",
        f"📅 <b>В базе с:</b> {esc(first_seen)}",
        "",
        "💬 <b>Активность:</b>",
        f"• Сегодня: <b>{msg_today}</b> | 7 дн: <b>{msg_week}</b> | Всего: <b>{msg_total}</b>",
        "",
        "⚖️ <b>Наказания:</b>",
        f"• Активные варны: <b>{len(active_warns)}/{warn_limit}</b> (всего: {total_warns})",
        (
            f"• Мутов: <b>{mod_counts.get('mute', 0)}</b> | "
            f"Банов: <b>{mod_counts.get('ban', 0)}</b> | "
            f"Киков: <b>{mod_counts.get('kick', 0)}</b>"
        ),
    ]

    if active_warns:
        lines.append("• <i>Последние варны:</i>")
        for w in active_warns[:3]:
            lines.append(
                f"  – {esc(w['reason'][:60])} ({format_local_dt(w['created_at'])})"
            )

    if rank >= 1:
        active_duty = db.get_active_duty(target_id)
        staff_actions = db.fetchone(
            "SELECT COUNT(*) AS c FROM mod_logs WHERE admin_id=?", (target_id,)
        )["c"]
        closed_tickets = db.fetchone(
            "SELECT COUNT(*) AS c FROM tickets WHERE replied_by=? OR claimed_by=?",
            (target_id, target_id),
        )["c"]
        duty_min = db.fetchone(
            "SELECT COALESCE(SUM(duration_min), 0) AS s FROM duty_sessions WHERE user_id=?",
            (target_id,),
        )["s"]
        lines.extend([
            "",
            "👮 <b>Статистика сотрудника:</b>",
            f"• Смена: {'🟢 На дежурстве' if active_duty else '⚪ Не на смене'}",
            f"• Наиграно смен: <b>{format_duration_min(int(duty_min))}</b>",
            f"• Мод. действий: <b>{staff_actions}</b> | Тикетов: <b>{closed_tickets}</b>",
        ])

    if farm_row:
        lines.extend([
            "",
            f"🌱 <b>Ферма:</b> Ур. <b>{farm_row['level']}</b> | 💰 <b>{farm_row['money']}</b> | Грядок: {farm_row['plots_count']}",
        ])

    if notes:
        lines.append("")
        lines.append("📝 <b>Заметки админов:</b>")
        for n in notes:
            lines.append(f"• {esc(n['text'][:80])} <i>({format_local_dt(n['created_at'])})</i>")

    return "\n".join(lines)


def build_info_markup(actor_id: int, target_id: int, chat_id: int = 0) -> InlineKeyboardMarkup:
    """Build inline action buttons attached to DM /info card."""
    rows: list[list[InlineKeyboardButton]] = []
    cid = chat_id or 0
    if db.is_allowed(actor_id, "punish"):
        rows.append([
            InlineKeyboardButton("⚠️ Варн", callback_data=f"inf:warn:{target_id}:{cid}"),
            InlineKeyboardButton("♻️ -Варн", callback_data=f"inf:unwarn:{target_id}:{cid}"),
        ])
        if cid:
            rows.append([
                InlineKeyboardButton("🔇 Мут 1ч", callback_data=f"inf:mute60:{target_id}:{cid}"),
                InlineKeyboardButton("🔇 Мут 24ч", callback_data=f"inf:mute1440:{target_id}:{cid}"),
            ])
            rows.append([
                InlineKeyboardButton("🔊 Анмут", callback_data=f"inf:unmute:{target_id}:{cid}"),
                InlineKeyboardButton("🚫 Бан", callback_data=f"inf:ban:{target_id}:{cid}"),
            ])
    rows.append([
        InlineKeyboardButton("📋 История", callback_data=f"inf:hist:{target_id}:{cid}"),
        InlineKeyboardButton("📊 График", callback_data=f"inf:graph:{target_id}:{cid}"),
    ])
    rows.append([
        InlineKeyboardButton("🔄 Обновить", callback_data=f"inf:ref:{target_id}:{cid}"),
    ])
    return InlineKeyboardMarkup(rows)


def until_utc(minutes: int) -> datetime:
    return utc_now() + timedelta(minutes=minutes)
