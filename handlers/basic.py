"""Basic commands, help menu, and Admin DM dashboard panel."""

from __future__ import annotations

import asyncio
from datetime import timedelta

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from config import BOT_NAME, OWNER_ID, TIMEZONE_NAME
from database import db
from utils import esc, local_now, rank_badge, scheduled_staff_now, track_update, try_dm


def build_admin_panel_text(user_id: int) -> str:
    now = local_now()
    today_key = now.strftime("%Y-%m-%d")
    users_count = db.fetchone("SELECT COUNT(*) AS c FROM users WHERE is_bot=0")["c"]
    chats_count = db.fetchone("SELECT COUNT(*) AS c FROM chats")["c"]
    staff_count = len(db.list_staff_ids(min_rank=1))
    on_duty_active = len(db.get_all_active_duty())
    on_duty_sched = len(scheduled_staff_now(now))
    open_tickets = db.fetchone("SELECT COUNT(*) AS c FROM tickets WHERE status IN ('open', 'claimed')")["c"]
    msgs_today = db.fetchone("SELECT COUNT(*) AS c FROM message_events WHERE day_key=?", (today_key,))["c"]
    mods_today = db.fetchone("SELECT COUNT(*) AS c FROM mod_logs WHERE day_key=?", (today_key,))["c"]
    rank = db.get_rank(user_id)

    staff_chat = db.get_setting("staff_chat")
    log_chat = db.get_setting("log_chat")

    return (
        f"🛡 <b>{esc(BOT_NAME)} — АДМИН-ПАНЕЛЬ</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"Ваша роль: {rank_badge(rank)}\n"
        f"Часовой пояс: <code>{esc(TIMEZONE_NAME)}</code> ({now.strftime('%H:%M')})\n\n"
        f"👥 Пользователей в базе: <b>{users_count}</b> | Чатов: <b>{chats_count}</b>\n"
        f"💬 Сообщений сегодня: <b>{msgs_today}</b> | Мод. действий: <b>{mods_today}</b>\n"
        f"👮 Персонал: <b>{staff_count}</b> | На смене: <b>{on_duty_active}</b> (по графику: {on_duty_sched})\n"
        f"📨 Открытых тикетов: <b>{open_tickets}</b>\n\n"
        f"Служебный чат: {'✅ настроен' if staff_chat else '⚠️ не задан (/setstaffchat)'}\n"
        f"Лог-чат: {'✅ настроен' if log_chat else '⚠️ fallback → служебный (/setlogchat)'}"
    )


