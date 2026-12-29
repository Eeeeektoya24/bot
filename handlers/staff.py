"""Staff hierarchy, interactive permissions grid, and staff audit logs."""

from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from config import ACTIONS, BOT_NAME, OWNER_ID, RANKS
from database import db, utc_iso
from utils import (
    esc,
    format_duration_min,
    format_hhmm,
    format_local_dt,
    local_now,
    rank_badge,
    resolve_target,
    send_log,
    track_update,
    try_dm,
    user_link,
)


def build_staff_list_text() -> str:
    now = local_now()
    today_dow = now.weekday()
    rows = db.fetchall("SELECT * FROM staff ORDER BY rank DESC, user_id ASC")
    lines = [f"🛡 <b>{esc(BOT_NAME)} — ПЕРСОНАЛ</b>", "━━━━━━━━━━━━━━━━━━━━"]
    if OWNER_ID:
        active = "🟢" if db.get_active_duty(OWNER_ID) else "⚪"
        lines.append(f"{active} {rank_badge(5)} — {user_link(OWNER_ID)} (<code>{OWNER_ID}</code>)")

    if not rows:
        lines.append("\n<i>Сотрудники ещё не назначены. Используйте /setstaff.</i>")
    else:
        for r in rows:
            uid = int(r["user_id"])
            if uid == OWNER_ID:
                continue
            rank = int(r["rank"])
            active = "🟢" if db.get_active_duty(uid) else "⚪"
            title_part = f" • <i>{esc(r['title'])}</i>" if r["title"] else ""
            shifts = db.fetchall(
                "SELECT start_min, end_min FROM shifts WHERE user_id=? AND day_of_week=? ORDER BY start_min",
                (uid, today_dow),
            )
            shift_txt = ""
            if shifts:
                joined = ", ".join(f"{format_hhmm(s['start_min'])}–{format_hhmm(s['end_min'])}" for s in shifts)
                shift_txt = f"\n    📅 Сегодня: {joined}"
            lines.append(
                f"{active} {rank_badge(rank)} — {user_link(uid)} (<code>{uid}</code>){title_part}{shift_txt}"
            )

    lines.append("\n<i>🟢 — сейчас на дежурстве | ⚪ — не на смене</i>")
    return "\n".join(lines)


def build_permissions_view() -> tuple[str, InlineKeyboardMarkup]:
    lines = [f"⚙️ <b>ПРАВА РАНГОВ {esc(BOT_NAME)}</b>", "Нажми на кнопку, чтобы переключить право:"]
    rows: list[list[InlineKeyboardButton]] = []
    # Header legend
    lines.append("")
    for rank in range(1, 5):
        lines.append(f"<b>{rank}. {esc(RANKS[rank])}</b>")
        enabled_list = []
        for act in ACTIONS:
            r = db.fetchone("SELECT enabled FROM permissions WHERE rank=? AND action=?", (rank, act))
            on = bool(r and r["enabled"])
            if on:
                enabled_list.append(act)
        lines.append("  " + (", ".join(f"<code>{a}</code>" for a in enabled_list) if enabled_list else "<i>нет прав</i>"))

    for act, desc in ACTIONS.items():
        btn_row = []
        for rank in range(1, 5):
            r = db.fetchone("SELECT enabled FROM permissions WHERE rank=? AND action=?", (rank, act))
            icon = "✅" if r and r["enabled"] else "❌"
            btn_row.append(
                InlineKeyboardButton(
                    f"Р{rank}:{icon}",
                    callback_data=f"prm:{rank}:{act}",
                )
            )
        rows.append([InlineKeyboardButton(f"• {act} — {desc[:28]}", callback_data="prm:noop")])
        rows.append(btn_row)

    rows.append([InlineKeyboardButton("◀️ В админ-панель", callback_data="pnl:home")])
    return "\n".join(lines), InlineKeyboardMarkup(rows)


async def staff_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not update.message:
        return
    await update.message.reply_text(build_staff_list_text(), parse_mode=ParseMode.HTML)


