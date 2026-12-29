"""Analytics commands and PNG chart launcher (/graph, /stats, /top, /chatinfo, /myreport)."""

from __future__ import annotations

from datetime import timedelta

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from charts import (
    render_activity_chart,
    render_economy_chart,
    render_moderation_chart,
    render_schedule_chart,
    render_staff_kpi_chart,
)
from config import BOT_NAME
from database import db
from utils import esc, format_duration_min, is_group_chat, local_now, track_update, user_link


def graphs_menu_markup(chat_id: int = 0) -> InlineKeyboardMarkup:
    cid = chat_id or 0
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📈 Активность 7д", callback_data=f"grp:activity:7:{cid}"),
            InlineKeyboardButton("📈 Активность 30д", callback_data=f"grp:activity:30:{cid}"),
        ],
        [
            InlineKeyboardButton("⚖️ Модерация 14д", callback_data=f"grp:mods:14:{cid}"),
            InlineKeyboardButton("👮 KPI персонала", callback_data="grp:staff"),
        ],
        [
            InlineKeyboardButton("📅 График смен", callback_data="grp:schedule"),
            InlineKeyboardButton("💰 Экономика фермы", callback_data="grp:economy"),
        ],
        [InlineKeyboardButton("◀️ В админ-панель", callback_data="pnl:home")],
    ])


async def send_chart_by_kind(
    target_message,
    kind: str,
    days: int = 14,
    chat_id: int | None = None,
    user_id: int | None = None,
) -> None:
    if kind in ("activity", "act", "активность"):
        buf = render_activity_chart(days=days, chat_id=chat_id, user_id=user_id)
        caption = f"📈 Активность за {days} дн."
    elif kind in ("mods", "mod", "moderation", "модерация", "наказания"):
        buf = render_moderation_chart(days=days, chat_id=chat_id)
        caption = f"⚖️ Статистика модерации за {days} дн."
    elif kind in ("staff", "kpi", "персонал", "админы"):
        buf = render_staff_kpi_chart()
        caption = "👮 KPI персонала (мод. действия, тикеты, часы смен)"
    elif kind in ("schedule", "shift", "смены", "дежурства", "график"):
        buf = render_schedule_chart()
        caption = "📅 Тепловая карта покрытия смен"
    elif kind in ("economy", "eco", "farm", "ферма", "экономика"):
        buf = render_economy_chart()
        caption = "💰 Экономика фермы (топ игроков)"
    else:
        buf = render_activity_chart(days=days, chat_id=chat_id, user_id=user_id)
        caption = f"📈 Активность за {days} дн."
    await target_message.reply_photo(photo=buf, caption=f"{BOT_NAME} • {caption}")


async def graph_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not db.is_allowed(update.effective_user.id, "stats") and db.get_rank(update.effective_user.id) < 1:
        # Allow basic users only economy/schedule preview; full stats for staff
        if not (context.args and context.args[0].lower() in ("economy", "farm", "schedule")):
            return await update.message.reply_text("⛔ Графики аналитики доступны персоналу.")

    chat_id = update.effective_chat.id if is_group_chat(update) else None
    if not context.args:
        return await update.message.reply_text(
            f"📊 <b>{esc(BOT_NAME)} — ВИЗУАЛЬНЫЕ ГРАФИКИ (PNG)</b>\nВыбери нужный отчёт:",
            parse_mode=ParseMode.HTML,
            reply_markup=graphs_menu_markup(chat_id or 0),
        )
    kind = context.args[0].lower()
    days = 14
    if len(context.args) >= 2 and context.args[1].isdigit():
        days = max(3, min(int(context.args[1]), 60))
    await send_chart_by_kind(update.message, kind, days=days, chat_id=chat_id)


