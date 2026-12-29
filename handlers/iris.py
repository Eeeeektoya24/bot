"""Iris-style Russian text admin commands (works without '/' prefix)."""

from __future__ import annotations

import re
from datetime import timedelta

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from config import ACTION_ALIASES, ACTIONS, BOT_NAME, CREATOR_RANK, RANKS, STAFF_RANKS
from database import db, utc_iso
from handlers.moderation import apply_warn, build_history_text
from handlers.staff import build_creators_text, build_permissions_view, build_staff_list_text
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
    parse_ru_period,
    rank_badge,
    resolve_target,
    send_log,
    try_dm,
    until_utc,
    user_link,
)


def _check_hierarchy(actor_id: int, target_id: int) -> str | None:
    if target_id == actor_id:
        return "⛔ Нельзя применить к самому себе."
    t_rank = db.get_rank(target_id)
    a_rank = db.get_rank(actor_id)
    if t_rank > 0 and t_rank >= a_rank:
        return "⛔ Нельзя применить к равному или старшему по рангу."
    return None


def _parse_user_and_rest(update: Update, tokens: list[str]) -> tuple[int | None, str, list[str]]:
    return resolve_target(update, tokens)


def _parse_mute_args(update: Update, tokens: list[str]) -> tuple[int | None, str, int, str]:
    """Handle both 'мут 2 часа причина', 'мут @user 2 часа причина', 'мут 2ч @user спам'."""
    msg = update.message
    replied = msg.reply_to_message.from_user if (msg and msg.reply_to_message) else None
    if replied:
        mins, rest = parse_ru_period(tokens)
        return replied.id, replied.full_name, (mins or 30), " ".join(rest).strip() or "Нарушение правил"

    if not tokens:
        return None, "", 30, ""

    tid, tname, rem = resolve_target(update, tokens)
    if tid:
        mins, rest = parse_ru_period(rem)
        return tid, tname, (mins or 30), " ".join(rest).strip() or "Нарушение правил"

    mins, rem = parse_ru_period(tokens)
    if mins is not None and rem:
        tid, tname, rest = resolve_target(update, rem)
        if tid:
            return tid, tname, mins, " ".join(rest).strip() or "Нарушение правил"

    return None, "", 30, ""


async def _set_rank_iris(update: Update, context: ContextTypes.DEFAULT_TYPE, actor: int, target_id: int, target_name: str, new_rank: int, reason: str = "") -> None:
    actor_rank = db.get_rank(actor)
    old_rank = db.get_rank(target_id)
    if target_id == actor:
        return await update.message.reply_text("⛔ Нельзя менять ранг самому себе.")
    if old_rank >= actor_rank:
        return await update.message.reply_text("⛔ Нельзя менять ранг равному или старшему.")
    if new_rank > max(STAFF_RANKS):
        return await update.message.reply_text(
            "⛔ Ранг 6 (Создатель) выдаётся только командой <code>/addcreator</code> в ЛС бота!",
            parse_mode=ParseMode.HTML,
        )
    if new_rank >= actor_rank:
        return await update.message.reply_text("⛔ Нельзя выдать ранг равный или выше твоего.")

    if new_rank <= 0:
        db.execute("DELETE FROM staff WHERE user_id=?", (target_id,))
        action = "remove"
    else:
        db.execute(
            "INSERT OR REPLACE INTO staff(user_id, rank, assigned_by, assigned_at, title) "
            "VALUES (?, ?, ?, ?, (SELECT title FROM staff WHERE user_id=?))",
            (target_id, new_rank, actor, utc_iso(), target_id),
        )
        action = "promote" if new_rank > old_rank else "demote"

    db.execute(
        "INSERT INTO staff_log(actor_id, target_id, action, old_rank, new_rank, reason, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (actor, target_id, action, old_rank, new_rank, reason, utc_iso()),
    )
    if new_rank == 0:
        text = f"🚫 {user_link(target_id, target_name)} разжалован(а) ({rank_badge(old_rank)} → 👤 Участник)."
    elif new_rank > old_rank:
        text = f"⬆️ {user_link(target_id, target_name)} повышен(а) до <b>{new_rank} ранга</b> ({rank_badge(new_rank)})!"
    else:
        text = f"⬇️ {user_link(target_id, target_name)} понижен(а) до <b>{new_rank} ранга</b> ({rank_badge(new_rank)})."
    if reason:
        text += f"\n📝 Причина: {esc(reason)}"
    await update.message.reply_text(text, parse_mode=ParseMode.HTML)
    await send_log(context, f"🎖 <b>РАНГИ:</b> {user_link(actor)} → {user_link(target_id, target_name)} ({old_rank}→{new_rank}) {esc(reason)}")
    await try_dm(context, target_id, f"🎖 Твой ранг в <b>{esc(BOT_NAME)}</b> изменён: <b>{old_rank} → {new_rank}</b> ({rank_badge(new_rank)}).")


