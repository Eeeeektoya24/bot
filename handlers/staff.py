"""Staff hierarchy, multi-creator DM management, interactive permissions grid, and audit logs."""

from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from config import ACTIONS, BOT_NAME, CREATOR_RANK, OWNER_IDS, RANKS, STAFF_RANKS
from database import db, utc_iso
from utils import (
    esc,
    format_local_dt,
    rank_badge,
    resolve_target,
    send_log,
    track_update,
    try_dm,
    user_link,
)


def build_staff_list_text() -> str:
    creators = db.get_creator_ids()
    rows = db.fetchall("SELECT * FROM staff ORDER BY rank DESC, user_id ASC")
    lines = [f"🛡 <b>{esc(BOT_NAME)} — ПЕРСОНАЛ</b>", "━━━━━━━━━━━━━━━━━━━━"]

    for cid in creators:
        lines.append(f"<b>[{CREATOR_RANK}]</b> {rank_badge(CREATOR_RANK)} — {user_link(cid)} (<code>{cid}</code>)")

    staff_rows = [r for r in rows if int(r["user_id"]) not in creators]
    if not staff_rows:
        lines.append("\n<i>Сотрудники ещё не назначены. Напиши: повысить 1 @user или /setstaff.</i>")
    else:
        for r in staff_rows:
            uid = int(r["user_id"])
            rank = int(r["rank"])
            title_part = f" • <i>{esc(r['title'])}</i>" if r["title"] else ""
            lines.append(f"<b>[{rank}]</b> {rank_badge(rank)} — {user_link(uid)} (<code>{uid}</code>){title_part}")

    return "\n".join(lines)


def build_creators_text() -> str:
    creators = db.get_creator_ids()
    lines = [
        f"👑 <b>СОЗДАТЕЛИ {esc(BOT_NAME)} — ранг {CREATOR_RANK} ({len(creators)})</b>",
        "━━━━━━━━━━━━━━━━━━━━",
    ]
    for cid in creators:
        tag = "<i>(.env)</i>" if cid in OWNER_IDS else "<i>(добавлен)</i>"
        lines.append(f"• {user_link(cid)} — <code>{cid}</code> {tag}")
    lines.append("\n<i>Добавить/снять Создателя можно только в ЛС с ботом:</i>")
    lines.append("<code>/addcreator ID/@user</code> | <code>/delcreator ID/@user</code>")
    return "\n".join(lines)


def build_permissions_view(selected_rank: int | None = None) -> tuple[str, InlineKeyboardMarkup]:
    if selected_rank not in STAFF_RANKS:
        lines = [
            f"⚙️ <b>РЕДАКТОР ПРАВ МОДЕРОВ И АДМИНОВ ({esc(BOT_NAME)})</b>",
            "Выбери ранг (1–5), чтобы настроить его права:\n",
        ]
        rows: list[list[InlineKeyboardButton]] = []
        for rank in STAFF_RANKS:
            enabled = []
            for act in ACTIONS:
                r = db.fetchone("SELECT enabled FROM permissions WHERE rank=? AND action=?", (rank, act))
                if r and r["enabled"]:
                    enabled.append(act)
            lines.append(
                f"<b>[{rank}]</b> {rank_badge(rank)}: <b>{len(enabled)}/{len(ACTIONS)}</b> прав"
            )
            rows.append([
                InlineKeyboardButton(
                    f"[{rank}] {RANKS[rank]} ({len(enabled)}/{len(ACTIONS)})",
                    callback_data=f"prm:rank:{rank}",
                )
            ])
        lines.append("\n<i>Быстро текстом:</i> <code>дк очистка 3</code> | <code>право 2 автомод вкл</code>")
        rows.append([InlineKeyboardButton("◀️ В админ-панель", callback_data="pnl:home")])
        return "\n".join(lines), InlineKeyboardMarkup(rows)

    lines = [
        f"⚙️ <b>ПРАВА РАНГА [{selected_rank}] {rank_badge(selected_rank)}</b>",
        "Нажимай на кнопки, чтобы включить или выключить право:",
    ]
    rows = []
    for act, desc in ACTIONS.items():
        r = db.fetchone("SELECT enabled FROM permissions WHERE rank=? AND action=?", (selected_rank, act))
        on = bool(r and r["enabled"])
        icon = "✅" if on else "❌"
        rows.append([
            InlineKeyboardButton(
                f"{icon} {desc}",
                callback_data=f"prm:tgl:{selected_rank}:{act}",
            )
        ])
    rows.append([
        InlineKeyboardButton("✅ Включить все", callback_data=f"prm:all:{selected_rank}:1"),
        InlineKeyboardButton("❌ Снять все", callback_data=f"prm:all:{selected_rank}:0"),
    ])
    rows.append([InlineKeyboardButton("◀️ К списку рангов", callback_data="pnl:perms")])
    return "\n".join(lines), InlineKeyboardMarkup(rows)


