"""Advanced moderation, auto-escalation warnings, rich DM /info cards, notes & history."""

from __future__ import annotations

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from config import BOT_NAME, DEFAULT_WARN_ACTION, DEFAULT_WARN_LIMIT, DEFAULT_WARN_MUTE_MINUTES
from database import db, utc_iso
from utils import (
    build_info_card,
    build_info_markup,
    dm_open_bot_markup,
    esc,
    format_duration_min,
    format_local_dt,
    full_permissions,
    is_group_chat,
    local_now,
    muted_permissions,
    parse_duration_minutes,
    resolve_target,
    send_log,
    track_update,
    try_dm,
    until_utc,
    user_link,
)


def _check_hierarchy(actor_id: int, target_id: int) -> str | None:
    if target_id == actor_id:
        return "⛔ Нельзя применить наказание к самому себе."
    t_rank = db.get_rank(target_id)
    a_rank = db.get_rank(actor_id)
    if t_rank > 0 and t_rank >= a_rank:
        return "⛔ Нельзя наказать равного или старшего сотрудника."
    return None


def _chat_warn_policy(chat_id: int) -> tuple[int, str, int]:
    row = db.fetchone(
        "SELECT warn_limit, warn_action, warn_mute_minutes FROM chats WHERE chat_id=?",
        (chat_id,),
    )
    if not row:
        return DEFAULT_WARN_LIMIT, DEFAULT_WARN_ACTION, DEFAULT_WARN_MUTE_MINUTES
    return int(row["warn_limit"]), str(row["warn_action"]), int(row["warn_mute_minutes"])


async def apply_warn(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    actor_id: int,
    target_id: int,
    target_name: str,
    reason: str,
) -> str:
    """Apply a warning and escalate automatically if warn limit is reached."""
    now = local_now()
    db.execute(
        "INSERT INTO warnings(chat_id, user_id, admin_id, reason, active, created_at) VALUES (?, ?, ?, ?, 1, ?)",
        (chat_id, target_id, actor_id, reason, utc_iso()),
    )
    db.log_mod_action(chat_id, target_id, actor_id, "warn", reason=reason, local_dt=now)

    active_count = int(
        db.fetchone(
            "SELECT COUNT(*) AS c FROM warnings WHERE user_id=? AND active=1",
            (target_id,),
        )["c"]
    )
    limit, action, mute_mins = _chat_warn_policy(chat_id)
    text = (
        f"⚠️ Варн выдан {user_link(target_id, target_name)} "
        f"(<b>{active_count}/{limit}</b>)\n"
        f"📝 Причина: {esc(reason)}"
    )
    await try_dm(
        context,
        target_id,
        f"⚠️ Ты получил(а) предупреждение (<b>{active_count}/{limit}</b>).\nПричина: {esc(reason)}",
    )
    await send_log(
        context,
        f"⚠️ <b>ВАРН ({active_count}/{limit})</b>\n"
        f"👤 Кому: {user_link(target_id, target_name)} (<code>{target_id}</code>)\n"
        f"👮 Кто: {user_link(actor_id)}\n📝 Причина: {esc(reason)}",
    )

    if active_count >= limit and chat_id:
        db.execute("UPDATE warnings SET active=0 WHERE user_id=? AND active=1", (target_id,))
        try:
            if action == "ban":
                await context.bot.ban_chat_member(chat_id, target_id)
                db.log_mod_action(chat_id, target_id, actor_id, "ban", reason=f"Авто-бан ({limit} варнов)", local_dt=now)
                text += f"\n\n🚫 Лимит варнов ({limit}) достигнут → <b>автоматический бан</b>!"
            elif action == "kick":
                await context.bot.ban_chat_member(chat_id, target_id)
                await context.bot.unban_chat_member(chat_id, target_id)
                db.log_mod_action(chat_id, target_id, actor_id, "kick", reason=f"Авто-кик ({limit} варнов)", local_dt=now)
                text += f"\n\n👢 Лимит варнов ({limit}) достигнут → <b>автоматический кик</b>!"
            else:
                await context.bot.restrict_chat_member(
                    chat_id,
                    target_id,
                    muted_permissions(),
                    until_date=until_utc(mute_mins),
                )
                db.log_mod_action(
                    chat_id, target_id, actor_id, "mute",
                    reason=f"Авто-мут ({limit} варнов)",
                    duration_min=mute_mins,
                    local_dt=now,
                )
                text += f"\n\n🔇 Лимит варнов ({limit}) достигнут → <b>авто-мут на {format_duration_min(mute_mins)}</b>!"
        except Exception as exc:
            text += f"\n\n⚠️ Лимит достигнут, но не удалось применить авто-наказание: <code>{esc(exc)}</code>"
    return text


