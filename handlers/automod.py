"""Automoderation, anti-spam, message tracking, welcome messages, and chat settings."""

from __future__ import annotations

import re
import time
from collections import defaultdict, deque

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from config import BOT_NAME
from database import db, utc_iso
from handlers.moderation import apply_warn
from utils import esc, is_group_chat, local_now, send_log, track_update, user_link

_URL_RE = re.compile(r"(https?://\S+|www\.\S+|t\.me/\S+)", re.IGNORECASE)
_FLOOD_BUCKETS: dict[tuple[int, int], deque[float]] = defaultdict(deque)


def build_automod_view(chat_id: int) -> tuple[str, InlineKeyboardMarkup]:
    row = db.ensure_chat(chat_id)
    flags = [
        ("automod_flood", "🌊 Антифлуд"),
        ("automod_links", "🔗 Анти-ссылки"),
        ("automod_caps", "🔠 Анти-капс"),
        ("automod_words", "🤬 Фильтр слов"),
        ("welcome_enabled", "👋 Приветствие"),
        ("fun_enabled", "🎮 Ферма и игры"),
    ]
    words_count = db.fetchone("SELECT COUNT(*) AS c FROM banned_words WHERE chat_id=?", (chat_id,))["c"]
    text = (
        f"🤖 <b>{esc(BOT_NAME)} — НАСТРОЙКИ ЧАТА И АВТОМОДА</b>\n"
        f"Чат: <b>{esc(row['title'] or chat_id)}</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"• Антифлуд: <b>{row['flood_max_msgs']} сообщ. / {row['flood_window_sec']} сек</b>\n"
        f"• Лимит варнов: <b>{row['warn_limit']}</b> → действие: <b>{row['warn_action']}</b>\n"
        f"• Запрещённых слов: <b>{words_count}</b> (/addword /delword /words)\n"
        f"• Приветствие: <i>{esc(row['welcome_text'][:80])}</i>"
    )
    rows = []
    for i in range(0, len(flags), 2):
        btn_row = []
        for col, label in flags[i : i + 2]:
            icon = "✅" if row[col] else "❌"
            btn_row.append(InlineKeyboardButton(f"{icon} {label}", callback_data=f"am:{col}:{chat_id}"))
        rows.append(btn_row)
    rows.append([InlineKeyboardButton("◀️ В админ-панель", callback_data="pnl:home")])
    return text, InlineKeyboardMarkup(rows)


async def automod_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not db.is_allowed(update.effective_user.id, "automod"):
        return await update.message.reply_text("⛔ Нет права управлять автомодерацией.")
    if not is_group_chat(update):
        chats = db.fetchall("SELECT chat_id, title FROM chats ORDER BY last_activity DESC LIMIT 10")
        if not chats:
            return await update.message.reply_text("Бот ещё не добавлен ни в одну группу.")
        kb = [
            [InlineKeyboardButton(f"💬 {c['title'] or c['chat_id']}", callback_data=f"am:open:{c['chat_id']}")]
            for c in chats
        ]
        return await update.message.reply_text(
            "Выбери чат для настройки автомодерации:",
            reply_markup=InlineKeyboardMarkup(kb),
        )
    text, markup = build_automod_view(update.effective_chat.id)
    await update.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)


async def addword_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not db.is_allowed(update.effective_user.id, "automod"):
        return await update.message.reply_text("⛔ Нет права.")
    if not is_group_chat(update):
        return await update.message.reply_text("Выполни команду внутри нужной группы.")
    word = " ".join(context.args or []).strip().lower()
    if not word:
        return await update.message.reply_text("Использование: <code>/addword слово</code>", parse_mode=ParseMode.HTML)
    db.execute(
        "INSERT OR IGNORE INTO banned_words(chat_id, word, added_by, created_at) VALUES (?, ?, ?, ?)",
        (update.effective_chat.id, word[:60], update.effective_user.id, utc_iso()),
    )
    await update.message.reply_text(f"✅ Слово <code>{esc(word)}</code> добавлено в фильтр.", parse_mode=ParseMode.HTML)


