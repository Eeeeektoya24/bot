"""Interactive tickets system: support, complaints, ideas with Claim/Reply/Close."""

from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from config import BOT_NAME, OWNER_ID
from database import db, utc_iso
from utils import esc, format_local_dt, is_group_chat, track_update, try_dm, user_link

KIND_LABELS = {
    "support": "🆘 ПОДДЕРЖКА",
    "complaint": "🚨 ЖАЛОБА НА STAFF",
    "idea": "💡 ИДЕЯ",
}


def ticket_markup(ticket_id: int, status: str = "open") -> InlineKeyboardMarkup:
    if status == "closed":
        return InlineKeyboardMarkup([[InlineKeyboardButton("✅ Закрыт", callback_data="tkt:noop")]])
    row1 = []
    if status == "open":
        row1.append(InlineKeyboardButton("🙋 Взять в работу", callback_data=f"tkt:claim:{ticket_id}"))
    row1.append(InlineKeyboardButton("💬 Ответить", callback_data=f"tkt:replyhint:{ticket_id}"))
    row2 = [
        InlineKeyboardButton("✅ Закрыть", callback_data=f"tkt:close:{ticket_id}"),
        InlineKeyboardButton("❌ Отклонить", callback_data=f"tkt:reject:{ticket_id}"),
    ]
    return InlineKeyboardMarkup([row1, row2])


def build_ticket_text(row) -> str:
    status_emoji = {"open": "🟡 Открыт", "claimed": "🔵 В работе", "closed": "✅ Закрыт", "rejected": "❌ Отклонён"}
    label = KIND_LABELS.get(row["kind"], row["kind"].upper())
    lines = [
        f"📨 <b>{esc(BOT_NAME)} — ТИКЕТ #{row['id']}</b> ({label})",
        f"Статус: <b>{status_emoji.get(row['status'], row['status'])}</b>",
        f"От: {user_link(row['user_id'])} (<code>{row['user_id']}</code>)",
        f"Создан: <i>{format_local_dt(row['created_at'])}</i>",
        "",
        f"<b>Сообщение:</b>\n{esc(row['text'])}",
    ]
    if row["claimed_by"]:
        lines.append(f"\n🙋 Взял(а): {user_link(row['claimed_by'])}")
    if row["reply_text"]:
        lines.append(f"\n💬 <b>Ответ ({user_link(row['replied_by'])}):</b> {esc(row['reply_text'])}")
    return "\n".join(lines)


async def setstaffchat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not (OWNER_ID and update.effective_user.id == OWNER_ID):
        return await update.message.reply_text("⛔ Только Создатель.")
    db.set_setting("staff_chat", str(update.effective_chat.id))
    await update.message.reply_text(
        f"✅ Этот чат (<code>{update.effective_chat.id}</code>) назначен служебным чатом для тикетов.",
        parse_mode=ParseMode.HTML,
    )


async def setlogchat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not (OWNER_ID and update.effective_user.id == OWNER_ID):
        return await update.message.reply_text("⛔ Только Создатель.")
    db.set_setting("log_chat", str(update.effective_chat.id))
    await update.message.reply_text(
        f"✅ Этот чат (<code>{update.effective_chat.id}</code>) назначен лог-чатом модерации.",
        parse_mode=ParseMode.HTML,
    )


async def _create_ticket(update: Update, context: ContextTypes.DEFAULT_TYPE, kind: str) -> None:
    track_update(update)
    body = update.message.text.partition(" ")[2].strip()
    if not body:
        return await update.message.reply_text(
            f"Добавь текст после команды, например: <code>/{kind} Опиши ситуацию</code>",
            parse_mode=ParseMode.HTML,
        )
    user = update.effective_user
    chat_id = update.effective_chat.id if is_group_chat(update) else 0
    now = utc_iso()
    cur = db.execute(
        """
        INSERT INTO tickets(kind, user_id, chat_id, text, status, created_at, updated_at)
        VALUES (?, ?, ?, ?, 'open', ?, ?)
        """,
        (kind, user.id, chat_id, body[:1000], now, now),
    )
    tid = int(cur.lastrowid)
    row = db.fetchone("SELECT * FROM tickets WHERE id=?", (tid,))
    card = build_ticket_text(row)
    kb = ticket_markup(tid, "open")

    sent_somewhere = False
    staff_chat = db.get_setting("staff_chat")
    if staff_chat:
        try:
            sent = await context.bot.send_message(
                int(staff_chat), card, parse_mode=ParseMode.HTML, reply_markup=kb
            )
            db.execute(
                "UPDATE tickets SET staff_msg_id=?, staff_chat_id=? WHERE id=?",
                (sent.message_id, int(staff_chat), tid),
            )
            sent_somewhere = True
        except Exception:
            pass

    # Also notify on-duty staff (or owner) directly in DM!
    notify_ids = {int(r["user_id"]) for r in db.get_all_active_duty()}
    if not sent_somewhere and OWNER_ID:
        notify_ids.add(OWNER_ID)
    for uid in notify_ids:
        if uid != user.id:
            if await try_dm(context, uid, card, reply_markup=kb):
                sent_somewhere = True

    if sent_somewhere:
        await update.message.reply_text(
            f"✅ Тикет <code>#{tid}</code> создан и передан администрации! Ответ придёт тебе в ЛС.",
            parse_mode=ParseMode.HTML,
        )
    else:
        await update.message.reply_text(
            f"✅ Тикет <code>#{tid}</code> сохранён в базе! (Служебный чат ещё не задан — админы увидят его в /tickets.)",
            parse_mode=ParseMode.HTML,
        )