async def staff_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not update.message:
        return
    await update.message.reply_text(build_staff_list_text(), parse_mode=ParseMode.HTML)


async def creators_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not update.message:
        return
    if db.get_rank(update.effective_user.id) < 1:
        return await update.message.reply_text("⛔ Только для персонала.")
    await update.message.reply_text(build_creators_text(), parse_mode=ParseMode.HTML)


async def addcreator_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Strictly DM-only command allowing an existing Creator to add another Creator."""
    track_update(update)
    actor = update.effective_user.id
    if not db.is_creator(actor):
        return await update.message.reply_text("⛔ Только Создатель может добавлять других создателей.")
    if not update.effective_chat or update.effective_chat.type != "private":
        return await update.message.reply_text("⛔ Добавлять создателей можно <b>только в ЛС с ботом</b>!", parse_mode=ParseMode.HTML)

    target_id, target_name, _ = resolve_target(update, context.args or [])
    if not target_id:
        return await update.message.reply_text(
            "Использование (только в ЛС):\n<code>/addcreator ID</code> или <code>/addcreator @username</code>",
            parse_mode=ParseMode.HTML,
        )

    if not db.add_creator(target_id, actor):
        return await update.message.reply_text(
            f"ℹ️ {user_link(target_id, target_name)} уже является Создателем.",
            parse_mode=ParseMode.HTML,
        )

    db.execute(
        "INSERT INTO staff_log(actor_id, target_id, action, old_rank, new_rank, reason, created_at) VALUES (?, ?, 'addcreator', 0, 6, 'Добавлен в ЛС', ?)",
        (actor, target_id, utc_iso()),
    )
    await update.message.reply_text(
        f"👑 {user_link(target_id, target_name)} (<code>{target_id}</code>) теперь <b>Создатель (ранг 6)</b>!",
        parse_mode=ParseMode.HTML,
    )
    await send_log(
        context,
        f"👑 <b>НОВЫЙ СОЗДАТЕЛЬ</b>\nКто добавил: {user_link(actor)}\nНовый создатель: {user_link(target_id, target_name)} (<code>{target_id}</code>)",
    )
    await try_dm(
        context,
        target_id,
        f"👑 Тебе выдана роль <b>Создателя (ранг 6)</b> в <b>{esc(BOT_NAME)}</b>!\nОткрой /panel для управления ботом.",
    )


async def delcreator_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Strictly DM-only command allowing an existing Creator to remove an added Creator."""
    track_update(update)
    actor = update.effective_user.id
    if not db.is_creator(actor):
        return await update.message.reply_text("⛔ Только Создатель может снимать других создателей.")
    if not update.effective_chat or update.effective_chat.type != "private":
        return await update.message.reply_text("⛔ Снимать создателей можно <b>только в ЛС с ботом</b>!", parse_mode=ParseMode.HTML)

    target_id, target_name, _ = resolve_target(update, context.args or [])
    if not target_id:
        return await update.message.reply_text(
            "Использование (только в ЛС):\n<code>/delcreator ID</code> или <code>/delcreator @username</code>",
            parse_mode=ParseMode.HTML,
        )
    if target_id == actor:
        return await update.message.reply_text("⛔ Нельзя снять роль Создателя с самого себя.")

    ok, err = db.remove_creator(target_id)
    if not ok:
        return await update.message.reply_text(f"⛔ {esc(err)}")

    db.execute(
        "INSERT INTO staff_log(actor_id, target_id, action, old_rank, new_rank, reason, created_at) VALUES (?, ?, 'delcreator', 6, 0, 'Снят в ЛС', ?)",
        (actor, target_id, utc_iso()),
    )
    await update.message.reply_text(
        f"✅ Роль Создателя снята с {user_link(target_id, target_name)} (<code>{target_id}</code>).",
        parse_mode=ParseMode.HTML,
    )
    await send_log(
        context,
        f"👑 <b>СНЯТИЕ СОЗДАТЕЛЯ</b>\nКто снял: {user_link(actor)}\nБывший создатель: {user_link(target_id, target_name)} (<code>{target_id}</code>)",
    )
    await try_dm(context, target_id, f"ℹ️ Твоя роль Создателя в <b>{esc(BOT_NAME)}</b> снята.")


