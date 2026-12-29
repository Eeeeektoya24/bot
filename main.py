"""VECTRA BOT — Admin, Moderation, Duty Schedule, Tickets, Charts & Community Bot."""

from __future__ import annotations

import asyncio
import logging

from telegram import BotCommand, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from config import BOT_NAME, BOT_TOKEN, OWNER_ID, TIMEZONE_NAME
from handlers.automod import (
    addword_cmd,
    automod_cmd,
    delword_cmd,
    on_chat_message,
    on_new_members,
    setwarnlimit_cmd,
    setwelcome_cmd,
    warnaction_cmd,
    words_cmd,
)
from handlers.basic import broadcast, get_id, help_command, panel, ping, start
from handlers.callbacks import handle_callback
from handlers.farm import (
    balance_cmd,
    buy_cmd,
    buyplot_cmd,
    daily_cmd,
    farm_cmd,
    farmtop_cmd,
    harvest_cmd,
    plant_cmd,
    pay_cmd,
    sell_cmd,
    shop_cmd,
    water_cmd,
    work_cmd,
)
from handlers.games import coinflip_cmd, dice_cmd, guess_cmd, quiz_cmd, slots_cmd
from handlers.moderation import (
    ban_cmd,
    history_cmd,
    info_cmd,
    kick_cmd,
    lock_cmd,
    mute_cmd,
    note_cmd,
    pin_cmd,
    purge_cmd,
    unban_cmd,
    unlock_cmd,
    unmute_cmd,
    unpin_cmd,
    unwarn_cmd,
    warn_cmd,
    warns_cmd,
)
from handlers.schedule import (
    addshift,
    check_shift_reminders,
    delshift,
    dutyoff,
    dutyon,
    myshift,
    onduty,
    schedule_cmd,
)
from handlers.staff import (
    delstaff,
    demote,
    permissions_cmd,
    promote,
    setperm,
    setstaff,
    staff_cmd,
    staffinfo,
    stafflog,
)
from handlers.stats import chatinfo_cmd, graph_cmd, myreport_cmd, stats_cmd, top_cmd
from handlers.tickets import (
    complaint_cmd,
    idea_cmd,
    reply_ticket_cmd,
    setlogchat,
    setstaffchat,
    support_cmd,
    tickets_cmd,
)

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("vectra")

_reminder_task: asyncio.Task | None = None


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.exception("Unhandled error while handling update %s", update, exc_info=context.error)


async def _reminder_loop(app: Application) -> None:
    while True:
        try:
            await check_shift_reminders(app.bot)
        except Exception:
            logger.exception("Shift reminder loop error")
        await asyncio.sleep(60)


async def post_init(app: Application) -> None:
    global _reminder_task
    commands = [
        BotCommand("start", "Главное меню"),
        BotCommand("panel", "Админ-панель (в ЛС)"),
        BotCommand("info", "Досье пользователя в ЛС"),
        BotCommand("staff", "Состав персонала"),
        BotCommand("schedule", "График дежурств"),
        BotCommand("onduty", "Кто сейчас на смене"),
        BotCommand("dutyon", "Выйти на смену"),
        BotCommand("dutyoff", "Завершить смену"),
        BotCommand("graph", "PNG-графики статистики"),
        BotCommand("stats", "Сводка статистики"),
        BotCommand("tickets", "Активные тикеты"),
        BotCommand("automod", "Настройки автомода"),
        BotCommand("support", "Написать в поддержку"),
        BotCommand("farm", "Ферма"),
        BotCommand("quiz", "Викторина"),
        BotCommand("help", "Полный список команд"),
    ]
    try:
        await app.bot.set_my_commands(commands)
    except Exception:
        logger.warning("Could not register bot commands menu")

    _reminder_task = asyncio.create_task(_reminder_loop(app))
    logger.info("%s initialized (owner=%s, tz=%s)", BOT_NAME, OWNER_ID, TIMEZONE_NAME)


