"""Duty schedule (график дежурств) and live check-in/out system for staff."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from charts import render_schedule_chart
from config import BOT_NAME, SHIFT_REMINDER_MINUTES, TIMEZONE_NAME, WEEKDAYS_FULL, WEEKDAYS_SHORT
from database import db, utc_iso
from utils import (
    esc,
    format_duration_min,
    format_hhmm,
    local_now,
    parse_day,
    parse_time_hhmm,
    resolve_target,
    scheduled_staff_now,
    send_log,
    track_update,
    try_dm,
    user_link,
)


def build_schedule_text() -> str:
    now = local_now()
    rows = db.fetchall("SELECT * FROM shifts ORDER BY day_of_week ASC, start_min ASC")
    lines = [
        f"📅 <b>{esc(BOT_NAME)} — ГРАФИК ДЕЖУРСТВ</b>",
        f"Часовой пояс: <code>{esc(TIMEZONE_NAME)}</code> | Сейчас: <b>{WEEKDAYS_SHORT[now.weekday()]} {now.strftime('%H:%M')}</b>",
        "━━━━━━━━━━━━━━━━━━━━",
    ]
    if not rows:
        lines.append("\n<i>Смены ещё не настроены.</i>")
        lines.append("Пример: <code>/addshift ID пн-пт 09:00 18:00 Модератор</code>")
        return "\n".join(lines)

    by_day: dict[int, list] = {d: [] for d in range(7)}
    for r in rows:
        by_day[int(r["day_of_week"]) % 7].append(r)

    for d in range(7):
        marker = " ◀️ <b>сегодня</b>" if d == now.weekday() else ""
        lines.append(f"\n<b>{WEEKDAYS_FULL[d]}</b>{marker}")
        if not by_day[d]:
            lines.append("  <i>— нет смен</i>")
            continue
        for s in by_day[d]:
            uid = int(s["user_id"])
            on_dot = "🟢" if db.get_active_duty(uid) else "▫️"
            lines.append(
                f"  {on_dot} <code>#{s['id']}</code> <b>{format_hhmm(s['start_min'])}–{format_hhmm(s['end_min'])}</b> "
                f"— {user_link(uid)} <i>({esc(s['role_note'])})</i>"
            )
    return "\n".join(lines)


def schedule_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🗺️ PNG-карта покрытия", callback_data="grp:schedule"),
            InlineKeyboardButton("🟢 Кто на смене", callback_data="sch:onduty"),
        ],
        [
            InlineKeyboardButton("🟢 Начать смену", callback_data="pnl:duty_on"),
            InlineKeyboardButton("🔴 Завершить", callback_data="pnl:duty_off"),
        ],
        [InlineKeyboardButton("◀️ В админ-панель", callback_data="pnl:home")],
    ])


async def schedule_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not update.message:
        return
    await update.message.reply_text(
        build_schedule_text(),
        parse_mode=ParseMode.HTML,
        reply_markup=schedule_markup(),
    )
    if context.args and context.args[0].lower() in ("png", "график", "карта", "graph"):
        buf = render_schedule_chart()
        await update.message.reply_photo(
            photo=buf,
            caption=f"🗺️ Покрытие смен ({TIMEZONE_NAME})",
        )


async def addshift(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    actor = update.effective_user.id
    if not db.is_allowed(actor, "schedule"):
        return await update.message.reply_text("⛔ Нет права управлять графиком смен.")

    args = list(context.args or [])
    if len(args) < 3:
        return await update.message.reply_text(
            "Использование:\n"
            "<code>/addshift ID/@user ДНИ СТАРТ КОНЕЦ [роль]</code>\n"
            "Примеры:\n"
            "<code>/addshift 123456789 пн-пт 09:00 18:00 Дневная</code>\n"
            "<code>/addshift @admin сб,вс 18:00 02:00 Ночная</code>\n"
            "Дни: пн..вс, пн-пт, будни, выходные, ежедневно",
            parse_mode=ParseMode.HTML,
        )

    # Support reply as well
    target_id, target_name, rem = resolve_target(update, args)
    if not target_id or len(rem) < 3:
        return await update.message.reply_text("Укажи пользователя, дни, время старта и конца (HH:MM).")

    days = parse_day(rem[0])
    start_min = parse_time_hhmm(rem[1])
    end_min = parse_time_hhmm(rem[2])
    if not days or start_min is None or end_min is None or start_min == end_min:
        return await update.message.reply_text(
            "Проверь формат дней и времени (например: <code>пн-пт 09:00 18:00</code>).",
            parse_mode=ParseMode.HTML,
        )

    role_note = " ".join(rem[3:]).strip()[:40] or "Дежурство"
    created_ids = []
    for d in days:
        cur = db.execute(
            """
            INSERT INTO shifts(user_id, day_of_week, start_min, end_min, role_note, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (target_id, d, start_min, end_min, role_note, actor, utc_iso()),
        )
        created_ids.append(f"#{cur.lastrowid}")

    days_str = ", ".join(WEEKDAYS_SHORT[d] for d in days)
    msg = (
        f"✅ Добавлены смены ({', '.join(created_ids)}) для {user_link(target_id, target_name)}\n"
        f"📅 Дни: <b>{days_str}</b> | ⏰ <b>{format_hhmm(start_min)}–{format_hhmm(end_min)}</b> ({TIMEZONE_NAME})\n"
        f"🏷 Роль: <i>{esc(role_note)}</i>"
    )
    await update.message.reply_text(msg, parse_mode=ParseMode.HTML)
    await try_dm(
        context,
        target_id,
        f"📅 Тебе добавлена смена в <b>{esc(BOT_NAME)}</b>:\n"
        f"Дни: <b>{days_str}</b> | {format_hhmm(start_min)}–{format_hhmm(end_min)} ({TIMEZONE_NAME})\n"
        f"Роль: {esc(role_note)}",
    )
    await send_log(context, f"📅 <b>НОВАЯ СМЕНА:</b> {user_link(actor)} назначил {user_link(target_id, target_name)} на {days_str} {format_hhmm(start_min)}–{format_hhmm(end_min)}")