async def stats_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not db.is_allowed(update.effective_user.id, "stats"):
        return await update.message.reply_text("⛔ Нет права смотреть статистику.")
    days = 7
    if context.args and context.args[0].isdigit():
        days = max(1, min(int(context.args[0]), 60))
    now = local_now()
    since_day = (now - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    chat_id = update.effective_chat.id if is_group_chat(update) else None

    if chat_id:
        msgs = db.fetchone(
            "SELECT COUNT(*) AS c FROM message_events WHERE chat_id=? AND day_key>=?",
            (chat_id, since_day),
        )["c"]
        mods = db.fetchone(
            "SELECT COUNT(*) AS c FROM mod_logs WHERE chat_id=? AND day_key>=?",
            (chat_id, since_day),
        )["c"]
        scope = "текущий чат"
    else:
        msgs = db.fetchone("SELECT COUNT(*) AS c FROM message_events WHERE day_key>=?", (since_day,))["c"]
        mods = db.fetchone("SELECT COUNT(*) AS c FROM mod_logs WHERE day_key>=?", (since_day,))["c"]
        scope = "все чаты"

    warns = db.fetchone("SELECT COUNT(*) AS c FROM mod_logs WHERE action='warn' AND day_key>=?", (since_day,))["c"]
    mutes = db.fetchone("SELECT COUNT(*) AS c FROM mod_logs WHERE action='mute' AND day_key>=?", (since_day,))["c"]
    bans = db.fetchone("SELECT COUNT(*) AS c FROM mod_logs WHERE action='ban' AND day_key>=?", (since_day,))["c"]
    automods = db.fetchone("SELECT COUNT(*) AS c FROM mod_logs WHERE action='automod' AND day_key>=?", (since_day,))["c"]
    open_t = db.fetchone("SELECT COUNT(*) AS c FROM tickets WHERE status IN ('open','claimed')")["c"]
    users = db.fetchone("SELECT COUNT(*) AS c FROM users WHERE is_bot=0")["c"]

    text = (
        f"📊 <b>{esc(BOT_NAME)} — СТАТИСТИКА ({days} дн., {scope})</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"👥 Пользователей в базе: <b>{users}</b>\n"
        f"💬 Сообщений: <b>{msgs}</b>\n"
        f"⚖️ Мод. действий: <b>{mods}</b>\n"
        f"  • Варны: {warns} | Муты: {mutes} | Баны: {bans} | Автомод: {automods}\n"
        f"📨 Открытых тикетов: <b>{open_t}</b>"
    )
    await update.message.reply_text(
        text,
        parse_mode=ParseMode.HTML,
        reply_markup=graphs_menu_markup(chat_id or 0),
    )


async def top_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    chat_id = update.effective_chat.id if is_group_chat(update) else None
    since_day = (local_now() - timedelta(days=6)).strftime("%Y-%m-%d")
    if chat_id:
        rows = db.fetchall(
            """
            SELECT user_id, COUNT(*) AS c
            FROM message_events
            WHERE chat_id=? AND day_key>=?
            GROUP BY user_id ORDER BY c DESC LIMIT 10
            """,
            (chat_id, since_day),
        )
    else:
        rows = db.fetchall(
            """
            SELECT user_id, COUNT(*) AS c
            FROM message_events
            WHERE day_key>=?
            GROUP BY user_id ORDER BY c DESC LIMIT 10
            """,
            (since_day,),
        )
    if not rows:
        return await update.message.reply_text("За последние 7 дней сообщений пока нет.")
    medals = ["🥇", "🥈", "🥉"]
    lines = ["🏆 <b>ТОП АКТИВНЫХ ЗА 7 ДНЕЙ</b>"]
    for i, r in enumerate(rows):
        prefix = medals[i] if i < 3 else f"{i + 1}."
        lines.append(f"{prefix} {user_link(r['user_id'])} — <b>{r['c']}</b> сообщ.")
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


async def chatinfo_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not is_group_chat(update):
        return await update.message.reply_text("Команда работает в группах.")
    chat = update.effective_chat
    row = db.ensure_chat(chat.id, chat.title or "", chat.type)
    members = "?"
    try:
        members = str(await context.bot.get_chat_member_count(chat.id))
    except Exception:
        pass
    msgs_today = db.fetchone(
        "SELECT COUNT(*) AS c FROM message_events WHERE chat_id=? AND day_key=?",
        (chat.id, local_now().strftime("%Y-%m-%d")),
    )["c"]
    await update.message.reply_text(
        f"💬 <b>ИНФО О ЧАТЕ</b>\n"
        f"Название: <b>{esc(chat.title)}</b>\n"
        f"ID: <code>{chat.id}</code>\n"
        f"Участников: <b>{members}</b>\n"
        f"Сообщений сегодня: <b>{msgs_today}</b>\n"
        f"Лимит варнов: <b>{row['warn_limit']}</b> → {row['warn_action']}\n"
        f"Антифлуд: {'✅' if row['automod_flood'] else '❌'} | "
        f"Ссылки: {'✅' if row['automod_links'] else '❌'} | "
        f"Капс: {'✅' if row['automod_caps'] else '❌'} | "
        f"Слова: {'✅' if row['automod_words'] else '❌'}",
        parse_mode=ParseMode.HTML,
    )


async def myreport_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Personal staff/user report with quick KPI."""
    track_update(update)
    uid = update.effective_user.id
    today, week, total = db.get_user_message_counts(uid, local_now())
    warns = db.fetchone("SELECT COUNT(*) AS c FROM warnings WHERE user_id=? AND active=1", (uid,))["c"]
    lines = [
        f"📑 <b>ЛИЧНЫЙ ОТЧЁТ — {user_link(uid)}</b>",
        f"💬 Сообщения: сегодня <b>{today}</b> | 7 дн <b>{week}</b> | всего <b>{total}</b>",
        f"⚠️ Активные варны: <b>{warns}</b>",
    ]
    if db.get_rank(uid) >= 1:
        acts = db.fetchone("SELECT COUNT(*) AS c FROM mod_logs WHERE admin_id=?", (uid,))["c"]
        tkt = db.fetchone(
            "SELECT COUNT(*) AS c FROM tickets WHERE replied_by=? OR claimed_by=?", (uid, uid)
        )["c"]
        duty = db.fetchone(
            "SELECT COALESCE(SUM(duration_min), 0) AS s FROM duty_sessions WHERE user_id=?", (uid,)
        )["s"]
        lines.extend([
            "",
            f"👮 Мод. действий: <b>{acts}</b>",
            f"📨 Тикетов: <b>{tkt}</b>",
            f"⏱ Часов на сменах: <b>{format_duration_min(int(duty))}</b>",
        ])
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)