async def post_shutdown(app: Application) -> None:
    global _reminder_task
    if _reminder_task and not _reminder_task.done():
        _reminder_task.cancel()
        try:
            await _reminder_task
        except asyncio.CancelledError:
            pass


def build_application(token: str) -> Application:
    app = (
        Application.builder()
        .token(token)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    command_map = {
        # Basic & Admin DM panel
        "start": start,
        "help": help_command,
        "id": get_id,
        "ping": ping,
        "panel": panel,
        "broadcast": broadcast,
        # Staff & permissions
        "staff": staff_cmd,
        "setstaff": setstaff,
        "delstaff": delstaff,
        "promote": promote,
        "demote": demote,
        "setperm": setperm,
        "permissions": permissions_cmd,
        "stafflog": stafflog,
        "staffinfo": staffinfo,
        # Schedule / shifts
        "schedule": schedule_cmd,
        "addshift": addshift,
        "delshift": delshift,
        "myshift": myshift,
        "onduty": onduty,
        "dutyon": dutyon,
        "dutyoff": dutyoff,
        # Moderation & DM info
        "info": info_cmd,
        "warn": warn_cmd,
        "unwarn": unwarn_cmd,
        "warns": warns_cmd,
        "mute": mute_cmd,
        "unmute": unmute_cmd,
        "ban": ban_cmd,
        "unban": unban_cmd,
        "kick": kick_cmd,
        "purge": purge_cmd,
        "pin": pin_cmd,
        "unpin": unpin_cmd,
        "lock": lock_cmd,
        "unlock": unlock_cmd,
        "note": note_cmd,
        "history": history_cmd,
        # Automod & chat settings
        "automod": automod_cmd,
        "addword": addword_cmd,
        "delword": delword_cmd,
        "words": words_cmd,
        "setwarnlimit": setwarnlimit_cmd,
        "warnaction": warnaction_cmd,
        "setwelcome": setwelcome_cmd,
        # Tickets
        "setstaffchat": setstaffchat,
        "setlogchat": setlogchat,
        "support": support_cmd,
        "complaint": complaint_cmd,
        "idea": idea_cmd,
        "tickets": tickets_cmd,
        "reply": reply_ticket_cmd,
        # Analytics & PNG graphs
        "graph": graph_cmd,
        "stats": stats_cmd,
        "top": top_cmd,
        "chatinfo": chatinfo_cmd,
        "myreport": myreport_cmd,
        # Upgraded Farm
        "farm": farm_cmd,
        "plant": plant_cmd,
        "water": water_cmd,
        "harvest": harvest_cmd,
        "sell": sell_cmd,
        "shop": shop_cmd,
        "buy": buy_cmd,
        "buyplot": buyplot_cmd,
        "daily": daily_cmd,
        "work": work_cmd,
        "balance": balance_cmd,
        "pay": pay_cmd,
        "farmtop": farmtop_cmd,
        # Mini-games
        "quiz": quiz_cmd,
        "guess": guess_cmd,
        "dice": dice_cmd,
        "coinflip": coinflip_cmd,
        "slots": slots_cmd,
    }

    for name, handler in command_map.items():
        app.add_handler(CommandHandler(name, handler))

    app.add_handler(CallbackQueryHandler(handle_callback))
    app.add_handler(MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, on_new_members))
    app.add_handler(
        MessageHandler(
            (filters.TEXT | filters.CAPTION) & ~filters.COMMAND,
            on_chat_message,
        )
    )
    app.add_error_handler(error_handler)
    return app


def main() -> None:
    if not BOT_TOKEN:
        print(
            "\n[!] BOT_TOKEN не задан!\n"
            "1. Скопируй .env.example в .env\n"
            "2. Впиши новый токен от @BotFather в BOT_TOKEN=...\n"
            "3. Запусти снова: python main.py\n"
        )
        raise SystemExit(1)

    app = build_application(BOT_TOKEN)
    print(f"🚀 {BOT_NAME} запущен! (часовой пояс: {TIMEZONE_NAME})")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
