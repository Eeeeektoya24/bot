"""Unified inline CallbackQuery router for VECTRA BOT."""

from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from config import OWNER_ID
from database import db, utc_iso
from handlers.automod import build_automod_view
from handlers.basic import (
    build_admin_panel_markup,
    build_admin_panel_text,
    build_help_text,
    execute_broadcast,
)
from handlers.farm import (
    build_farm_text,
    build_shop_text,
    harvest_ready_plots,
    plant_seed_for_user,
    sell_all_crops,
    water_plots,
)
from handlers.games import ACTIVE_QUIZZES, QUIZ_QUESTIONS
from handlers.moderation import apply_warn, build_history_text
from handlers.schedule import build_onduty_text, build_schedule_text, schedule_markup
from handlers.staff import build_permissions_view, build_staff_list_text
from handlers.stats import graphs_menu_markup, send_chart_by_kind
from handlers.tickets import build_ticket_text, build_tickets_list_text, ticket_markup
from utils import (
    build_info_card,
    build_info_markup,
    esc,
    format_duration_min,
    format_local_dt,
    full_permissions,
    muted_permissions,
    send_log,
    try_dm,
    until_utc,
    user_link,
)


async def _safe_edit(query, text: str, reply_markup: InlineKeyboardMarkup | None = None) -> None:
    try:
        await query.edit_message_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=reply_markup,
            disable_web_page_preview=True,
        )
    except Exception:
        await query.message.reply_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=reply_markup,
            disable_web_page_preview=True,
        )


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.data:
        return
    data = query.data
    user = query.from_user
    uid = user.id

    # ------------------
    # Menus
    # ------------------
    if data == "menu:help":
        await query.answer()
        return await _safe_edit(query, build_help_text())
    if data == "menu:farm":
        await query.answer()
        text, markup = build_farm_text(uid)
        return await _safe_edit(query, text, markup)
    if data == "menu:games":
        await query.answer()
        return await _safe_edit(
            query,
            "🎮 <b>МИНИ-ИГРЫ VECTRA</b>\n\n"
            "• /quiz — викторина с кнопками (без спойлеров! +75 монет)\n"
            "• /guess — угадай число от 1 до 20\n"
            "• /dice [ставка] — кубики против бота\n"
            "• /coinflip орел|решка [ставка] — монетка\n"
            "• /slots [ставка] — слоты с джекпотом ×8!",
        )

    # ------------------
    # Admin Panel
    # ------------------
    if data.startswith("pnl:"):
        if db.get_rank(uid) < 1 and data not in ("pnl:graphs", "pnl:schedule"):
            return await query.answer("⛔ Только для персонала.", show_alert=True)
        action = data.split(":", 1)[1]
        if action == "home":
            await query.answer()
            return await _safe_edit(query, build_admin_panel_text(uid), build_admin_panel_markup(uid))
        if action == "staff":
            await query.answer()
            return await _safe_edit(
                query,
                build_staff_list_text(),
                InlineKeyboardMarkup([[InlineKeyboardButton("◀️ Назад", callback_data="pnl:home")]]),
            )
        if action == "schedule":
            await query.answer()
            return await _safe_edit(query, build_schedule_text(), schedule_markup())
        if action == "graphs":
            await query.answer()
            return await _safe_edit(
                query,
                "📊 <b>ВИЗУАЛЬНЫЕ ГРАФИКИ (PNG)</b>\nВыбери график для генерации:",
                graphs_menu_markup(0),
            )
        if action == "tickets":
            if not db.is_allowed(uid, "tickets"):
                return await query.answer("⛔ Нет доступа к тикетам.", show_alert=True)
            await query.answer()
            text, markup = build_tickets_list_text()
            return await _safe_edit(query, text, markup)
        if action == "chats":
            if not db.is_allowed(uid, "automod"):
                return await query.answer("⛔ Нет доступа к автомоду.", show_alert=True)
            await query.answer()
            chats = db.fetchall("SELECT chat_id, title FROM chats ORDER BY last_activity DESC LIMIT 10")
            if not chats:
                return await _safe_edit(
                    query,
                    "Бот ещё не добавлен ни в одну группу.",
                    InlineKeyboardMarkup([[InlineKeyboardButton("◀️ Назад", callback_data="pnl:home")]]),
                )
            kb = [
                [InlineKeyboardButton(f"💬 {c['title'] or c['chat_id']}", callback_data=f"am:open:{c['chat_id']}")]
                for c in chats
            ]
            kb.append([InlineKeyboardButton("◀️ Назад", callback_data="pnl:home")])
            return await _safe_edit(query, "Выбери чат для настройки:", InlineKeyboardMarkup(kb))
        if action == "logs":
            await query.answer()
            rows = db.fetchall("SELECT * FROM mod_logs ORDER BY id DESC LIMIT 12")
            if not rows:
                txt = "📋 Логи модерации пока пусты."
            else:
                lines = ["📋 <b>ПОСЛЕДНИЕ ЛОГИ МОДЕРАЦИИ</b>"]
                for r in rows:
                    lines.append(
                        f"• [{format_local_dt(r['created_at'])}] <b>{r['action'].upper()}</b> → "
                        f"{user_link(r['target_id'])} <i>({esc(r['reason'][:45])})</i>"
                    )
                txt = "\n".join(lines)
            return await _safe_edit(
                query, txt, InlineKeyboardMarkup([[InlineKeyboardButton("◀️ Назад", callback_data="pnl:home")]])
            )
        if action == "perms":
            if not (OWNER_ID and uid == OWNER_ID):
                return await query.answer("⛔ Только Создатель.", show_alert=True)
            await query.answer()
            text, markup = build_permissions_view()
            return await _safe_edit(query, text, markup)
        if action == "duty_on":
            ok = db.start_duty(uid)
            await query.answer("🟢 Смена начата!" if ok else "Ты уже на смене!", show_alert=True)
            if ok:
                await send_log(context, f"🟢 {user_link(uid)} <b>вышел(ла) на смену</b>.")
            return await _safe_edit(query, build_admin_panel_text(uid), build_admin_panel_markup(uid))
        if action == "duty_off":
            mins = db.end_duty(uid)
            await query.answer(
                f"🔴 Смена завершена ({format_duration_min(mins)})" if mins else "Ты не на смене.",
                show_alert=True,
            )
            if mins:
                await send_log(context, f"🔴 {user_link(uid)} <b>завершил(а) смену</b> ({format_duration_min(mins)}).")
            return await _safe_edit(query, build_admin_panel_text(uid), build_admin_panel_markup(uid))

    # ------------------
    # Schedule extra button
    # ------------------
    if data == "sch:onduty":
        await query.answer()
        return await _safe_edit(
            query,
            build_onduty_text(),
            InlineKeyboardMarkup([[InlineKeyboardButton("◀️ К графику", callback_data="pnl:schedule")]]),
        )

    # ------------------
    # Permissions Grid (Owner)
    # ------------------
    if data.startswith("prm:"):
        if data == "prm:noop":
            return await query.answer()
        if not (OWNER_ID and uid == OWNER_ID):
            return await query.answer("⛔ Только Создатель.", show_alert=True)
        _, rank_s, act = data.split(":", 2)
        rank = int(rank_s)
        cur = db.fetchone("SELECT enabled FROM permissions WHERE rank=? AND action=?", (rank, act))
        new_val = 0 if (cur and cur["enabled"]) else 1
        db.execute("INSERT OR REPLACE INTO permissions(rank, action, enabled) VALUES (?, ?, ?)", (rank, act, new_val))
        await query.answer(f"Ранг {rank} / {act}: {'✅ Вкл' if new_val else '❌ Выкл'}")
        text, markup = build_permissions_view()
        return await _safe_edit(query, text, markup)

    # ------------------
    # Graphs (PNG)
    # ------------------
    if data.startswith("grp:"):
        parts = data.split(":")
        kind = parts[1]
        if kind not in ("economy", "schedule") and not db.is_allowed(uid, "stats") and db.get_rank(uid) < 1:
            return await query.answer("⛔ Нет доступа к графикам.", show_alert=True)
        days = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 14
        cid = int(parts[3]) if len(parts) >= 4 and parts[3].lstrip("-").isdigit() and int(parts[3]) != 0 else None
        await query.answer("🎨 Рисую PNG-график...")
        return await send_chart_by_kind(query.message, kind, days=days, chat_id=cid)

    # ------------------
    # DM /info inline actions
    # ------------------
    if data.startswith("inf:"):
        _, act, target_s, cid_s = data.split(":", 3)
        target_id = int(target_s)
        chat_id = int(cid_s)
        if act == "ref":
            await query.answer("🔄 Обновлено")
            return await _safe_edit(query, build_info_card(target_id, chat_id), build_info_markup(uid, target_id, chat_id))
        if act == "hist":
            await query.answer()
            return await query.message.reply_text(build_history_text(target_id), parse_mode=ParseMode.HTML)
        if act == "graph":
            await query.answer("📈 Строю график пользователя...")
            return await send_chart_by_kind(query.message, "activity", days=14, user_id=target_id)

        if not db.is_allowed(uid, "punish"):
            return await query.answer("⛔ Нет права на наказания.", show_alert=True)
        if target_id == uid or (db.get_rank(target_id) > 0 and db.get_rank(target_id) >= db.get_rank(uid)):
            return await query.answer("⛔ Нельзя применить к равному или старшему.", show_alert=True)

        target_name = db.get_user_display(target_id)
        if act == "warn":
            res = await apply_warn(context, chat_id, uid, target_id, target_name, "Выдано из /info панели")
            await query.answer("⚠️ Варн выдан!")
            await query.message.reply_text(res, parse_mode=ParseMode.HTML)
        elif act == "unwarn":
            row = db.fetchone("SELECT id FROM warnings WHERE user_id=? AND active=1 ORDER BY id DESC LIMIT 1", (target_id,))
            if not row:
                return await query.answer("Активных варнов нет.", show_alert=True)
            db.execute("UPDATE warnings SET active=0 WHERE id=?", (row["id"],))
            db.log_mod_action(chat_id, target_id, uid, "unwarn", reason="Снято из /info")
            await query.answer("♻️ Варн снят!")
        elif act in ("mute60", "mute1440"):
            if not chat_id:
                return await query.answer("Чат не привязан — используй /mute в группе.", show_alert=True)
            mins = 60 if act == "mute60" else 1440
            try:
                await context.bot.restrict_chat_member(chat_id, target_id, muted_permissions(), until_date=until_utc(mins))
                db.log_mod_action(chat_id, target_id, uid, "mute", reason="Из /info панели", duration_min=mins)
                await query.answer(f"🔇 Мут на {format_duration_min(mins)}!")
            except Exception as exc:
                return await query.answer(f"Ошибка: {str(exc)[:100]}", show_alert=True)
        elif act == "unmute":
            if not chat_id:
                return await query.answer("Чат не привязан.", show_alert=True)
            try:
                await context.bot.restrict_chat_member(chat_id, target_id, full_permissions())
                db.log_mod_action(chat_id, target_id, uid, "unmute", reason="Из /info панели")
                await query.answer("🔊 Мут снят!")
            except Exception as exc:
                return await query.answer(f"Ошибка: {str(exc)[:100]}", show_alert=True)
        elif act == "ban":
            if not chat_id:
                return await query.answer("Чат не привязан.", show_alert=True)
            try:
                await context.bot.ban_chat_member(chat_id, target_id)
                db.log_mod_action(chat_id, target_id, uid, "ban", reason="Из /info панели")
                await query.answer("🚫 Забанен!")
            except Exception as exc:
                return await query.answer(f"Ошибка: {str(exc)[:100]}", show_alert=True)

        return await _safe_edit(query, build_info_card(target_id, chat_id), build_info_markup(uid, target_id, chat_id))

    # ------------------
    # Automod toggles
    # ------------------
    if data.startswith("am:"):
        if not db.is_allowed(uid, "automod"):
            return await query.answer("⛔ Нет доступа.", show_alert=True)
        _, col, cid_s = data.split(":", 2)
        cid = int(cid_s)
        allowed_cols = {"automod_flood", "automod_links", "automod_caps", "automod_words", "welcome_enabled", "fun_enabled"}
        if col == "open":
            await query.answer()
            text, markup = build_automod_view(cid)
            return await _safe_edit(query, text, markup)
        if col not in allowed_cols:
            return await query.answer()
        row = db.ensure_chat(cid)
        new_val = 0 if row[col] else 1
        db.execute(f"UPDATE chats SET {col}=? WHERE chat_id=?", (new_val, cid))
        await query.answer("✅ Включено" if new_val else "❌ Выключено")
        text, markup = build_automod_view(cid)
        return await _safe_edit(query, text, markup)

    # ------------------
    # Tickets workflow
    # ------------------
    if data.startswith("tkt:"):
        parts = data.split(":")
        act = parts[1]
        if act == "noop":
            return await query.answer()
        if not db.is_allowed(uid, "tickets"):
            return await query.answer("⛔ Нет доступа к тикетам.", show_alert=True)
        tid = int(parts[2])
        row = db.fetchone("SELECT * FROM tickets WHERE id=?", (tid,))
        if not row:
            return await query.answer("Тикет не найден.", show_alert=True)
        if act == "open":
            await query.answer()
            return await _safe_edit(query, build_ticket_text(row), ticket_markup(tid, row["status"]))
        if act == "replyhint":
            await query.answer(f"Ответь командой: /reply {tid} текст", show_alert=True)
            return
        if act == "claim":
            db.execute("UPDATE tickets SET status='claimed', claimed_by=?, updated_at=? WHERE id=?", (uid, utc_iso(), tid))
            await query.answer("🙋 Тикет взят в работу!")
        elif act == "close":
            db.execute("UPDATE tickets SET status='closed', claimed_by=COALESCE(claimed_by, ?), replied_by=COALESCE(replied_by, ?), updated_at=? WHERE id=?", (uid, uid, utc_iso(), tid))
            await try_dm(context, int(row["user_id"]), f"✅ Твой тикет <b>#{tid}</b> закрыт администрацией.")
            await query.answer("✅ Тикет закрыт!")
        elif act == "reject":
            db.execute("UPDATE tickets SET status='closed', reply_text='Отклонён', replied_by=?, updated_at=? WHERE id=?", (uid, utc_iso(), tid))
            await try_dm(context, int(row["user_id"]), f"❌ Твой тикет <b>#{tid}</b> отклонён.")
            await query.answer("❌ Отклонён.")
        updated = db.fetchone("SELECT * FROM tickets WHERE id=?", (tid,))
        return await _safe_edit(query, build_ticket_text(updated), ticket_markup(tid, updated["status"]))

    # ------------------
    # Broadcast confirmation (Owner)
    # ------------------
    if data.startswith("bc:"):
        if not (OWNER_ID and uid == OWNER_ID):
            return await query.answer("⛔ Только Создатель.", show_alert=True)
        scope = data.split(":", 1)[1]
        if scope == "cancel":
            context.user_data.pop("pending_broadcast", None)
            await query.answer("Отменено.")
            return await _safe_edit(query, "❌ Рассылка отменена.")
        text = context.user_data.pop("pending_broadcast", None)
        if not text:
            return await query.answer("Текст рассылки устарел.", show_alert=True)
        await query.answer("📢 Отправляю...")
        ok, fail = await execute_broadcast(context, scope, text)
        return await _safe_edit(query, f"✅ Рассылка завершена!\nУспешно: <b>{ok}</b> | Ошибок: <b>{fail}</b>")

    # ------------------
    # Farm quick buttons
    # ------------------
    if data.startswith("frm:"):
        parts = data.split(":")
        act = parts[1]
        if act == "view":
            await query.answer()
            text, markup = build_farm_text(uid)
            return await _safe_edit(query, text, markup)
        if act == "plant":
            _, msg = plant_seed_for_user(uid, parts[2])
            await query.answer(msg.replace("<b>", "").replace("</b>", "").replace("<code>", "").replace("</code>", "")[:180], show_alert=True)
            text, markup = build_farm_text(uid)
            return await _safe_edit(query, text, markup)
        if act == "water":
            cnt = water_plots(uid)
            await query.answer(f"💧 Полито: {cnt}" if cnt else "Нет неполитых грядок.")
            text, markup = build_farm_text(uid)
            return await _safe_edit(query, text, markup)
        if act == "harvest":
            cnt, _, xp = harvest_ready_plots(uid)
            await query.answer(f"🧺 Собрано: {cnt} (+{xp} XP)" if cnt else "Пока ничего не созрело!", show_alert=cnt == 0)
            text, markup = build_farm_text(uid)
            return await _safe_edit(query, text, markup)
        if act == "sell":
            qty, total = sell_all_crops(uid)
            await query.answer(f"💰 Продано {qty} шт. на {total}" if qty else "Склад пуст!", show_alert=qty == 0)
            text, markup = build_farm_text(uid)
            return await _safe_edit(query, text, markup)
        if act == "shop":
            await query.answer()
            return await _safe_edit(
                query,
                build_shop_text(uid),
                InlineKeyboardMarkup([[InlineKeyboardButton("◀️ Назад к ферме", callback_data="frm:view")]]),
            )

    # ------------------
    # Quiz inline answer
    # ------------------
    if data.startswith("qz:"):
        _, token, pick_s = data.split(":", 2)
        state = ACTIVE_QUIZZES.get(token)
        if not state or state["done"]:
            return await query.answer("Эта викторина уже завершена.", show_alert=True)
        if state["owner"] != uid:
            return await query.answer("Отвечать может только тот, кто запустил /quiz!", show_alert=True)
        pick = int(pick_s)
        state["done"] = True
        q, opts, correct_idx = QUIZ_QUESTIONS[state["q_idx"]]
        if pick == correct_idx:
            db.add_farm_reward(uid, money=75, xp=15, won_quiz=True, won_game=True)
            await query.answer("🎉 Правильно! +75 монет")
            await _safe_edit(query, f"🧠 <b>VECTRA QUIZ</b>\n\n{esc(q)}\n\n✅ Верно: <b>{esc(opts[correct_idx])}</b> (+75 монет, +15 XP)")
        else:
            await query.answer("❌ Неправильно!", show_alert=False)
            await _safe_edit(query, f"🧠 <b>VECTRA QUIZ</b>\n\n{esc(q)}\n\n❌ Не угадал. Правильный ответ: <b>{esc(opts[correct_idx])}</b>")
        ACTIVE_QUIZZES.pop(token, None)
        return

    await query.answer()