async def warn_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    actor = update.effective_user.id
    if not db.is_allowed(actor, "punish"):
        return await update.message.reply_text("⛔ Нет права выдавать наказания.")
    target_id, target_name, rem = resolve_target(update, context.args or [])
    if not target_id:
        return await update.message.reply_text("Ответь на сообщение или укажи ID/@user: <code>/warn [причина]</code>", parse_mode=ParseMode.HTML)
    err = _check_hierarchy(actor, target_id)
    if err:
        return await update.message.reply_text(err)
    reason = " ".join(rem).strip() or "Нарушение правил"
    chat_id = update.effective_chat.id if is_group_chat(update) else 0
    text = await apply_warn(context, chat_id, actor, target_id, target_name, reason)
    await update.message.reply_text(text, parse_mode=ParseMode.HTML)


async def unwarn_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    actor = update.effective_user.id
    if not db.is_allowed(actor, "punish"):
        return await update.message.reply_text("⛔ Нет права.")
    target_id, target_name, _ = resolve_target(update, context.args or [])
    if not target_id:
        return await update.message.reply_text("Ответь на сообщение или укажи ID/@user.")
    row = db.fetchone(
        "SELECT id FROM warnings WHERE user_id=? AND active=1 ORDER BY id DESC LIMIT 1",
        (target_id,),
    )
    if not row:
        return await update.message.reply_text("У пользователя нет активных варнов.")
    db.execute("UPDATE warnings SET active=0 WHERE id=?", (row["id"],))
    db.log_mod_action(update.effective_chat.id, target_id, actor, "unwarn", reason="Снятие варна", local_dt=local_now())
    await update.message.reply_text(f"✅ Последний варн снят с {user_link(target_id, target_name)}.", parse_mode=ParseMode.HTML)
    await send_log(context, f"♻️ <b>СНЯТИЕ ВАРНА:</b> {user_link(actor)} снял варн с {user_link(target_id, target_name)}")


async def warns_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    target_id, target_name, _ = resolve_target(update, context.args or [])
    if not target_id:
        target_id = update.effective_user.id
        target_name = update.effective_user.full_name
    rows = db.fetchall(
        "SELECT * FROM warnings WHERE user_id=? AND active=1 ORDER BY id DESC",
        (target_id,),
    )
    limit, _, _ = _chat_warn_policy(update.effective_chat.id if is_group_chat(update) else 0)
    if not rows:
        return await update.message.reply_text(
            f"✅ У {user_link(target_id, target_name)} нет активных варнов (0/{limit}).",
            parse_mode=ParseMode.HTML,
        )
    lines = [f"⚠️ <b>Варны {user_link(target_id, target_name)} ({len(rows)}/{limit}):</b>"]
    for i, w in enumerate(rows, 1):
        lines.append(
            f"{i}. {esc(w['reason'])} — от {user_link(w['admin_id'])} <i>({format_local_dt(w['created_at'])})</i>"
        )
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


async def mute_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    actor = update.effective_user.id
    if not db.is_allowed(actor, "punish"):
        return await update.message.reply_text("⛔ Нет права.")
    if not is_group_chat(update):
        return await update.message.reply_text("Команда работает в группах.")

    target_id, target_name, rem = resolve_target(update, context.args or [])
    if not target_id:
        return await update.message.reply_text("Использование: <code>/mute [реплай/ID] [время: 30m/2h/1d] [причина]</code>", parse_mode=ParseMode.HTML)
    err = _check_hierarchy(actor, target_id)
    if err:
        return await update.message.reply_text(err)

    minutes = 30
    reason_tokens = rem
    if rem:
        parsed = parse_duration_minutes(rem[0])
        if parsed is not None:
            minutes = min(parsed, 525600)
            reason_tokens = rem[1:]
    reason = " ".join(reason_tokens).strip() or "Нарушение правил"

    try:
        await context.bot.restrict_chat_member(
            update.effective_chat.id,
            target_id,
            muted_permissions(),
            until_date=until_utc(minutes),
        )
    except Exception as exc:
        return await update.message.reply_text(f"⚠️ Не удалось выдать мут (проверь права бота): <code>{esc(exc)}</code>", parse_mode=ParseMode.HTML)

    db.log_mod_action(update.effective_chat.id, target_id, actor, "mute", reason=reason, duration_min=minutes, local_dt=local_now())
    dur_str = format_duration_min(minutes)
    await update.message.reply_text(
        f"🔇 {user_link(target_id, target_name)} получил(а) мут на <b>{dur_str}</b>.\n📝 Причина: {esc(reason)}",
        parse_mode=ParseMode.HTML,
    )
    await send_log(
        context,
        f"🔇 <b>МУТ ({dur_str})</b>\n👤 Кому: {user_link(target_id, target_name)} (<code>{target_id}</code>)\n"
        f"👮 Кто: {user_link(actor)}\n📝 Причина: {esc(reason)}",
    )