async def setstaff(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    actor = update.effective_user.id
    if not db.is_allowed(actor, "promote"):
        return await update.message.reply_text("⛔ Нет права назначать или повышать персонал.")

    target_id, target_name, rem = resolve_target(update, context.args or [])
    if not target_id or not rem:
        return await update.message.reply_text(
            "Использование: <code>/setstaff ID/@user/реплай РАНГ(1-4) [титул]</code>",
            parse_mode=ParseMode.HTML,
        )
    try:
        new_rank = int(rem[0])
        if new_rank not in (1, 2, 3, 4):
            raise ValueError
    except ValueError:
        return await update.message.reply_text("Ранг должен быть от 1 до 4.")

    title = " ".join(rem[1:]).strip()[:40] or None
    actor_rank = db.get_rank(actor)
    old_rank = db.get_rank(target_id)

    if old_rank >= actor_rank:
        return await update.message.reply_text("⛔ Нельзя менять должность равному или старшему.")
    if new_rank >= actor_rank:
        return await update.message.reply_text("⛔ Нельзя выдать ранг равный или выше твоего.")

    db.execute(
        "INSERT OR REPLACE INTO staff(user_id, rank, assigned_by, assigned_at, title) VALUES (?, ?, ?, ?, ?)",
        (target_id, new_rank, actor, utc_iso(), title),
    )
    db.execute(
        """
        INSERT INTO staff_log(actor_id, target_id, action, old_rank, new_rank, reason, created_at)
        VALUES (?, ?, 'setstaff', ?, ?, ?, ?)
        """,
        (actor, target_id, old_rank, new_rank, title or "", utc_iso()),
    )

    extra = f" ({esc(title)})" if title else ""
    text = f"✅ {user_link(target_id, target_name)} назначен(а): {rank_badge(new_rank)}{extra}"
    await update.message.reply_text(text, parse_mode=ParseMode.HTML)
    await send_log(
        context,
        f"🎖 <b>ИЗМЕНЕНИЕ ПЕРСОНАЛА</b>\nКто: {user_link(actor)}\nКого: {user_link(target_id, target_name)}\n"
        f"Ранг: {old_rank} → <b>{new_rank}</b> ({RANKS[new_rank]}){extra}",
    )
    await try_dm(
        context,
        target_id,
        f"🎖 Тебе назначена должность в <b>{esc(BOT_NAME)}</b>: {rank_badge(new_rank)}{extra}\n"
        "Открой /panel чтобы увидеть админ-панель!",
    )


async def promote(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    actor = update.effective_user.id
    if not db.is_allowed(actor, "promote"):
        return await update.message.reply_text("⛔ Нет права повышать персонал.")
    target_id, target_name, rem = resolve_target(update, context.args or [])
    if not target_id:
        return await update.message.reply_text("Использование: <code>/promote [реплай/ID/@user] [причина]</code>", parse_mode=ParseMode.HTML)
    old_rank = db.get_rank(target_id)
    actor_rank = db.get_rank(actor)
    new_rank = old_rank + 1
    if new_rank > 4 or new_rank >= actor_rank or old_rank >= actor_rank:
        return await update.message.reply_text("⛔ Нельзя повысить этого пользователя выше допустимого ранга.")
    reason = " ".join(rem).strip()
    db.execute(
        "INSERT OR REPLACE INTO staff(user_id, rank, assigned_by, assigned_at, title) VALUES (?, ?, ?, ?, (SELECT title FROM staff WHERE user_id=?))",
        (target_id, new_rank, actor, utc_iso(), target_id),
    )
    db.execute(
        "INSERT INTO staff_log(actor_id, target_id, action, old_rank, new_rank, reason, created_at) VALUES (?, ?, 'promote', ?, ?, ?, ?)",
        (actor, target_id, old_rank, new_rank, reason, utc_iso()),
    )
    await update.message.reply_text(
        f"⬆️ {user_link(target_id, target_name)} повышен(а): {rank_badge(old_rank)} → {rank_badge(new_rank)}",
        parse_mode=ParseMode.HTML,
    )
    await try_dm(context, target_id, f"⬆️ Поздравляем! Ты повышен(а) до {rank_badge(new_rank)}.")
    await send_log(context, f"⬆️ <b>ПОВЫШЕНИЕ:</b> {user_link(actor)} → {user_link(target_id, target_name)} ({old_rank} → {new_rank}) {esc(reason)}")


async def demote(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    actor = update.effective_user.id
    if not db.is_allowed(actor, "demote"):
        return await update.message.reply_text("⛔ Нет права понижать персонал.")
    target_id, target_name, rem = resolve_target(update, context.args or [])
    if not target_id:
        return await update.message.reply_text("Использование: <code>/demote [реплай/ID/@user] [причина]</code>", parse_mode=ParseMode.HTML)
    old_rank = db.get_rank(target_id)
    actor_rank = db.get_rank(actor)
    if old_rank == 0 or old_rank >= actor_rank:
        return await update.message.reply_text("⛔ Нельзя понизить этого пользователя.")
    new_rank = old_rank - 1
    reason = " ".join(rem).strip()
    if new_rank == 0:
        db.execute("DELETE FROM staff WHERE user_id=?", (target_id,))
    else:
        db.execute("UPDATE staff SET rank=? WHERE user_id=?", (new_rank, target_id))
    db.execute(
        "INSERT INTO staff_log(actor_id, target_id, action, old_rank, new_rank, reason, created_at) VALUES (?, ?, 'demote', ?, ?, ?, ?)",
        (actor, target_id, old_rank, new_rank, reason, utc_iso()),
    )
    await update.message.reply_text(
        f"⬇️ {user_link(target_id, target_name)} понижен(а): {rank_badge(old_rank)} → {rank_badge(new_rank)}",
        parse_mode=ParseMode.HTML,
    )
    await try_dm(context, target_id, f"⬇️ Твоя должность изменена на {rank_badge(new_rank)}. {esc(reason)}")
    await send_log(context, f"⬇️ <b>ПОНИЖЕНИЕ:</b> {user_link(actor)} → {user_link(target_id, target_name)} ({old_rank} → {new_rank}) {esc(reason)}")


async def delstaff(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    actor = update.effective_user.id
    if not db.is_allowed(actor, "remove_staff"):
        return await update.message.reply_text("⛔ Нет права снимать должности.")
    target_id, target_name, rem = resolve_target(update, context.args or [])
    if not target_id:
        return await update.message.reply_text("Использование: <code>/delstaff [реплай/ID/@user] [причина]</code>", parse_mode=ParseMode.HTML)
    old_rank = db.get_rank(target_id)
    if old_rank == 0 or old_rank >= db.get_rank(actor):
        return await update.message.reply_text("⛔ Нельзя снять эту должность.")
    reason = " ".join(rem).strip()
    db.execute("DELETE FROM staff WHERE user_id=?", (target_id,))
    db.execute("DELETE FROM shifts WHERE user_id=?", (target_id,))
    db.end_duty(target_id)
    db.execute(
        "INSERT INTO staff_log(actor_id, target_id, action, old_rank, new_rank, reason, created_at) VALUES (?, ?, 'remove', ?, 0, ?, ?)",
        (actor, target_id, old_rank, reason, utc_iso()),
    )
    await update.message.reply_text(f"✅ {user_link(target_id, target_name)} снят(а) с должности.", parse_mode=ParseMode.HTML)
    await try_dm(context, target_id, f"ℹ️ Твоя должность ({RANKS[old_rank]}) снята. {esc(reason)}")
    await send_log(context, f"🚫 <b>СНЯТИЕ:</b> {user_link(actor)} снял {user_link(target_id, target_name)} ({RANKS[old_rank]}) {esc(reason)}")


async def setperm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not (OWNER_ID and update.effective_user.id == OWNER_ID):
        return await update.message.reply_text("⛔ Только Создатель может менять права.")
    if len(context.args) != 3:
        return await update.message.reply_text(
            "Использование: <code>/setperm РАНГ ДЕЙСТВИЕ on/off</code>\n"
            f"Действия: <code>{', '.join(ACTIONS.keys())}</code>",
            parse_mode=ParseMode.HTML,
        )
    try:
        rank = int(context.args[0])
        action = context.args[1].lower()
        state = context.args[2].lower()
        if rank not in (1, 2, 3, 4) or action not in ACTIONS or state not in ("on", "off"):
            raise ValueError
    except ValueError:
        return await update.message.reply_text("Неверные параметры.")
    db.execute(
        "INSERT OR REPLACE INTO permissions(rank, action, enabled) VALUES (?, ?, ?)",
        (rank, action, 1 if state == "on" else 0),
    )
    await update.message.reply_text(
        f"✅ Право <code>{action}</code> для ранга <b>{rank}</b> ({RANKS[rank]}): <b>{state}</b>",
        parse_mode=ParseMode.HTML,
    )


async def permissions_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not (OWNER_ID and update.effective_user.id == OWNER_ID):
        return await update.message.reply_text("⛔ Только Создатель.")
    text, markup = build_permissions_view()
    await update.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)


async def stafflog(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if db.get_rank(update.effective_user.id) < 2:
        return await update.message.reply_text("⛔ Доступно со 2-го ранга.")
    rows = db.fetchall("SELECT * FROM staff_log ORDER BY id DESC LIMIT 15")
    if not rows:
        return await update.message.reply_text("Журнал изменений персонала пока пуст.")
    lines = ["📜 <b>ЖУРНАЛ ПЕРСОНАЛА (последние 15)</b>"]
    for r in rows:
        lines.append(
            f"• [{format_local_dt(r['created_at'])}] <b>{r['action']}</b>: "
            f"{user_link(r['actor_id'])} → {user_link(r['target_id'])} "
            f"({r['old_rank']}→{r['new_rank']}) {esc(r['reason'] or '')}"
        )
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


async def staffinfo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if db.get_rank(update.effective_user.id) < 1:
        return await update.message.reply_text("⛔ Только для персонала.")
    target_id, target_name, _ = resolve_target(update, context.args or [])
    if not target_id:
        target_id = update.effective_user.id
        target_name = update.effective_user.full_name
    rank = db.get_rank(target_id)
    mod_total = db.fetchone("SELECT COUNT(*) AS c FROM mod_logs WHERE admin_id=?", (target_id,))["c"]
    warns_given = db.fetchone("SELECT COUNT(*) AS c FROM mod_logs WHERE admin_id=? AND action='warn'", (target_id,))["c"]
    mutes_given = db.fetchone("SELECT COUNT(*) AS c FROM mod_logs WHERE admin_id=? AND action='mute'", (target_id,))["c"]
    bans_given = db.fetchone("SELECT COUNT(*) AS c FROM mod_logs WHERE admin_id=? AND action='ban'", (target_id,))["c"]
    tickets_done = db.fetchone(
        "SELECT COUNT(*) AS c FROM tickets WHERE replied_by=? OR claimed_by=?", (target_id, target_id)
    )["c"]
    duty_min = db.fetchone(
        "SELECT COALESCE(SUM(duration_min), 0) AS s FROM duty_sessions WHERE user_id=?", (target_id,)
    )["s"]
    active = db.get_active_duty(target_id)

    text = (
        f"👮 <b>KPI СОТРУДНИКА</b>\n"
        f"👤 {user_link(target_id, target_name)} (<code>{target_id}</code>)\n"
        f"🎖 Роль: {rank_badge(rank)}\n"
        f"📍 Смена: {'🟢 На дежурстве' if active else '⚪ Не на смене'}\n"
        f"⏱ Всего на сменах: <b>{format_duration_min(int(duty_min))}</b>\n\n"
        f"⚖️ Мод. действий: <b>{mod_total}</b>\n"
        f"  • Варны: {warns_given} | Муты: {mutes_given} | Баны: {bans_given}\n"
        f"📨 Тикетов обработано: <b>{tickets_done}</b>"
    )
    await update.message.reply_text(text, parse_mode=ParseMode.HTML)