async def setstaff(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    actor = update.effective_user.id
    if not db.is_allowed(actor, "promote"):
        return await update.message.reply_text("⛔ Нет права назначать или повышать персонал.")

    target_id, target_name, rem = resolve_target(update, context.args or [])
    if not target_id or not rem:
        return await update.message.reply_text(
            "Использование: <code>/setstaff ID/@user/реплай РАНГ(1-5) [титул]</code>",
            parse_mode=ParseMode.HTML,
        )
    try:
        new_rank = int(rem[0])
        if new_rank not in STAFF_RANKS:
            raise ValueError
    except ValueError:
        return await update.message.reply_text("Ранг должен быть от 1 до 5. Для ранга 6 (Создатель) используй /addcreator в ЛС.")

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
    text = f"✅ {user_link(target_id, target_name)} назначен(а): {rank_badge(new_rank)} (ранг {new_rank}){extra}"
    await update.message.reply_text(text, parse_mode=ParseMode.HTML)
    await send_log(
        context,
        f"🎖 <b>ИЗМЕНЕНИЕ ПЕРСОНАЛА</b>\nКто: {user_link(actor)}\nКого: {user_link(target_id, target_name)}\n"
        f"Ранг: {old_rank} → <b>{new_rank}</b> ({RANKS[new_rank]}){extra}",
    )
    await try_dm(
        context,
        target_id,
        f"🎖 Тебе назначена должность в <b>{esc(BOT_NAME)}</b>: {rank_badge(new_rank)} (ранг {new_rank}){extra}\n"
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
    if new_rank > 5 or new_rank >= actor_rank or old_rank >= actor_rank:
        return await update.message.reply_text("⛔ Нельзя повысить этого пользователя выше допустимого ранга (макс 5, ранг 6 — /addcreator в ЛС).")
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
        f"⬆️ {user_link(target_id, target_name)} повышен(а): {rank_badge(old_rank)} → {rank_badge(new_rank)} (ранг {new_rank})",
        parse_mode=ParseMode.HTML,
    )
    await try_dm(context, target_id, f"⬆️ Поздравляем! Ты повышен(а) до {rank_badge(new_rank)} (ранг {new_rank}).")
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
    db.execute(
        "INSERT INTO staff_log(actor_id, target_id, action, old_rank, new_rank, reason, created_at) VALUES (?, ?, 'remove', ?, 0, ?, ?)",
        (actor, target_id, old_rank, reason, utc_iso()),
    )
    await update.message.reply_text(f"✅ {user_link(target_id, target_name)} снят(а) с должности.", parse_mode=ParseMode.HTML)
    await try_dm(context, target_id, f"ℹ️ Твоя должность ({RANKS[old_rank]}) снята. {esc(reason)}")
    await send_log(context, f"🚫 <b>СНЯТИЕ:</b> {user_link(actor)} снял {user_link(target_id, target_name)} ({RANKS[old_rank]}) {esc(reason)}")


async def setperm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not db.is_creator(update.effective_user.id):
        return await update.message.reply_text("⛔ Только Создатель может менять права.")
    if len(context.args) != 3:
        return await update.message.reply_text(
            "Использование: <code>/setperm РАНГ(1-5) ДЕЙСТВИЕ on/off</code>\n"
            f"Действия: <code>{', '.join(ACTIONS.keys())}</code>",
            parse_mode=ParseMode.HTML,
        )
    try:
        rank = int(context.args[0])
        action = context.args[1].lower()
        state = context.args[2].lower()
        if rank not in STAFF_RANKS or action not in ACTIONS or state not in ("on", "off"):
            raise ValueError
    except ValueError:
        return await update.message.reply_text("Неверные параметры (ранг 1–5).")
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
    if not db.is_creator(update.effective_user.id):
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

    text = (
        f"👮 <b>KPI СОТРУДНИКА</b>\n"
        f"👤 {user_link(target_id, target_name)} (<code>{target_id}</code>)\n"
        f"🎖 Роль: {rank_badge(rank)}\n\n"
        f"⚖️ Мод. действий: <b>{mod_total}</b>\n"
        f"  • Варны: {warns_given} | Муты: {mutes_given} | Баны: {bans_given}\n"
        f"📨 Тикетов обработано: <b>{tickets_done}</b>"
    )
    await update.message.reply_text(text, parse_mode=ParseMode.HTML)
