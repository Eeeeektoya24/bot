"""Basic commands, help menu, and Admin DM dashboard panel."""

from __future__ import annotations

import asyncio
from datetime import timedelta

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from config import BOT_NAME, TIMEZONE_NAME
from database import db
from utils import esc, local_now, rank_badge, track_update, try_dm


def build_admin_panel_text(user_id: int) -> str:
    now = local_now()
    today_key = now.strftime("%Y-%m-%d")
    users_count = db.fetchone("SELECT COUNT(*) AS c FROM users WHERE is_bot=0")["c"]
    chats_count = db.fetchone("SELECT COUNT(*) AS c FROM chats")["c"]
    staff_count = len(db.list_staff_ids(min_rank=1))
    creators_count = len(db.get_creator_ids())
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
        f"👮 Персонал: <b>{staff_count}</b> (Создателей: <b>{creators_count}</b>)\n"
        f"📨 Открытых тикетов: <b>{open_tickets}</b>\n\n"
        f"Служебный чат: {'✅ настроен' if staff_chat else '⚠️ не задан (/setstaffchat)'}\n"
        f"Лог-чат: {'✅ настроен' if log_chat else '⚠️ fallback → служебный (/setlogchat)'}"
    )


def build_admin_panel_markup(user_id: int) -> InlineKeyboardMarkup:
    rank = db.get_rank(user_id)
    rows = [
        [
            InlineKeyboardButton("👥 Персонал", callback_data="pnl:staff"),
            InlineKeyboardButton("📊 Графики (PNG)", callback_data="pnl:graphs"),
        ],
        [
            InlineKeyboardButton("📨 Тикеты", callback_data="pnl:tickets"),
            InlineKeyboardButton("🛡️ Автомод / Чаты", callback_data="pnl:chats"),
        ],
        [
            InlineKeyboardButton("📋 Последние логи", callback_data="pnl:logs"),
        ],
    ]
    if rank == 6:
        rows.append([
            InlineKeyboardButton("⚙️ Права рангов", callback_data="pnl:perms"),
            InlineKeyboardButton("👑 Создатели", callback_data="pnl:creators"),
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
            InlineKeyboardButton("🌱 Ферма", callback_data="menu:farm"),
        ],
        [
            InlineKeyboardButton("🎮 Игры", callback_data="menu:games"),
            InlineKeyboardButton("📖 Все команды", callback_data="menu:help"),
        ],
    ]
    if rank >= 1:
        kb.insert(0, [InlineKeyboardButton("🛡 Открыть Админ-Панель", callback_data="pnl:home")])

    await update.message.reply_text(
        f"🚀 <b>Добро пожаловать в {esc(BOT_NAME)}!</b>\n\n"
        "Полноценный админ-бот (в стиле <b>Iris</b>, ранги <b>1–6</b>) "
        "для управления чатами, персоналом, автомодерацией, тикетами и PNG-графиками.\n\n"
        f"Ваша роль: <b>[{rank}]</b> {rank_badge(rank)}\n"
        f"Ваш ID: <code>{user.id}</code>\n\n"
        "• Работают обычные русские команды без <code>/</code>: <code>повысить 1</code>, <code>понизить</code>, <code>разжаловать</code>, <code>мут 2ч</code>, <code>варн</code>, <code>бан</code>, <code>кто админ</code>, <code>инфо</code>\n"
        "• /panel — интерактивная админ-панель (в ЛС)\n"
        "• /help или <code>команды</code> — полный список команд",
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
        f"📖 <b>{esc(BOT_NAME)} — СПРАВКА (РАНГИ 1–6, IRIS-СТИЛЬ)</b>\n\n"
        "<b>👥 Персонал и ранги (можно без /):</b>\n"
        "• <code>повысить [1-5] [@user]</code> / <code>назначить N</code> — повысить\n"
        "• <code>понизить [@user]</code> — понизить на 1 ранг\n"
        "• <code>разжаловать [@user]</code> / <code>снять</code> — снять до 0\n"
        "• <code>кто админ</code> / <code>админы</code> / <code>кто назначил</code>\n"
        "• <code>модер лог</code> / <code>мой модер лог</code> / <code>твой модер лог</code>\n"
        "• <code>вызов [текст]</code> — созвать весь персонал\n"
        "• <code>права</code> / <code>дк</code> (/permissions) — редактор прав 1–5\n"
        "• <code>дк очистка 3</code> | <code>право 2 автомод вкл/выкл</code>\n"
        "• <b>1</b> Мл.модер • <b>2</b> Модератор • <b>3</b> Ст.модер • <b>4</b> Мл.админ • <b>5</b> Ст.админ • <b>6</b> Создатель\n\n"
        "<b>👑 Создатели (ранг 6 — ТОЛЬКО в ЛС бота!):</b>\n"
        "• /creators | <code>создатели</code>\n"
        "• /addcreator ID/@user | /delcreator ID/@user\n\n"
        "<b>🛡 Модерация (без / или с /):</b>\n"
        "• <code>варн [причина]</code> | <code>снять варн</code> | <code>сброс варнов</code> | <code>варны</code>\n"
        "• <code>варны лимит N</code> | <code>варны действие мут|кик|бан</code>\n"
        "• <code>мут 2 часа причина</code> | <code>размут</code> | <code>бан</code> / <code>чс</code> | <code>разбан</code> | <code>кик</code>\n"
        "• <code>-смс [N]</code> (или реплаем) | <code>+смс</code> (размут реплаем / открыть смс)\n"
        "• <code>-чат</code> / <code>+чат</code> (закрыть / открыть чат) | <code>закреп</code> / <code>откреп</code>\n"
        "• <code>неактив 7 дн</code> | <code>инфо</code> (/info) — досье админу в ЛС с кнопками!\n"
        "• <code>заметка текст</code> | <code>история</code> | <code>профиль</code> | <code>чат инфо</code> | <code>ид</code>\n\n"
        "<b>📜 Правила и автомод:</b>\n"
        "• <code>правила</code> | <code>+правила текст</code> | <code>-правила</code>\n"
        "• <code>+приветствие текст</code> | <code>+слово</code> / <code>-слово</code> / <code>слова</code>\n"
        "• <code>вкл/выкл флуд|ссылки|капс|слова|приветствие|игры</code>\n"
        "• /automod — кнопки автомода | /broadcast текст\n\n"
        "<b>📊 Графики (PNG), тикеты, игры:</b>\n"
        "• /graph [activity|mods|staff|economy] | /stats | /top | /panel\n"
        "• /support | /complaint | /idea | /tickets | /reply ID текст\n"
        "• /farm /plant /water /harvest /sell /shop /buy /daily /work /pay\n"
        "• /quiz /guess /dice /slots /coinflip"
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
    """Creator-only broadcast to registered chats and staff with confirmation preview."""
    track_update(update)
    user = update.effective_user
    if not user or not update.message:
        return
    if not db.is_creator(user.id):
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