async def unmute_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    actor = update.effective_user.id
    if not db.is_allowed(actor, "punish"):
        return await update.message.reply_text("⛔ Нет права.")
    if not is_group_chat(update):
        return await update.message.reply_text("Команда работает в группах.")
    target_id, target_name, _ = resolve_target(update, context.args or [])
    if not target_id:
        return await update.message.reply_text("Ответь на сообщение или укажи ID/@user.")
    try:
        await context.bot.restrict_chat_member(update.effective_chat.id, target_id, full_permissions())
    except Exception as exc:
        return await update.message.reply_text(f"⚠️ Ошибка: <code>{esc(exc)}</code>", parse_mode=ParseMode.HTML)
    db.log_mod_action(update.effective_chat.id, target_id, actor, "unmute", reason="Снятие мута", local_dt=local_now())
    await update.message.reply_text(f"🔊 Мут снят с {user_link(target_id, target_name)}.", parse_mode=ParseMode.HTML)
    await send_log(context, f"🔊 <b>АНМУТ:</b> {user_link(actor)} размутил {user_link(target_id, target_name)}")


async def ban_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    actor = update.effective_user.id
    if not db.is_allowed(actor, "punish"):
        return await update.message.reply_text("⛔ Нет права.")
    if not is_group_chat(update):
        return await update.message.reply_text("Команда работает в группах.")
    target_id, target_name, rem = resolve_target(update, context.args or [])
    if not target_id:
        return await update.message.reply_text("Ответь на сообщение или укажи ID/@user: <code>/ban [причина]</code>", parse_mode=ParseMode.HTML)
    err = _check_hierarchy(actor, target_id)
    if err:
        return await update.message.reply_text(err)
    reason = " ".join(rem).strip() or "Нарушение правил"
    try:
        await context.bot.ban_chat_member(update.effective_chat.id, target_id)
    except Exception as exc:
        return await update.message.reply_text(f"⚠️ Не удалось забанить: <code>{esc(exc)}</code>", parse_mode=ParseMode.HTML)
    db.log_mod_action(update.effective_chat.id, target_id, actor, "ban", reason=reason, local_dt=local_now())
    await update.message.reply_text(
        f"🚫 {user_link(target_id, target_name)} заблокирован(а).\n📝 Причина: {esc(reason)}",
        parse_mode=ParseMode.HTML,
    )
    await send_log(
        context,
        f"🚫 <b>БАН</b>\n👤 Кому: {user_link(target_id, target_name)} (<code>{target_id}</code>)\n"
        f"👮 Кто: {user_link(actor)}\n📝 Причина: {esc(reason)}",
    )


async def unban_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    actor = update.effective_user.id
    if not db.is_allowed(actor, "punish"):
        return await update.message.reply_text("⛔ Нет права.")
    if not is_group_chat(update):
        return await update.message.reply_text("Команда работает в группах.")
    target_id, target_name, _ = resolve_target(update, context.args or [])
    if not target_id:
        return await update.message.reply_text("Использование: <code>/unban ID/@user</code>", parse_mode=ParseMode.HTML)
    try:
        await context.bot.unban_chat_member(update.effective_chat.id, target_id, only_if_banned=True)
    except Exception as exc:
        return await update.message.reply_text(f"⚠️ Ошибка: <code>{esc(exc)}</code>", parse_mode=ParseMode.HTML)
    db.log_mod_action(update.effective_chat.id, target_id, actor, "unban", reason="Разбан", local_dt=local_now())
    await update.message.reply_text(f"✅ Бан снят с {user_link(target_id, target_name)}.", parse_mode=ParseMode.HTML)
    await send_log(context, f"✅ <b>РАЗБАН:</b> {user_link(actor)} разбанил {user_link(target_id, target_name)}")