async def delshift(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    actor = update.effective_user.id
    if not db.is_allowed(actor, "schedule"):
        return await update.message.reply_text("⛔ Нет права удалять смены.")
    if not context.args:
        return await update.message.reply_text("Использование: <code>/delshift ID_СМЕНЫ</code> (или <code>all ID_ЮЗЕРА</code>)", parse_mode=ParseMode.HTML)

    if context.args[0].lower() == "all" and len(context.args) >= 2:
        uid = int(context.args[1]) if context.args[1].isdigit() else 0
        if not uid:
            return await update.message.reply_text("Укажи числовой ID пользователя.")
        db.execute("DELETE FROM shifts WHERE user_id=?", (uid,))
        return await update.message.reply_text(f"✅ Все смены пользователя {user_link(uid)} удалены.", parse_mode=ParseMode.HTML)

    try:
        shift_id = int(context.args[0].lstrip("#"))
    except ValueError:
        return await update.message.reply_text("Неверный ID смены.")
    row = db.fetchone("SELECT * FROM shifts WHERE id=?", (shift_id,))
    if not row:
        return await update.message.reply_text("Смена не найдена.")
    db.execute("DELETE FROM shifts WHERE id=?", (shift_id,))
    await update.message.reply_text(f"✅ Смена <code>#{shift_id}</code> удалена.", parse_mode=ParseMode.HTML)


async def myshift(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    uid = update.effective_user.id
    rows = db.fetchall(
        "SELECT * FROM shifts WHERE user_id=? ORDER BY day_of_week ASC, start_min ASC", (uid,)
    )
    active = db.get_active_duty(uid)
    lines = ["📅 <b>МОИ СМЕНЫ</b>"]
    lines.append(f"Статус сейчас: {'🟢 На дежурстве' if active else '⚪ Не на смене'}")
    if not rows:
        lines.append("\nУ тебя пока нет назначенных смен.")
    else:
        lines.append("")
        for s in rows:
            lines.append(
                f"• <code>#{s['id']}</code> <b>{WEEKDAYS_FULL[s['day_of_week']]}</b> "
                f"{format_hhmm(s['start_min'])}–{format_hhmm(s['end_min'])} — <i>{esc(s['role_note'])}</i>"
            )
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


def build_onduty_text() -> str:
    now = local_now()
    active_rows = db.get_all_active_duty()
    sched_rows = scheduled_staff_now(now)
    lines = [
        f"🟢 <b>СЕЙЧАС НА ДЕЖУРСТВЕ ({now.strftime('%H:%M')} {TIMEZONE_NAME})</b>",
        "━━━━━━━━━━━━━━━━━━━━",
        "\n<b>✅ Отметились (/dutyon):</b>",
    ]
    if not active_rows:
        lines.append("  <i>— никто не отметился</i>")
    else:
        for r in active_rows:
            started = datetime.fromisoformat(r["started_at"])
            if started.tzinfo is None:
                started = started.replace(tzinfo=timezone.utc)
            mins = max(1, int((datetime.now(timezone.utc) - started).total_seconds() // 60))
            lines.append(f"  🟢 {user_link(r['user_id'])} — уже <b>{format_duration_min(mins)}</b>")

    lines.append("\n<b>📅 По графику сейчас:</b>")
    if not sched_rows:
        lines.append("  <i>— по графику никто не назначен</i>")
    else:
        for s in sched_rows:
            dot = "🟢" if db.get_active_duty(s["user_id"]) else "🟡"
            lines.append(
                f"  {dot} {user_link(s['user_id'])} — {format_hhmm(s['start_min'])}–{format_hhmm(s['end_min'])} "
                f"<i>({esc(s['role_note'])})</i>"
            )
    return "\n".join(lines)


async def onduty(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    await update.message.reply_text(build_onduty_text(), parse_mode=ParseMode.HTML)


async def dutyon(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    uid = update.effective_user.id
    if db.get_rank(uid) < 1:
        return await update.message.reply_text("⛔ Выходить на смену может только персонал.")
    if not db.start_duty(uid):
        return await update.message.reply_text("Ты уже на смене! Чтобы завершить: /dutyoff.")
    await update.message.reply_text("🟢 Смена начата! Хорошего дежурства.")
    await send_log(context, f"🟢 {user_link(uid)} <b>вышел(ла) на смену</b>.")


async def dutyoff(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    uid = update.effective_user.id
    mins = db.end_duty(uid)
    if mins is None:
        return await update.message.reply_text("Ты сейчас не на смене. Чтобы начать: /dutyon.")
    await update.message.reply_text(
        f"🔴 Смена завершена! Длительность: <b>{format_duration_min(mins)}</b>.",
        parse_mode=ParseMode.HTML,
    )
    await send_log(context, f"🔴 {user_link(uid)} <b>завершил(а) смену</b> ({format_duration_min(mins)}).")


async def check_shift_reminders(bot) -> None:
    """Called periodically by background loop to DM staff shortly before their shift starts."""
    now = local_now()
    date_key = now.strftime("%Y-%m-%d")
    cur_min = now.hour * 60 + now.minute
    dow = now.weekday()

    rows = db.fetchall("SELECT * FROM shifts WHERE day_of_week=?", (dow,))
    for s in rows:
        start_min = int(s["start_min"])
        diff = start_min - cur_min
        if 0 <= diff <= SHIFT_REMINDER_MINUTES:
            already = db.fetchone(
                "SELECT 1 FROM shift_reminders WHERE shift_id=? AND date_key=?",
                (s["id"], date_key),
            )
            if already:
                continue
            db.execute(
                "INSERT OR IGNORE INTO shift_reminders(shift_id, date_key) VALUES (?, ?)",
                (s["id"], date_key),
            )
            try:
                await bot.send_message(
                    int(s["user_id"]),
                    f"⏰ <b>Напоминание о смене!</b>\n"
                    f"Через ~{diff} мин начинается твоё дежурство: "
                    f"<b>{format_hhmm(start_min)}–{format_hhmm(s['end_min'])}</b> "
                    f"({esc(s['role_note'])}).\n"
                    f"Напиши /dutyon, когда приступишь!",
                    parse_mode=ParseMode.HTML,
                )
            except Exception:
                pass