async def delword_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not db.is_allowed(update.effective_user.id, "automod"):
        return await update.message.reply_text("⛔ Нет права.")
    if not is_group_chat(update):
        return await update.message.reply_text("Выполни команду внутри нужной группы.")
    word = " ".join(context.args or []).strip().lower()
    if not word:
        return await update.message.reply_text("Использование: <code>/delword слово</code>", parse_mode=ParseMode.HTML)
    db.execute("DELETE FROM banned_words WHERE chat_id=? AND word=?", (update.effective_chat.id, word))
    await update.message.reply_text(f"✅ Слово <code>{esc(word)}</code> удалено из фильтра.", parse_mode=ParseMode.HTML)


async def words_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not db.is_allowed(update.effective_user.id, "automod"):
        return await update.message.reply_text("⛔ Нет права.")
    if not is_group_chat(update):
        return await update.message.reply_text("Выполни команду внутри нужной группы.")
    rows = db.fetchall("SELECT word FROM banned_words WHERE chat_id=? ORDER BY word", (update.effective_chat.id,))
    if not rows:
        return await update.message.reply_text("Список запрещённых слов пуст.")
    await update.message.reply_text(
        "🤬 <b>Запрещённые слова:</b>\n" + ", ".join(f"<code>{esc(r['word'])}</code>" for r in rows),
        parse_mode=ParseMode.HTML,
    )


async def setwarnlimit_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not db.is_allowed(update.effective_user.id, "automod"):
        return await update.message.reply_text("⛔ Нет права.")
    if not is_group_chat(update):
        return await update.message.reply_text("Выполни команду внутри нужной группы.")
    try:
        limit = int(context.args[0])
        if not 1 <= limit <= 10:
            raise ValueError
    except (ValueError, IndexError):
        return await update.message.reply_text("Укажи число от 1 до 10: <code>/setwarnlimit 3</code>", parse_mode=ParseMode.HTML)
    db.ensure_chat(update.effective_chat.id, update.effective_chat.title or "")
    db.execute("UPDATE chats SET warn_limit=? WHERE chat_id=?", (limit, update.effective_chat.id))
    await update.message.reply_text(f"✅ Лимит варнов установлен: <b>{limit}</b>", parse_mode=ParseMode.HTML)


async def warnaction_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not db.is_allowed(update.effective_user.id, "automod"):
        return await update.message.reply_text("⛔ Нет права.")
    if not is_group_chat(update):
        return await update.message.reply_text("Выполни команду внутри нужной группы.")
    action = (context.args[0].lower() if context.args else "")
    if action not in ("mute", "kick", "ban"):
        return await update.message.reply_text("Использование: <code>/warnaction mute|kick|ban</code>", parse_mode=ParseMode.HTML)
    db.ensure_chat(update.effective_chat.id, update.effective_chat.title or "")
    db.execute("UPDATE chats SET warn_action=? WHERE chat_id=?", (action, update.effective_chat.id))
    await update.message.reply_text(f"✅ Авто-наказание за лимит варнов: <b>{action}</b>", parse_mode=ParseMode.HTML)


async def setwelcome_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not db.is_allowed(update.effective_user.id, "automod"):
        return await update.message.reply_text("⛔ Нет права.")
    if not is_group_chat(update):
        return await update.message.reply_text("Выполни команду внутри нужной группы.")
    raw = update.message.text.partition(" ")[2].strip()
    if not raw:
        return await update.message.reply_text(
            "Использование: <code>/setwelcome Добро пожаловать, {name}!</code>\n(Можно использовать {name})",
            parse_mode=ParseMode.HTML,
        )
    db.ensure_chat(update.effective_chat.id, update.effective_chat.title or "")
    db.execute(
        "UPDATE chats SET welcome_enabled=1, welcome_text=? WHERE chat_id=?",
        (raw[:500], update.effective_chat.id),
    )
    await update.message.reply_text("✅ Приветствие обновлено и включено!")