async def handle_iris_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Try matching message text as an Iris-style Russian command. Returns True if handled."""
    msg = update.message
    user = update.effective_user
    chat = update.effective_chat
    if not msg or not user or not chat:
        return False

    raw = (msg.text or msg.caption or "").strip()
    if not raw or raw.startswith("/"):
        return False

    # Normalize optional leading '!' / '.' and spaces after '+' / '-' (e.g. '+ чат' -> '+чат', '- смс' -> '-смс')
    cleaned = raw.lstrip("!.").strip() if raw[0] in ("!", ".") else raw
    cleaned = re.sub(r"^([+-])\s+", r"\1", cleaned)
    if not cleaned:
        return False

    low = cleaned.lower()
    tokens = cleaned.split()
    cmd = tokens[0].lower()
    args = tokens[1:]
    actor = user.id
    chat_id = chat.id if is_group_chat(update) else 0

    # -------------------------
    # 1. STAFF & RANKS (1–6)
    # -------------------------
    if low in ("кто админ", "админы", "состав", "персонал", "кто здесь админ", "админ состав"):
        await msg.reply_text(build_staff_list_text(), parse_mode=ParseMode.HTML)
        return True

    if low in ("создатели", "кто создатель"):
        if db.get_rank(actor) >= 1:
            await msg.reply_text(build_creators_text(), parse_mode=ParseMode.HTML)
        else:
            await msg.reply_text("⛔ Только для персонала.")
        return True

    if cmd in ("повысить", "назначить"):
        if not db.is_allowed(actor, "promote"):
            await msg.reply_text("⛔ Нет права повышать персонал.")
            return True
        if args and args[0].isdigit() and len(args[0]) == 1 and int(args[0]) in (1, 2, 3, 4, 5, 6):
            target_rank = int(args[0])
            tid, tname, rest = _parse_user_and_rest(update, args[1:])
            if not tid:
                await msg.reply_text(f"Ответь на сообщение или укажи ID/@user: <code>повысить {target_rank} @user</code>", parse_mode=ParseMode.HTML)
                return True
            await _set_rank_iris(update, context, actor, tid, tname, target_rank, " ".join(rest).strip())
            return True

        tid, tname, rest = _parse_user_and_rest(update, args)
        if not tid:
            await msg.reply_text("Ответь на сообщение или укажи ID/@user: <code>повысить [1-5] @user</code>", parse_mode=ParseMode.HTML)
            return True
        # Support 'повысить @user 3'
        if rest and rest[0].isdigit() and len(rest[0]) == 1 and int(rest[0]) in (1, 2, 3, 4, 5, 6):
            target_rank = int(rest[0])
            reason = " ".join(rest[1:]).strip()
        else:
            target_rank = db.get_rank(tid) + 1
            reason = " ".join(rest).strip()
        await _set_rank_iris(update, context, actor, tid, tname, target_rank, reason)
        return True

    if cmd == "понизить":
        if not db.is_allowed(actor, "demote"):
            await msg.reply_text("⛔ Нет права понижать персонал.")
            return True
        tid, tname, rest = _parse_user_and_rest(update, args)
        if not tid:
            await msg.reply_text("Ответь на сообщение или укажи ID/@user: <code>понизить @user</code>", parse_mode=ParseMode.HTML)
            return True
        old_rank = db.get_rank(tid)
        if old_rank <= 0:
            await msg.reply_text("У пользователя и так ранг 0.")
            return True
        await _set_rank_iris(update, context, actor, tid, tname, old_rank - 1, " ".join(rest).strip())
        return True

    if cmd in ("разжаловать", "снять"):
        # Avoid colliding with 'снять варн'
        if cmd == "снять" and args and args[0].lower() in ("варн", "пред", "предупреждение"):
            pass  # handled below in warns section
        else:
            if not db.is_allowed(actor, "remove_staff"):
                await msg.reply_text("⛔ Нет права разжаловать персонал.")
                return True
            tid, tname, rest = _parse_user_and_rest(update, args)
            if not tid:
                await msg.reply_text("Ответь на сообщение или укажи ID/@user: <code>разжаловать @user</code>", parse_mode=ParseMode.HTML)
                return True
            if db.get_rank(tid) <= 0:
                await msg.reply_text("Пользователь не состоит в персонале.")
                return True
            await _set_rank_iris(update, context, actor, tid, tname, 0, " ".join(rest).strip())
            return True

    if low.startswith("кто назначил"):
        rest_tokens = cleaned[len("кто назначил"):].strip().split()
        tid, tname, _ = _parse_user_and_rest(update, rest_tokens)
        if not tid:
            tid, tname = actor, user.full_name
        rank = db.get_rank(tid)
        if rank == 0:
            await msg.reply_text(f"👤 {user_link(tid, tname)} — обычный участник.")
            return True
        if rank == CREATOR_RANK:
            row = db.fetchone("SELECT added_by, added_at FROM creators WHERE user_id=?", (tid,))
            if row:
                await msg.reply_text(f"👑 {user_link(tid, tname)} назначил(а) Создателем: {user_link(row['added_by'])} ({format_local_dt(row['added_at'])})", parse_mode=ParseMode.HTML)
            else:
                await msg.reply_text(f"👑 {user_link(tid, tname)} — постоянный Создатель (.env).", parse_mode=ParseMode.HTML)
            return True
        row = db.fetchone("SELECT assigned_by, assigned_at FROM staff WHERE user_id=?", (tid,))
        if row and row["assigned_by"]:
            await msg.reply_text(
                f"{rank_badge(rank)} — {user_link(tid, tname)}\n"
                f"Назначил(а): {user_link(row['assigned_by'])} ({format_local_dt(row['assigned_at'])})",
                parse_mode=ParseMode.HTML,
            )
        else:
            await msg.reply_text(f"{rank_badge(rank)} — {user_link(tid, tname)} (данные назначения отсутствуют).", parse_mode=ParseMode.HTML)
        return True

    if low in ("модер лог", "админ лог"):
        if db.get_rank(actor) < 1:
            await msg.reply_text("⛔ Только для персонала.")
            return True
        rows = db.fetchall("SELECT * FROM staff_log ORDER BY id DESC LIMIT 15")
        if not rows:
            await msg.reply_text("Журнал изменений рангов пуст.")
            return True
        lines = ["📜 <b>МОДЕР ЛОГ (последние 15)</b>"]
        for r in rows:
            lines.append(
                f"• [{format_local_dt(r['created_at'])}] <b>{r['action']}</b>: "
                f"{user_link(r['actor_id'])} → {user_link(r['target_id'])} ({r['old_rank']}→{r['new_rank']}) {esc(r['reason'] or '')}"
            )
        await msg.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)
        return True

    if low.startswith("мой модер лог") or low.startswith("твой модер лог"):
        if low.startswith("мой"):
            tid, tname = actor, user.full_name
        else:
            tid, tname, _ = _parse_user_and_rest(update, cleaned[len("твой модер лог"):].strip().split())
            if not tid:
                await msg.reply_text("Ответь на сообщение или укажи ID/@user.")
                return True
        rows = db.fetchall("SELECT * FROM staff_log WHERE target_id=? ORDER BY id DESC LIMIT 10", (tid,))
        if not rows:
            await msg.reply_text(f"У {user_link(tid, tname)} нет записей в модер-логе.", parse_mode=ParseMode.HTML)
            return True
        lines = [f"📜 <b>МОДЕР ЛОГ — {user_link(tid, tname)}</b>"]
        for r in rows:
            lines.append(f"• [{format_local_dt(r['created_at'])}] {user_link(r['actor_id'])}: {r['old_rank']}→{r['new_rank']} ({esc(r['reason'] or r['action'])})")
        await msg.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)
        return True

    # -------------------------
    # 2. WARNINGS (Iris-style)
    # -------------------------
    if low.startswith("варны лимит "):
        if not db.is_allowed(actor, "automod"):
            await msg.reply_text("⛔ Нет права менять лимит варнов.")
            return True
        if not chat_id:
            await msg.reply_text("Выполни в группе.")
            return True
        val_s = cleaned.split()[-1]
        if not val_s.isdigit() or not 1 <= int(val_s) <= 10:
            await msg.reply_text("Укажи число от 1 до 10.")
            return True
        db.execute("UPDATE chats SET warn_limit=? WHERE chat_id=?", (int(val_s), chat_id))
        await msg.reply_text(f"✅ Лимит варнов установлен: <b>{val_s}</b>", parse_mode=ParseMode.HTML)
        return True

    if low.startswith("варны действие ") or low.startswith("варны чс "):
        if not db.is_allowed(actor, "automod"):
            await msg.reply_text("⛔ Нет права.")
            return True
        if not chat_id:
            await msg.reply_text("Выполни в группе.")
            return True
        val = cleaned.split()[-1].lower()
        mapping = {"мут": "mute", "mute": "mute", "кик": "kick", "kick": "kick", "бан": "ban", "ban": "ban", "чс": "ban"}
        if val not in mapping:
            await msg.reply_text("Укажи: мут, кик или бан.")
            return True
        db.execute("UPDATE chats SET warn_action=? WHERE chat_id=?", (mapping[val], chat_id))
        await msg.reply_text(f"✅ Действие при лимите варнов: <b>{val}</b>", parse_mode=ParseMode.HTML)
        return True

    if cmd in ("варн", "+варн", "пред", "+пред"):
        if not db.is_allowed(actor, "punish"):
            await msg.reply_text("⛔ Нет права выдавать варны.")
            return True
        tid, tname, rest = _parse_user_and_rest(update, args)
        if not tid:
            await msg.reply_text("Ответь на сообщение или укажи @user: <code>варн [причина]</code>", parse_mode=ParseMode.HTML)
            return True
        err = _check_hierarchy(actor, tid)
        if err:
            await msg.reply_text(err)
            return True
        reason = " ".join(rest).strip() or "Нарушение правил"
        await msg.reply_text(await apply_warn(context, chat_id, actor, tid, tname, reason), parse_mode=ParseMode.HTML)
        return True

    if cmd in ("-варн", "анварн", "разварн") or low.startswith(("снять варн", "снять пред")):
        if not db.is_allowed(actor, "punish"):
            await msg.reply_text("⛔ Нет права.")
            return True
        rem = args[1:] if cmd == "снять" else args
        tid, tname, _ = _parse_user_and_rest(update, rem)
        if not tid:
            await msg.reply_text("Ответь на сообщение или укажи ID/@user.")
            return True
        row = db.fetchone("SELECT id FROM warnings WHERE user_id=? AND active=1 ORDER BY id DESC LIMIT 1", (tid,))
        if not row:
            await msg.reply_text("У пользователя нет активных варнов.")
            return True
        db.execute("UPDATE warnings SET active=0 WHERE id=?", (row["id"],))
        db.log_mod_action(chat_id, tid, actor, "unwarn", reason="Снятие варна", local_dt=local_now())
        await msg.reply_text(f"♻️ Последний варн снят с {user_link(tid, tname)}.", parse_mode=ParseMode.HTML)
        return True

    if low.startswith(("сбросить варны", "сброс варнов")):
        if not db.is_allowed(actor, "punish"):
            await msg.reply_text("⛔ Нет права.")
            return True
        rem = args[1:]
        tid, tname, _ = _parse_user_and_rest(update, rem)
        if not tid:
            await msg.reply_text("Ответь на сообщение или укажи ID/@user.")
            return True
        db.execute("UPDATE warnings SET active=0 WHERE user_id=? AND active=1", (tid,))
        db.log_mod_action(chat_id, tid, actor, "unwarn", reason="Сброс всех варнов", local_dt=local_now())
        await msg.reply_text(f"✅ Все варны {user_link(tid, tname)} сброшены.", parse_mode=ParseMode.HTML)
        return True

    if cmd == "варны" or low in ("мои варны", "твои варны"):
        if low == "мои варны":
            tid, tname = actor, user.full_name
        else:
            tid, tname, _ = _parse_user_and_rest(update, args if cmd == "варны" else [])
            if not tid:
                tid, tname = actor, user.full_name
        rows = db.fetchall("SELECT * FROM warnings WHERE user_id=? AND active=1 ORDER BY id DESC", (tid,))
        crow = db.fetchone("SELECT warn_limit FROM chats WHERE chat_id=?", (chat_id,)) if chat_id else None
        limit = int(crow["warn_limit"]) if crow else 3
        if not rows:
            await msg.reply_text(f"✅ У {user_link(tid, tname)} нет активных варнов (0/{limit}).", parse_mode=ParseMode.HTML)
            return True
        lines = [f"⚠️ <b>Варны {user_link(tid, tname)} ({len(rows)}/{limit}):</b>"]
        for i, w in enumerate(rows, 1):
            lines.append(f"{i}. {esc(w['reason'])} — от {user_link(w['admin_id'])} <i>({format_local_dt(w['created_at'])})</i>")
        await msg.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)
        return True

    # -------------------------
    # 3. MUTE / BAN / KICK
    # -------------------------
    if cmd == "мут" and not low.startswith("мут чат"):
        if not db.is_allowed(actor, "punish"):
            await msg.reply_text("⛔ Нет права выдавать мут.")
            return True
        if not chat_id:
            await msg.reply_text("Команда работает в группах.")
            return True
        tid, tname, mins, reason = _parse_mute_args(update, args)
        if not tid:
            await msg.reply_text("Ответь на сообщение: <code>мут 2 часа спам</code> или <code>мут @user 30м флуд</code>", parse_mode=ParseMode.HTML)
            return True
        err = _check_hierarchy(actor, tid)
        if err:
            await msg.reply_text(err)
            return True
        try:
            await context.bot.restrict_chat_member(chat_id, tid, muted_permissions(), until_date=until_utc(mins))
        except Exception as exc:
            await msg.reply_text(f"⚠️ Не удалось выдать мут: <code>{esc(exc)}</code>", parse_mode=ParseMode.HTML)
            return True
        db.log_mod_action(chat_id, tid, actor, "mute", reason=reason, duration_min=mins, local_dt=local_now())
        dur = format_duration_min(mins)
        await msg.reply_text(f"🔇 {user_link(tid, tname)} в муте на <b>{dur}</b>.\n📝 Причина: {esc(reason)}", parse_mode=ParseMode.HTML)
        await send_log(context, f"🔇 <b>МУТ ({dur}):</b> {user_link(actor)} → {user_link(tid, tname)} | {esc(reason)}")
        return True

    if cmd in ("размут", "анмут", "-мут"):
        if not db.is_allowed(actor, "punish"):
            await msg.reply_text("⛔ Нет права.")
            return True
        if not chat_id:
            await msg.reply_text("Команда работает в группах.")
            return True
        tid, tname, _ = _parse_user_and_rest(update, args)
        if not tid:
            await msg.reply_text("Ответь на сообщение или укажи ID/@user.")
            return True
        try:
            await context.bot.restrict_chat_member(chat_id, tid, full_permissions())
        except Exception as exc:
            await msg.reply_text(f"⚠️ Ошибка: <code>{esc(exc)}</code>", parse_mode=ParseMode.HTML)
            return True
        db.log_mod_action(chat_id, tid, actor, "unmute", reason="Размут", local_dt=local_now())
        await msg.reply_text(f"🔊 Мут снят с {user_link(tid, tname)}.", parse_mode=ParseMode.HTML)
        return True

    if cmd in ("бан", "чс", "+чс"):
        if not db.is_allowed(actor, "punish"):
            await msg.reply_text("⛔ Нет права банить.")
            return True
        if not chat_id:
            await msg.reply_text("Команда работает в группах.")
            return True
        tid, tname, rest = _parse_user_and_rest(update, args)
        if not tid:
            await msg.reply_text("Ответь на сообщение или укажи ID/@user: <code>бан [причина]</code>", parse_mode=ParseMode.HTML)
            return True
        err = _check_hierarchy(actor, tid)
        if err:
            await msg.reply_text(err)
            return True
        reason = " ".join(rest).strip() or "Нарушение правил"
        try:
            await context.bot.ban_chat_member(chat_id, tid)
        except Exception as exc:
            await msg.reply_text(f"⚠️ Не удалось забанить: <code>{esc(exc)}</code>", parse_mode=ParseMode.HTML)
            return True
        db.log_mod_action(chat_id, tid, actor, "ban", reason=reason, local_dt=local_now())
        await msg.reply_text(f"🚫 {user_link(tid, tname)} забанен(а).\n📝 Причина: {esc(reason)}", parse_mode=ParseMode.HTML)
        await send_log(context, f"🚫 <b>БАН:</b> {user_link(actor)} → {user_link(tid, tname)} | {esc(reason)}")
        return True

    if cmd in ("разбан", "анбан", "-бан", "-чс"):
        if not db.is_allowed(actor, "punish"):
            await msg.reply_text("⛔ Нет права.")
            return True
        if not chat_id:
            await msg.reply_text("Команда работает в группах.")
            return True
        tid, tname, _ = _parse_user_and_rest(update, args)
        if not tid:
            await msg.reply_text("Укажи ID или @username.")
            return True
        try:
            await context.bot.unban_chat_member(chat_id, tid, only_if_banned=True)
        except Exception as exc:
            await msg.reply_text(f"⚠️ Ошибка: <code>{esc(exc)}</code>", parse_mode=ParseMode.HTML)
            return True
        db.log_mod_action(chat_id, tid, actor, "unban", reason="Разбан", local_dt=local_now())
        await msg.reply_text(f"✅ Разбанен(а): {user_link(tid, tname)}.", parse_mode=ParseMode.HTML)
        return True

    if cmd in ("кик", "исключить"):
        if not db.is_allowed(actor, "punish"):
            await msg.reply_text("⛔ Нет права кикать.")
            return True
        if not chat_id:
            await msg.reply_text("Команда работает в группах.")
            return True
        tid, tname, rest = _parse_user_and_rest(update, args)
        if not tid:
            await msg.reply_text("Ответь на сообщение или укажи ID/@user.")
            return True
        err = _check_hierarchy(actor, tid)
        if err:
            await msg.reply_text(err)
            return True
        reason = " ".join(rest).strip() or "Кик"
        try:
            await context.bot.ban_chat_member(chat_id, tid)
            await context.bot.unban_chat_member(chat_id, tid)
        except Exception as exc:
            await msg.reply_text(f"⚠️ Ошибка: <code>{esc(exc)}</code>", parse_mode=ParseMode.HTML)
            return True
        db.log_mod_action(chat_id, tid, actor, "kick", reason=reason, local_dt=local_now())
        await msg.reply_text(f"👢 {user_link(tid, tname)} исключён(а).\n📝 Причина: {esc(reason)}", parse_mode=ParseMode.HTML)
        await send_log(context, f"👢 <b>КИК:</b> {user_link(actor)} → {user_link(tid, tname)} | {esc(reason)}")
        return True

    # -------------------------
    # 4. CHAT MANAGEMENT (-чат, +чат, -смс, +смс)
    # -------------------------
    if cmd == "+смс":
        tid, tname, _ = _parse_user_and_rest(update, args)
        if tid:
            if not db.is_allowed(actor, "punish"):
                await msg.reply_text("⛔ Нет права снимать мут.")
                return True
            if not chat_id:
                await msg.reply_text("Работает в группах.")
                return True
            try:
                await context.bot.restrict_chat_member(chat_id, tid, full_permissions())
                db.log_mod_action(chat_id, tid, actor, "unmute", reason="+смс", local_dt=local_now())
                await msg.reply_text(f"✅ {user_link(tid, tname)} снова может писать (+смс).", parse_mode=ParseMode.HTML)
            except Exception as exc:
                await msg.reply_text(f"⚠️ Ошибка: <code>{esc(exc)}</code>", parse_mode=ParseMode.HTML)
            return True
        if not db.is_allowed(actor, "purge"):
            await msg.reply_text("⛔ Нет права управлять чатом.")
            return True
        if not chat_id:
            await msg.reply_text("Работает в группах.")
            return True
        try:
            await context.bot.set_chat_permissions(chat_id, full_permissions())
            await msg.reply_text("✅ Отправка сообщений в чате разрешена (+смс)!")
        except Exception as exc:
            await msg.reply_text(f"⚠️ Ошибка: <code>{esc(exc)}</code>", parse_mode=ParseMode.HTML)
        return True

    if cmd in ("очистить", "пург", "удалить", "-смс"):
        if not db.is_allowed(actor, "purge"):
            await msg.reply_text("⛔ Нет права удалять сообщения.")
            return True
        if not chat_id:
            await msg.reply_text("Команда работает в группах.")
            return True
        # Single message delete by reply
        if msg.reply_to_message and not args:
            try:
                await context.bot.delete_message(chat_id, msg.reply_to_message.message_id)
                await msg.delete()
            except Exception:
                pass
            return True
        count = int(args[0]) if args and args[0].isdigit() else 10
        count = max(1, min(count, 100))
        ids = list(range(max(1, msg.message_id - count), msg.message_id + 1))
        deleted = 0
        try:
            await context.bot.delete_messages(chat_id, ids)
            deleted = len(ids)
        except Exception:
            for mid in ids:
                try:
                    await context.bot.delete_message(chat_id, mid)
                    deleted += 1
                except Exception:
                    pass
        await context.bot.send_message(chat_id, f"🧹 Удалено сообщений: ~<b>{deleted}</b>", parse_mode=ParseMode.HTML)
        return True

    if cmd in ("закреп", "пин"):
        if not db.is_allowed(actor, "purge"):
            await msg.reply_text("⛔ Нет права.")
            return True
        if not msg.reply_to_message:
            await msg.reply_text("Ответь на сообщение для закрепа.")
            return True
        try:
            await context.bot.pin_chat_message(chat_id, msg.reply_to_message.message_id)
            await msg.reply_text("📌 Закреплено.")
        except Exception as exc:
            await msg.reply_text(f"⚠️ Ошибка: <code>{esc(exc)}</code>", parse_mode=ParseMode.HTML)
        return True

    if cmd in ("откреп", "анпин"):
        if not db.is_allowed(actor, "purge"):
            await msg.reply_text("⛔ Нет права.")
            return True
        try:
            if msg.reply_to_message:
                await context.bot.unpin_chat_message(chat_id, msg.reply_to_message.message_id)
            else:
                await context.bot.unpin_all_chat_messages(chat_id)
            await msg.reply_text("📍 Откреплено.")
        except Exception as exc:
            await msg.reply_text(f"⚠️ Ошибка: <code>{esc(exc)}</code>", parse_mode=ParseMode.HTML)
        return True

    if low in ("-чат", "закрыть чат", "мут чат", "лок"):
        if not db.is_allowed(actor, "purge"):
            await msg.reply_text("⛔ Нет права закрывать чат.")
            return True
        if not chat_id:
            await msg.reply_text("Работает в группах.")
            return True
        try:
            await context.bot.set_chat_permissions(chat_id, muted_permissions())
            await msg.reply_text("🔒 Чат закрыт для участников (-чат).")
        except Exception as exc:
            await msg.reply_text(f"⚠️ Ошибка: <code>{esc(exc)}</code>", parse_mode=ParseMode.HTML)
        return True

    if low in ("+чат", "открыть чат", "анлок", "размут чат"):
        if not db.is_allowed(actor, "purge"):
            await msg.reply_text("⛔ Нет права открывать чат.")
            return True
        if not chat_id:
            await msg.reply_text("Работает в группах.")
            return True
        try:
            await context.bot.set_chat_permissions(chat_id, full_permissions())
            await msg.reply_text("🔓 Чат открыт (+чат)!")
        except Exception as exc:
            await msg.reply_text(f"⚠️ Ошибка: <code>{esc(exc)}</code>", parse_mode=ParseMode.HTML)
        return True

    # Permissions editing (Iris-style: права / дк / доступ / право)
    if low in ("права", "дк", "доступ", "настройка прав", "права модеров", "права админов"):
        if not db.is_creator(actor):
            await msg.reply_text("⛔ Редактировать права модеров и админов может только Создатель (ранг 6).")
            return True
        text, markup = build_permissions_view()
        await msg.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)
        return True

    if cmd in ("дк", "доступ") and len(args) >= 2:
        if not db.is_creator(actor):
            await msg.reply_text("⛔ Только Создатель (ранг 6).")
            return True
        act_raw = args[0].lower()
        rank_raw = args[1]
        act = ACTION_ALIASES.get(act_raw)
        if not act or not rank_raw.isdigit() or not 1 <= int(rank_raw) <= 6:
            await msg.reply_text(
                "Использование: <code>дк ДЕЙСТВИЕ РАНГ</code> (например: <code>дк очистка 3</code> или <code>дк автомод 4</code>)\n"
                f"Действия: <code>{', '.join(ACTIONS.keys())}</code>\n"
                "(Ранг 6 = только Создатели.)",
                parse_mode=ParseMode.HTML,
            )
            return True
        min_rank = int(rank_raw)
        for r in STAFF_RANKS:
            db.execute("INSERT OR REPLACE INTO permissions(rank, action, enabled) VALUES (?, ?, ?)", (r, act, 1 if r >= min_rank else 0))
        if min_rank == 6:
            await msg.reply_text(f"✅ Право <code>{act}</code> теперь доступно <b>только Создателям (ранг 6)</b>.", parse_mode=ParseMode.HTML)
        else:
            await msg.reply_text(f"✅ Право <code>{act}</code> теперь доступно с ранга <b>{min_rank} ({RANKS[min_rank]})</b>.", parse_mode=ParseMode.HTML)
        return True

    if cmd == "право" and len(args) >= 3:
        if not db.is_creator(actor):
            await msg.reply_text("⛔ Только Создатель (ранг 6).")
            return True
        if not args[0].isdigit() or int(args[0]) not in STAFF_RANKS:
            await msg.reply_text("Ранг должен быть от 1 до 5: <code>право 2 очистка вкл</code>", parse_mode=ParseMode.HTML)
            return True
        rank = int(args[0])
        act = ACTION_ALIASES.get(args[1].lower())
        state_raw = args[2].lower()
        if not act or state_raw not in ("вкл", "выкл", "on", "off", "+", "-"):
            await msg.reply_text("Пример: <code>право 2 очистка вкл</code> или <code>право 3 автомод выкл</code>", parse_mode=ParseMode.HTML)
            return True
        val = 1 if state_raw in ("вкл", "on", "+") else 0
        db.execute("INSERT OR REPLACE INTO permissions(rank, action, enabled) VALUES (?, ?, ?)", (rank, act, val))
        await msg.reply_text(
            f"✅ Право <code>{act}</code> для <b>[{rank}] {RANKS[rank]}</b>: <b>{'ВКЛ' if val else 'ВЫКЛ'}</b>",
            parse_mode=ParseMode.HTML,
        )
        return True

    if cmd in ("вызов", "созыв", "сбор"):
        if db.get_rank(actor) < 1:
            await msg.reply_text("⛔ Созыв администрации доступен только персоналу.")
            return True
        staff_ids = db.list_staff_ids(min_rank=1)
        note = " ".join(args).strip() or "Общий сбор персонала!"
        mentions = " ".join(user_link(sid) for sid in staff_ids[:30])
        await msg.reply_text(f"📣 <b>ВЫЗОВ АДМИНИСТРАЦИИ</b>\n{esc(note)}\n\n{mentions}", parse_mode=ParseMode.HTML)
        return True

    if low.startswith("неактив"):
        if not db.is_allowed(actor, "stats"):
            await msg.reply_text("⛔ Нет права.")
            return True
        if not chat_id:
            await msg.reply_text("Работает в группах.")
            return True
        mins, _ = parse_ru_period(args)
        days = max(1, (mins // 1440) if mins else 7)
        cutoff = (local_now() - timedelta(days=days)).strftime("%Y-%m-%d")
        rows = db.fetchall(
            """
            SELECT u.user_id, u.full_name, MAX(m.day_key) AS last_day
            FROM users u
            LEFT JOIN message_events m ON m.user_id = u.user_id AND m.chat_id = ?
            WHERE u.is_bot = 0
            GROUP BY u.user_id
            HAVING last_day IS NULL OR last_day < ?
            ORDER BY last_day ASC NULLS FIRST
            LIMIT 15
            """,
            (chat_id, cutoff),
        )
        rows = [r for r in rows if db.get_rank(int(r["user_id"])) == 0]
        if not rows:
            await msg.reply_text(f"✅ Неактивных участников дольше {days} дн. не найдено.")
            return True
        lines = [f"💤 <b>НЕАКТИВ (&gt; {days} дн., показано {len(rows)})</b>"]
        for r in rows:
            lines.append(f"• {user_link(r['user_id'], r['full_name'])} — посл.: <i>{r['last_day'] or 'никогда'}</i>")
        await msg.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)
        return True

    # -------------------------
    # 5. RULES, AUTOMOD & INFO
    # -------------------------
    if low == "правила":
        if not chat_id:
            await msg.reply_text("Правила задаются в группах.")
            return True
        row = db.ensure_chat(chat_id, chat.title or "")
        rules = str(row["rules"] or "").strip()
        if not rules:
            await msg.reply_text("Правила для этого чата ещё не заданы. Админ может задать: <code>+правила текст</code>", parse_mode=ParseMode.HTML)
        else:
            await msg.reply_text(f"📜 <b>ПРАВИЛА ЧАТА</b>\n━━━━━━━━━━━━━━━━━━━━\n{esc(rules)}", parse_mode=ParseMode.HTML)
        return True

    if low.startswith(("+правила ", "установить правила ")):
        if not db.is_allowed(actor, "automod"):
            await msg.reply_text("⛔ Нет права менять правила.")
            return True
        if not chat_id:
            await msg.reply_text("Работает в группах.")
            return True
        prefix_len = len("+правила ") if low.startswith("+правила ") else len("установить правила ")
        rules_text = cleaned[prefix_len:].strip()
        db.ensure_chat(chat_id, chat.title or "")
        db.execute("UPDATE chats SET rules=? WHERE chat_id=?", (rules_text[:2000], chat_id))
        await msg.reply_text("✅ Правила чата сохранены! Просмотр: <code>правила</code>", parse_mode=ParseMode.HTML)
        return True

    if low in ("-правила", "удалить правила"):
        if not db.is_allowed(actor, "automod"):
            await msg.reply_text("⛔ Нет права.")
            return True
        if not chat_id:
            return True
        db.execute("UPDATE chats SET rules='' WHERE chat_id=?", (chat_id,))
        await msg.reply_text("✅ Правила удалены.")
        return True

    if low.startswith(("+приветствие ", "приветствие ")):
        if not db.is_allowed(actor, "automod"):
            await msg.reply_text("⛔ Нет права.")
            return True
        if not chat_id:
            return True
        txt = cleaned.split(" ", 1)[1].strip()
        db.ensure_chat(chat_id, chat.title or "")
        db.execute("UPDATE chats SET welcome_enabled=1, welcome_text=? WHERE chat_id=?", (txt[:500], chat_id))
        await msg.reply_text("✅ Приветствие обновлено и включено!")
        return True

    if cmd in ("+слово", "-слово") and args:
        if not db.is_allowed(actor, "automod"):
            await msg.reply_text("⛔ Нет права.")
            return True
        if not chat_id:
            return True
        word = " ".join(args).strip().lower()
        if cmd == "+слово":
            db.execute("INSERT OR IGNORE INTO banned_words(chat_id, word, added_by, created_at) VALUES (?, ?, ?, ?)", (chat_id, word[:60], actor, utc_iso()))
            await msg.reply_text(f"✅ Слово <code>{esc(word)}</code> добавлено в фильтр.", parse_mode=ParseMode.HTML)
        else:
            db.execute("DELETE FROM banned_words WHERE chat_id=? AND word=?", (chat_id, word))
            await msg.reply_text(f"✅ Слово <code>{esc(word)}</code> удалено.", parse_mode=ParseMode.HTML)
        return True

    if low == "слова":
        if not db.is_allowed(actor, "automod") or not chat_id:
            return False
        rows = db.fetchall("SELECT word FROM banned_words WHERE chat_id=? ORDER BY word", (chat_id,))
        if not rows:
            await msg.reply_text("Список запрещённых слов пуст.")
        else:
            await msg.reply_text("🤬 <b>Запрещённые слова:</b>\n" + ", ".join(f"<code>{esc(r['word'])}</code>" for r in rows), parse_mode=ParseMode.HTML)
        return True

    if cmd in ("вкл", "выкл") and args and chat_id:
        toggle_map = {
            "флуд": "automod_flood", "антифлуд": "automod_flood",
            "ссылки": "automod_links", "антиссылки": "automod_links",
            "капс": "automod_caps", "антикапс": "automod_caps",
            "слова": "automod_words", "мат": "automod_words",
            "приветствие": "welcome_enabled",
            "игры": "fun_enabled", "ферма": "fun_enabled",
        }
        key = args[0].lower()
        if key in toggle_map:
            if not db.is_allowed(actor, "automod"):
                await msg.reply_text("⛔ Нет права менять автомод.")
                return True
            col = toggle_map[key]
            val = 1 if cmd == "вкл" else 0
            db.ensure_chat(chat_id, chat.title or "")
            db.execute(f"UPDATE chats SET {col}=? WHERE chat_id=?", (val, chat_id))
            await msg.reply_text(f"{'✅ Включено' if val else '❌ Выключено'}: <b>{esc(key)}</b>", parse_mode=ParseMode.HTML)
            return True

    if cmd == "инфо" or low in ("кто это", "кто ты"):
        if not db.is_allowed(actor, "info"):
            await msg.reply_text("⛔ Нет права смотреть инфо.")
            return True
        tid, _, _ = _parse_user_and_rest(update, args if cmd == "инфо" else [])
        if not tid:
            tid = actor
        card = build_info_card(tid, chat_id)
        markup = build_info_markup(actor, tid, chat_id)
        if chat.type == "private":
            await msg.reply_text(card, parse_mode=ParseMode.HTML, reply_markup=markup)
        else:
            sent = await try_dm(context, actor, card, reply_markup=markup)
            if sent:
                await msg.reply_text("📩 Подробное досье и кнопки отправлены тебе в личку!")
            else:
                await msg.reply_text(
                    f"Открой {esc(BOT_NAME)} в ЛС и нажми START.",
                    parse_mode=ParseMode.HTML,
                    reply_markup=await dm_open_bot_markup(context, "info"),
                )
        return True

    if low in ("профиль", "мой профиль"):
        tid = user.id
        msg_t, msg_w, msg_tot = db.get_user_message_counts(tid, local_now())
        rank = db.get_rank(tid)
        warns = db.fetchone("SELECT COUNT(*) AS c FROM warnings WHERE user_id=? AND active=1", (tid,))["c"]
        await msg.reply_text(
            f"👤 <b>ПРОФИЛЬ — {user_link(tid, user.full_name)}</b>\n"
            f"🎖 Ранг: <b>{rank}</b> — {rank_badge(rank)}\n"
            f"💬 Сообщения: сегодня <b>{msg_t}</b> | 7д <b>{msg_w}</b> | всего <b>{msg_tot}</b>\n"
            f"⚠️ Варны: <b>{warns}</b>",
            parse_mode=ParseMode.HTML,
        )
        return True

    if low in ("чат инфо", "инфа чата"):
        if not chat_id:
            return False
        row = db.ensure_chat(chat_id, chat.title or "", chat.type)
        members = "?"
        try:
            members = str(await context.bot.get_chat_member_count(chat_id))
        except Exception:
            pass
        today_m = db.fetchone("SELECT COUNT(*) AS c FROM message_events WHERE chat_id=? AND day_key=?", (chat_id, local_now().strftime("%Y-%m-%d")))["c"]
        await msg.reply_text(
            f"💬 <b>ИНФО О ЧАТЕ</b>\n"
            f"Название: <b>{esc(chat.title)}</b>\nID: <code>{chat_id}</code>\n"
            f"Участников: <b>{members}</b> | Сообщений сегодня: <b>{today_m}</b>\n"
            f"Варны лимит: <b>{row['warn_limit']}</b> → {row['warn_action']}\n"
            f"Флуд: {'✅' if row['automod_flood'] else '❌'} | Ссылки: {'✅' if row['automod_links'] else '❌'} | "
            f"Капс: {'✅' if row['automod_caps'] else '❌'} | Слова: {'✅' if row['automod_words'] else '❌'}",
            parse_mode=ParseMode.HTML,
        )
        return True

    if cmd == "история":
        if not db.is_allowed(actor, "info"):
            await msg.reply_text("⛔ Нет права.")
            return True
        tid, tname, _ = _parse_user_and_rest(update, args)
        if not tid:
            tid, tname = actor, user.full_name
        txt = build_history_text(tid, tname)
        if chat.type == "private":
            await msg.reply_text(txt, parse_mode=ParseMode.HTML)
        elif await try_dm(context, actor, txt):
            await msg.reply_text("📩 История отправлена в ЛС.")
        else:
            await msg.reply_text("Сначала нажми /start в ЛС бота.")
        return True

    if cmd == "заметка":
        if not db.is_allowed(actor, "notes"):
            await msg.reply_text("⛔ Нет права.")
            return True
        tid, tname, rest = _parse_user_and_rest(update, args)
        ntext = " ".join(rest).strip()
        if not tid or not ntext:
            await msg.reply_text("Ответь на сообщение: <code>заметка текст</code>", parse_mode=ParseMode.HTML)
            return True
        db.execute("INSERT INTO user_notes(user_id, author_id, text, created_at) VALUES (?, ?, ?, ?)", (tid, actor, ntext[:300], utc_iso()))
        await msg.reply_text(f"📝 Заметка для {user_link(tid, tname)} сохранена.", parse_mode=ParseMode.HTML)
        return True

    if low in ("ид", "айди"):
        target = msg.reply_to_message.from_user if msg.reply_to_message else None
        out = [f"🆔 Твой ID: <code>{actor}</code>"]
        if chat_id:
            out.append(f"💬 ID чата: <code>{chat_id}</code>")
        if target:
            out.append(f"👤 ID {esc(target.full_name)}: <code>{target.id}</code>")
        await msg.reply_text("\n".join(out), parse_mode=ParseMode.HTML)
        return True

    if low in ("команды", "помощь", "хелп", "ирис"):
        from handlers.basic import build_help_text
        await msg.reply_text(build_help_text(), parse_mode=ParseMode.HTML)
        return True

    if low == "панель":
        from handlers.basic import build_admin_panel_markup, build_admin_panel_text
        if db.get_rank(actor) < 1:
            await msg.reply_text("⛔ Панель доступна только персоналу.")
            return True
        t, m = build_admin_panel_text(actor), build_admin_panel_markup(actor)
        if chat.type == "private":
            await msg.reply_text(t, parse_mode=ParseMode.HTML, reply_markup=m)
        elif await try_dm(context, actor, t, reply_markup=m):
            await msg.reply_text("📩 Админ-панель отправлена в ЛС.")
        else:
            await msg.reply_text("Сначала нажми /start в ЛС бота.")
        return True

    return False