async def kick_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    actor = update.effective_user.id
    if not db.is_allowed(actor, "punish"):
        return await update.message.reply_text("⛔ Нет права.")
    if not is_group_chat(update):
        return await update.message.reply_text("Команда работает в группах.")
    target_id, target_name, rem = resolve_target(update, context.args or [])
    if not target_id:
        return await update.message.reply_text("Ответь на сообщение или укажи ID/@user.")
    err = _check_hierarchy(actor, target_id)
    if err:
        return await update.message.reply_text(err)
    reason = " ".join(rem).strip() or "Кик модератором"
    try:
        await context.bot.ban_chat_member(update.effective_chat.id, target_id)
        await context.bot.unban_chat_member(update.effective_chat.id, target_id)
    except Exception as exc:
        return await update.message.reply_text(f"⚠️ Не удалось кикнуть: <code>{esc(exc)}</code>", parse_mode=ParseMode.HTML)
    db.log_mod_action(update.effective_chat.id, target_id, actor, "kick", reason=reason, local_dt=local_now())
    await update.message.reply_text(
        f"👢 {user_link(target_id, target_name)} кикнут(а).\n📝 Причина: {esc(reason)}",
        parse_mode=ParseMode.HTML,
    )
    await send_log(context, f"👢 <b>КИК:</b> {user_link(actor)} кикнул {user_link(target_id, target_name)} — {esc(reason)}")


async def purge_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    actor = update.effective_user.id
    if not db.is_allowed(actor, "purge"):
        return await update.message.reply_text("⛔ Нет права на очистку чата.")
    if not is_group_chat(update):
        return await update.message.reply_text("Команда работает в группах.")
    try:
        count = int(context.args[0]) if context.args else 10
        count = max(1, min(count, 100))
    except ValueError:
        return await update.message.reply_text("Укажи число от 1 до 100.")
    chat_id = update.effective_chat.id
    msg_id = update.message.message_id
    ids = list(range(max(1, msg_id - count), msg_id + 1))
    deleted = 0
    for i in range(0, len(ids), 100):
        chunk = ids[i : i + 100]
        try:
            await context.bot.delete_messages(chat_id, chunk)
            deleted += len(chunk)
        except Exception:
            for mid in chunk:
                try:
                    await context.bot.delete_message(chat_id, mid)
                    deleted += 1
                except Exception:
                    pass
    notice = await context.bot.send_message(chat_id, f"🧹 Удалено сообщений: ~<b>{deleted}</b>", parse_mode=ParseMode.HTML)
    await send_log(context, f"🧹 <b>PURGE:</b> {user_link(actor)} удалил ~{deleted} сообщ. в чате <code>{chat_id}</code>")
    # Leave notice in chat briefly or keep clean
    _ = notice


async def pin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not db.is_allowed(update.effective_user.id, "purge"):
        return await update.message.reply_text("⛔ Нет права.")
    if not update.message.reply_to_message:
        return await update.message.reply_text("Ответь на сообщение для закрепления.")
    try:
        await context.bot.pin_chat_message(update.effective_chat.id, update.message.reply_to_message.message_id)
        await update.message.reply_text("📌 Сообщение закреплено.")
    except Exception as exc:
        await update.message.reply_text(f"⚠️ Ошибка: <code>{esc(exc)}</code>", parse_mode=ParseMode.HTML)


async def unpin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not db.is_allowed(update.effective_user.id, "purge"):
        return await update.message.reply_text("⛔ Нет права.")
    try:
        if update.message.reply_to_message:
            await context.bot.unpin_chat_message(update.effective_chat.id, update.message.reply_to_message.message_id)
        else:
            await context.bot.unpin_all_chat_messages(update.effective_chat.id)
        await update.message.reply_text("📍 Сообщение(я) откреплено(ы).")
    except Exception as exc:
        await update.message.reply_text(f"⚠️ Ошибка: <code>{esc(exc)}</code>", parse_mode=ParseMode.HTML)


async def lock_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not db.is_allowed(update.effective_user.id, "purge"):
        return await update.message.reply_text("⛔ Нет права.")
    if not is_group_chat(update):
        return await update.message.reply_text("Команда работает в группах.")
    try:
        await context.bot.set_chat_permissions(update.effective_chat.id, muted_permissions())
        await update.message.reply_text("🔒 Чат закрыт для сообщений обычных участников.")
        await send_log(context, f"🔒 <b>ЧАТ ЗАКРЫТ:</b> {user_link(update.effective_user.id)} в <code>{update.effective_chat.id}</code>")
    except Exception as exc:
        await update.message.reply_text(f"⚠️ Ошибка: <code>{esc(exc)}</code>", parse_mode=ParseMode.HTML)