def build_admin_panel_markup(user_id: int) -> InlineKeyboardMarkup:
    rank = db.get_rank(user_id)
    rows = [
        [
            InlineKeyboardButton("👥 Персонал", callback_data="pnl:staff"),
            InlineKeyboardButton("📅 График смен", callback_data="pnl:schedule"),
        ],
        [
            InlineKeyboardButton("📊 Графики (PNG)", callback_data="pnl:graphs"),
            InlineKeyboardButton("📨 Тикеты", callback_data="pnl:tickets"),
        ],
        [
            InlineKeyboardButton("🛡️ Автомод / Чаты", callback_data="pnl:chats"),
            InlineKeyboardButton("📋 Последние логи", callback_data="pnl:logs"),
        ],
    ]
    if rank >= 1:
        active = db.get_active_duty(user_id)
        duty_btn = (
            InlineKeyboardButton("🔴 Завершить смену", callback_data="pnl:duty_off")
            if active
            else InlineKeyboardButton("🟢 Выйти на смену", callback_data="pnl:duty_on")
        )
        rows.append([duty_btn])
    if rank == 5:
        rows.append([
            InlineKeyboardButton("⚙️ Права рангов", callback_data="pnl:perms"),
        ])
    rows.append([InlineKeyboardButton("🔄 Обновить панель", callback_data="pnl:home")])
    return InlineKeyboardMarkup(rows)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    user = update.effective_user
    if not user or not update.message:
        return
    rank = db.get_rank(user.id)
    kb = [
        [
            InlineKeyboardButton("📊 Графики", callback_data="pnl:graphs"),
            InlineKeyboardButton("📅 График смен", callback_data="pnl:schedule"),
        ],
        [
            InlineKeyboardButton("🌱 Ферма", callback_data="menu:farm"),
            InlineKeyboardButton("🎮 Игры", callback_data="menu:games"),
        ],
        [
            InlineKeyboardButton("📖 Все команды", callback_data="menu:help"),
        ],
    ]
    if rank >= 1:
        kb.insert(0, [InlineKeyboardButton("🛡 Открыть Админ-Панель", callback_data="pnl:home")])

    await update.message.reply_text(
        f"🚀 <b>Добро пожаловать в {esc(BOT_NAME)}!</b>\n\n"
        "Полноценный админ-бот для управления чатами, персоналом, сменами, "
        "автомодерацией, тикетами и визуальными PNG-графиками.\n\n"
        f"Ваша роль: {rank_badge(rank)}\n"
        f"Ваш ID: <code>{user.id}</code>\n\n"
        "• /panel — интерактивная админ-панель (в ЛС)\n"
        "• /info — досье пользователя прямо админу в ЛС с кнопками\n"
        "• /schedule и /onduty — график дежурств персонала\n"
        "• /graph — тёмные PNG-графики активности, модерации и KPI\n"
        "• /help — полный список команд",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(kb),
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not update.message:
        return
    await update.message.reply_text(
        build_help_text(),
        parse_mode=ParseMode.HTML,
    )


def build_help_text() -> str:
    return (
        f"📖 <b>{esc(BOT_NAME)} — СПРАВКА ПО КОМАНДАМ</b>\n\n"
        "<b>🛡 Модерация и досье:</b>\n"
        "• /info [ID/@user или реплай] — полное досье админу в ЛС + кнопки действий\n"
        "• /warn [реплай/ID] [причина] — варн (авто-наказание при лимите!)\n"
        "• /unwarn [реплай/ID] — снять последний варн\n"
        "• /warns [реплай/ID] — список активных варнов\n"
        "• /mute [реплай/ID] [время: 30m/2h/1d] [причина] — мут\n"
        "• /unmute [реплай/ID] — снять мут\n"
        "• /ban [реплай/ID] [причина] | /unban ID\n"
        "• /kick [реплай/ID] [причина]\n"
        "• /purge [число] — удалить последние сообщения\n"
        "• /pin [реплай] | /unpin | /lock | /unlock\n"
        "• /note [реплай/ID] текст | /history [реплай/ID]\n\n"
        "<b>👥 Персонал и права:</b>\n"
        "• /panel — админ-панель с кнопками (в ЛС)\n"
        "• /staff — состав, ранги и статус смены\n"
        "• /setstaff ID/@user РАНГ [титул] — назначить\n"
        "• /promote / /demote [реплай/ID]\n"
        "• /delstaff ID/@user — снять с должности\n"
        "• /permissions — интерактивная сетка прав (Создатель)\n"
        "• /setperm РАНГ ДЕЙСТВИЕ on/off | /stafflog\n\n"
        "<b>📅 График дежурств (смены):</b>\n"
        "• /schedule — недельный график + PNG-карта покрытия\n"
        "• /addshift ID дн HH:MM HH:MM [роль] — добавить смену\n"
        "• /delshift ID_СМЕНЫ — удалить смену\n"
        "• /onduty — кто сейчас на смене и по графику\n"
        "• /myshift — мои смены | /dutyon | /dutyoff\n\n"
        "<b>📊 Аналитика и графики (PNG):</b>\n"
        "• /graph [activity|mods|staff|schedule|economy] [дни]\n"
        "• /stats [дни] | /top | /chatinfo | /myreport\n\n"
        "<b>🤖 Автомод и настройки чата:</b>\n"
        "• /automod — кнопки включения антифлуда/ссылок/капса/слов\n"
        "• /addword слово | /delword слово | /words\n"
        "• /setwarnlimit N | /warnaction mute|kick|ban\n"
        "• /setwelcome текст | /setstaffchat | /setlogchat\n"
        "• /broadcast текст — рассылка (только Создатель)\n\n"
        "<b>📨 Тикеты и обращения:</b>\n"
        "• /support текст | /complaint текст | /idea текст\n"
        "• /tickets — список открытых тикетов с кнопками\n"
        "• /reply ID_ТИКЕТА текст — ответить пользователю\n\n"
        "<b>🌱 Ферма и игры:</b>\n"
        "• /farm /plant /water /harvest /sell /shop /buy /buyplot\n"
        "• /daily /work /pay /balance /farmtop\n"
        "• /quiz /guess /dice /slots /coinflip\n"
        "• /id /ping"
    )


async def get_id(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not update.message or not update.effective_user:
        return
    user = update.effective_user
    chat = update.effective_chat
    target = update.message.reply_to_message.from_user if update.message.reply_to_message else None
    lines = [f"🆔 Ваш ID: <code>{user.id}</code>"]
    if chat and chat.type != "private":
        lines.append(f"💬 ID чата: <code>{chat.id}</code>")
    if target:
        lines.append(f"👤 ID {esc(target.full_name)}: <code>{target.id}</code>")
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


async def ping(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not update.message:
        return
    t0 = local_now()
    msg = await update.message.reply_text("🏓 Проверка...")
    dt_ms = int((local_now() - t0).total_seconds() * 1000)
    await msg.edit_text(f"🏓 Понг! Задержка: <b>{dt_ms} мс</b>", parse_mode=ParseMode.HTML)


async def panel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    user = update.effective_user
    if not user or not update.message:
        return
    if db.get_rank(user.id) < 1:
        await update.message.reply_text("⛔ Админ-панель доступна только персоналу.")
        return

    text = build_admin_panel_text(user.id)
    markup = build_admin_panel_markup(user.id)

    if update.effective_chat and update.effective_chat.type == "private":
        await update.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)
    else:
        sent = await try_dm(context, user.id, text, reply_markup=markup)
        if sent:
            await update.message.reply_text("📩 Админ-панель отправлена тебе в личные сообщения.")
        else:
            await update.message.reply_text(
                "Не удалось отправить панель в ЛС. Сначала открой бота и нажми /start."
            )


async def broadcast(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Owner-only broadcast to registered chats and staff with confirmation preview."""
    track_update(update)
    user = update.effective_user
    if not user or not update.message:
        return
    if not (OWNER_ID and user.id == OWNER_ID):
        await update.message.reply_text("⛔ Только Создатель может делать рассылку.")
        return
    raw = update.message.text.partition(" ")[2].strip()
    if not raw:
        await update.message.reply_text(
            "Использование: <code>/broadcast Текст объявления</code>",
            parse_mode=ParseMode.HTML,
        )
        return
    context.user_data["pending_broadcast"] = raw
    chats = db.fetchall("SELECT chat_id FROM chats")
    staff = db.list_staff_ids(min_rank=1)
    kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(f"📢 В чаты ({len(chats)})", callback_data="bc:chats"),
            InlineKeyboardButton(f"👮 Персоналу ({len(staff)})", callback_data="bc:staff"),
        ],
        [
            InlineKeyboardButton("🚀 Везде", callback_data="bc:all"),
            InlineKeyboardButton("❌ Отмена", callback_data="bc:cancel"),
        ],
    ])
    await update.message.reply_text(
        f"📨 <b>Подтверждение рассылки</b>\n\n{esc(raw)}\n\nКуда отправить?",
        parse_mode=ParseMode.HTML,
        reply_markup=kb,
    )


async def execute_broadcast(context: ContextTypes.DEFAULT_TYPE, scope: str, text: str) -> tuple[int, int]:
    targets: list[int] = []
    if scope in ("chats", "all"):
        targets.extend(int(r["chat_id"]) for r in db.fetchall("SELECT chat_id FROM chats"))
    if scope in ("staff", "all"):
        for uid in db.list_staff_ids(min_rank=1):
            if uid not in targets:
                targets.append(uid)

    ok = 0
    fail = 0
    formatted = f"📢 <b>ОБЪЯВЛЕНИЕ {esc(BOT_NAME)}</b>\n\n{esc(text)}"
    for cid in targets:
        try:
            await context.bot.send_message(cid, formatted, parse_mode=ParseMode.HTML)
            ok += 1
        except Exception:
            fail += 1
        await asyncio.sleep(0.05)
    return ok, fail