async def on_new_members(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not is_group_chat(update):
        return
    chat = db.ensure_chat(update.effective_chat.id, update.effective_chat.title or "")
    now_local = local_now()
    for member in update.message.new_chat_members:
        db.touch_user(member.id, member.full_name, member.username, is_bot=bool(member.is_bot), local_dt=now_local)
        if member.is_bot or not chat["welcome_enabled"]:
            continue
        rendered = str(chat["welcome_text"]).replace("{name}", user_link(member.id, member.full_name))
        try:
            await update.message.reply_text(rendered, parse_mode=ParseMode.HTML)
        except Exception:
            pass


def check_violation(chat_row, user_id: int, text: str, now_ts: float | None = None) -> str | None:
    """Pure helper returning violation reason or None (easy to unit-test)."""
    if not text:
        return None
    chat_id = int(chat_row["chat_id"])

    # Flood protection
    if chat_row["automod_flood"]:
        ts = now_ts if now_ts is not None else time.monotonic()
        window = int(chat_row["flood_window_sec"])
        limit = int(chat_row["flood_max_msgs"])
        dq = _FLOOD_BUCKETS[(chat_id, user_id)]
        dq.append(ts)
        while dq and ts - dq[0] > window:
            dq.popleft()
        if len(dq) > limit:
            dq.clear()
            return f"Флуд (>{limit} сообщ. за {window} сек)"

    # Anti-links
    if chat_row["automod_links"] and _URL_RE.search(text):
        return "Запрещённая ссылка"

    # Anti-caps
    if chat_row["automod_caps"]:
        letters = [ch for ch in text if ch.isalpha()]
        if len(letters) >= 10:
            upper_ratio = sum(1 for ch in letters if ch.isupper()) / len(letters)
            if upper_ratio > 0.75:
                return "Чрезмерный CAPS LOCK"

    # Banned words
    if chat_row["automod_words"]:
        low = text.lower()
        for r in db.fetchall("SELECT word FROM banned_words WHERE chat_id=?", (chat_id,)):
            w = r["word"]
            if w and w in low:
                return f"Запрещённое слово ({w})"

    return None


async def on_chat_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Track every message for analytics charts and enforce automod rules for non-staff."""
    msg = update.message
    user = update.effective_user
    chat = update.effective_chat
    if not msg or not user or not chat:
        return

    now_local = local_now()
    if chat.type in ("group", "supergroup"):
        chat_row = db.ensure_chat(chat.id, chat.title or "", chat.type)
        db.touch_user(
            user.id,
            user.full_name or str(user.id),
            user.username,
            is_bot=bool(user.is_bot),
            inc_message=True,
            chat_id=chat.id,
            local_dt=now_local,
        )
        if not user.is_bot:
            from handlers.iris import handle_iris_command
            if await handle_iris_command(update, context):
                return
        if user.is_bot or db.get_rank(user.id) >= 1:
            return
        text = (msg.text or msg.caption or "").strip()
        violation = check_violation(chat_row, user.id, text)
        if violation:
            try:
                await msg.delete()
            except Exception:
                pass
            db.log_mod_action(chat.id, user.id, 0, "automod", reason=violation, local_dt=now_local)
            await send_log(
                context,
                f"🤖 <b>АВТОМОД</b>\n👤 Нарушитель: {user_link(user.id, user.full_name)}\n"
                f"💬 Чат: {esc(chat.title)}\n⚠️ Причина: {esc(violation)}",
            )
            try:
                note = await apply_warn(context, chat.id, 0, user.id, user.full_name, f"[Автомод] {violation}")
                await context.bot.send_message(chat.id, note, parse_mode=ParseMode.HTML)
            except Exception:
                pass
    else:
        db.touch_user(user.id, user.full_name or str(user.id), user.username, is_bot=bool(user.is_bot), local_dt=now_local)
        if not user.is_bot:
            from handlers.iris import handle_iris_command
            await handle_iris_command(update, context)