async def unlock_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not db.is_allowed(update.effective_user.id, "purge"):
        return await update.message.reply_text("⛔ Нет права.")
    if not is_group_chat(update):
        return await update.message.reply_text("Команда работает в группах.")
    try:
        await context.bot.set_chat_permissions(update.effective_chat.id, full_permissions())
        await update.message.reply_text("🔓 Чат снова открыт!")
        await send_log(context, f"🔓 <b>ЧАТ ОТКРЫТ:</b> {user_link(update.effective_user.id)} в <code>{update.effective_chat.id}</code>")
    except Exception as exc:
        await update.message.reply_text(f"⚠️ Ошибка: <code>{esc(exc)}</code>", parse_mode=ParseMode.HTML)


async def info_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Send rich dossier + inline moderation buttons directly to admin's DM."""
    track_update(update)
    actor = update.effective_user.id
    if not db.is_allowed(actor, "info"):
        return await update.message.reply_text("⛔ Нет права смотреть информацию.")
    target_id, _, _ = resolve_target(update, context.args or [])
    if not target_id:
        return await update.message.reply_text(
            "Ответь на сообщение командой /info или укажи ID/@username:\n<code>/info 123456789</code>",
            parse_mode=ParseMode.HTML,
        )
    chat_id = update.effective_chat.id if is_group_chat(update) else 0
    card = build_info_card(target_id, chat_id)
    markup = build_info_markup(actor, target_id, chat_id)

    if update.effective_chat.type == "private":
        await update.message.reply_text(card, parse_mode=ParseMode.HTML, reply_markup=markup)
        return

    sent = await try_dm(context, actor, card, reply_markup=markup)
    if sent:
        await update.message.reply_text("📩 Подробное досье и кнопки отправлены тебе в личку!")
    else:
        open_kb = await dm_open_bot_markup(context, "info")
        await update.message.reply_text(
            f"Не удалось написать в ЛС. Сначала открой {esc(BOT_NAME)} и нажми START.",
            parse_mode=ParseMode.HTML,
            reply_markup=open_kb,
        )


async def note_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    actor = update.effective_user.id
    if not db.is_allowed(actor, "notes"):
        return await update.message.reply_text("⛔ Нет права добавлять заметки.")
    target_id, target_name, rem = resolve_target(update, context.args or [])
    text = " ".join(rem).strip()
    if not target_id or not text:
        return await update.message.reply_text(
            "Использование: <code>/note [реплай/ID/@user] Текст заметки</code>",
            parse_mode=ParseMode.HTML,
        )
    db.execute(
        "INSERT INTO user_notes(user_id, author_id, text, created_at) VALUES (?, ?, ?, ?)",
        (target_id, actor, text[:300], utc_iso()),
    )
    await update.message.reply_text(
        f"📝 Заметка для {user_link(target_id, target_name)} сохранена (видна в /info).",
        parse_mode=ParseMode.HTML,
    )


async def history_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    actor = update.effective_user.id
    if not db.is_allowed(actor, "info"):
        return await update.message.reply_text("⛔ Нет права.")
    target_id, target_name, _ = resolve_target(update, context.args or [])
    if not target_id:
        return await update.message.reply_text("Ответь на сообщение или укажи ID/@user.")
    text = build_history_text(target_id, target_name)
    if update.effective_chat.type == "private":
        await update.message.reply_text(text, parse_mode=ParseMode.HTML)
    else:
        sent = await try_dm(context, actor, text)
        if sent:
            await update.message.reply_text("📩 История наказаний отправлена в ЛС.")
        else:
            await update.message.reply_text("Сначала открой бота в ЛС и нажми /start.")


def build_history_text(target_id: int, target_name: str = "") -> str:
    rows = db.fetchall(
        "SELECT * FROM mod_logs WHERE target_id=? ORDER BY id DESC LIMIT 15",
        (target_id,),
    )
    title = target_name or db.get_user_display(target_id)
    if not rows:
        return f"📋 История наказаний {user_link(target_id, title)} пуста."
    lines = [f"📋 <b>ИСТОРИЯ — {user_link(target_id, title)} (последние {len(rows)})</b>"]
    for r in rows:
        dur = f" ({format_duration_min(r['duration_min'])})" if r["duration_min"] else ""
        lines.append(
            f"• [{format_local_dt(r['created_at'])}] <b>{r['action'].upper()}</b>{dur} — "
            f"{esc(r['reason'] or '—')} <i>(от {user_link(r['admin_id'])})</i>"
        )
    return "\n".join(lines)