async def support_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _create_ticket(update, context, "support")


async def complaint_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _create_ticket(update, context, "complaint")


async def idea_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _create_ticket(update, context, "idea")


def build_tickets_list_text() -> tuple[str, InlineKeyboardMarkup]:
    rows = db.fetchall(
        "SELECT * FROM tickets WHERE status IN ('open', 'claimed') ORDER BY id DESC LIMIT 10"
    )
    if not rows:
        return (
            "📨 <b>АКТИВНЫЕ ТИКЕТЫ</b>\n\nВсе обращения разобраны! Открытых тикетов нет.",
            InlineKeyboardMarkup([[InlineKeyboardButton("◀️ В админ-панель", callback_data="pnl:home")]]),
        )
    lines = [f"📨 <b>АКТИВНЫЕ ТИКЕТЫ ({len(rows)})</b>", "━━━━━━━━━━━━━━━━━━━━"]
    kb_rows = []
    for r in rows:
        st = "🟡" if r["status"] == "open" else "🔵"
        lines.append(
            f"{st} <code>#{r['id']}</code> [{r['kind']}] от {user_link(r['user_id'])}: "
            f"{esc(r['text'][:70])}"
        )
        kb_rows.append([
            InlineKeyboardButton(f"🔎 Открыть #{r['id']}", callback_data=f"tkt:open:{r['id']}"),
            InlineKeyboardButton(f"✅ Закрыть #{r['id']}", callback_data=f"tkt:close:{r['id']}"),
        ])
    kb_rows.append([InlineKeyboardButton("◀️ В админ-панель", callback_data="pnl:home")])
    return "\n".join(lines), InlineKeyboardMarkup(kb_rows)


async def tickets_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not db.is_allowed(update.effective_user.id, "tickets"):
        return await update.message.reply_text("⛔ Нет права просматривать тикеты.")
    text, markup = build_tickets_list_text()
    await update.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)


async def reply_ticket_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    actor = update.effective_user.id
    if not db.is_allowed(actor, "tickets"):
        return await update.message.reply_text("⛔ Нет права отвечать на тикеты.")
    if len(context.args) < 2:
        return await update.message.reply_text(
            "Использование: <code>/reply ID_ТИКЕТА Текст ответа</code>",
            parse_mode=ParseMode.HTML,
        )
    try:
        tid = int(context.args[0].lstrip("#"))
    except ValueError:
        return await update.message.reply_text("Неверный ID тикета.")
    reply_text = update.message.text.split(None, 2)[2].strip()
    row = db.fetchone("SELECT * FROM tickets WHERE id=?", (tid,))
    if not row:
        return await update.message.reply_text("Тикет не найден.")

    db.execute(
        """
        UPDATE tickets
        SET status='closed', reply_text=?, replied_by=?, claimed_by=COALESCE(claimed_by, ?), updated_at=?
        WHERE id=?
        """,
        (reply_text[:1000], actor, actor, utc_iso(), tid),
    )
    await try_dm(
        context,
        int(row["user_id"]),
        f"💬 <b>Ответ по твоему тикету #{tid} ({esc(BOT_NAME)})</b>\n\n"
        f"<i>Твоё обращение:</i> {esc(row['text'][:200])}\n\n"
        f"<b>Ответ администрации:</b>\n{esc(reply_text)}",
    )
    updated = db.fetchone("SELECT * FROM tickets WHERE id=?", (tid,))
    await update.message.reply_text(f"✅ Ответ по тикету <code>#{tid}</code> отправлен пользователю, тикет закрыт.", parse_mode=ParseMode.HTML)
    if updated["staff_chat_id"] and updated["staff_msg_id"]:
        try:
            await context.bot.edit_message_text(
                build_ticket_text(updated),
                chat_id=int(updated["staff_chat_id"]),
                message_id=int(updated["staff_msg_id"]),
                parse_mode=ParseMode.HTML,
                reply_markup=ticket_markup(tid, "closed"),
            )
        except Exception:
            pass
