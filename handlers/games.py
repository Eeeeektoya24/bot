"""Upgraded mini-games: spoiler-free inline Quiz, Guess, Dice, Slots, Coinflip."""

from __future__ import annotations

import random

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from database import db
from utils import esc, is_group_chat, track_update

QUIZ_QUESTIONS: list[tuple[str, list[str], int]] = [
    ("Сколько будет 7 × 8?", ["54", "56", "64", "48"], 1),
    ("Какая планета самая большая в Солнечной системе?", ["Марс", "Сатурн", "Юпитер", "Земля"], 2),
    ("Сколько дней в високосном году?", ["364", "365", "366", "367"], 2),
    ("Какая река самая длинная в мире (классически)?", ["Амазонка", "Нил", "Миссисипи", "Волга"], 1),
    ("Какой язык программирования создал Гвидо ван Россум?", ["Java", "Python", "C++", "Ruby"], 1),
    ("Столица Казахстана?", ["Алматы", "Астана", "Шымкент", "Караганда"], 1),
    ("Сколько байт в одном килобайте (по IEC / двоичной системе)?", ["1000", "1024", "512", "2048"], 1),
    ("Какой химический символ у золота?", ["Ag", "Gd", "Au", "Go"], 2),
    ("Сколько сторон у правильного октаэдра (граней)?", ["6", "8", "10", "12"], 1),
    ("В каком году вышла первая версия Telegram?", ["2011", "2013", "2015", "2017"], 1),
    ("Какой океан самый глубокий?", ["Индийский", "Атлантический", "Тихий", "Северный Ледовитый"], 2),
    ("Сколько минут в одних сутках?", ["1240", "1440", "1480", "1600"], 1),
    ("Какая команда Git отправляет локальные коммиты на сервер?", ["git pull", "git push", "git merge", "git init"], 1),
    ("Кто написал «Войну и мир»?", ["Достоевский", "Толстой", "Чехов", "Пушкин"], 1),
    ("Сколько будет 2 в 10-й степени?", ["512", "1000", "1024", "2048"], 2),
    ("Какой протокол работает поверх шифрования TLS для веба?", ["FTP", "HTTP", "HTTPS", "SSH"], 2),
    ("Какой самый твёрдый природный минерал?", ["Кварц", "Рубин", "Алмаз", "Топаз"], 2),
    ("Столица Японии?", ["Осака", "Киото", "Токио", "Саппоро"], 2),
    ("Какая СУБД используется в этом боте по умолчанию?", ["MongoDB", "SQLite", "Redis", "Oracle"], 1),
    ("Сколько секунд в одном часе?", ["360", "1800", "3600", "7200"], 2),
]

ACTIVE_QUIZZES: dict[str, dict] = {}


def _fun_allowed(update: Update) -> bool:
    if not is_group_chat(update):
        return True
    chat = db.ensure_chat(update.effective_chat.id, update.effective_chat.title or "")
    return bool(chat["fun_enabled"])


def _parse_bet(args: list[str] | None, uid: int, default_bet: int = 50) -> tuple[int | None, str | None]:
    if not args:
        bet = default_bet
    else:
        try:
            bet = int(args[0])
        except ValueError:
            return None, "Ставка должна быть числом."
    if bet < 10 or bet > 5000:
        return None, "Ставка должна быть от 10 до 5000 монет."
    data = db.ensure_farm(uid)
    if data["money"] < bet:
        return None, f"Недостаточно монет (баланс: {data['money']})."
    return bet, None


async def quiz_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Spoiler-free interactive quiz using inline buttons + coin reward!"""
    track_update(update)
    if not _fun_allowed(update):
        return
    uid = update.effective_user.id
    q_idx = random.randrange(len(QUIZ_QUESTIONS))
    question, options, correct_idx = QUIZ_QUESTIONS[q_idx]
    token = f"{uid}_{random.randint(10000, 99999)}"
    ACTIVE_QUIZZES[token] = {"owner": uid, "correct": correct_idx, "done": False, "q_idx": q_idx}
    # Keep dictionary bounded
    if len(ACTIVE_QUIZZES) > 500:
        oldest = next(iter(ACTIVE_QUIZZES))
        ACTIVE_QUIZZES.pop(oldest, None)

    kb = []
    for i, opt in enumerate(options):
        kb.append([InlineKeyboardButton(f"{i + 1}. {opt}", callback_data=f"qz:{token}:{i}")])
    await update.message.reply_text(
        f"🧠 <b>VECTRA QUIZ</b>\n\n{esc(question)}\n\n<i>Награда: +75 монет и +15 XP</i>",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(kb),
    )


async def guess_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not _fun_allowed(update):
        return
    uid = update.effective_user.id
    state = context.user_data.get("guess_state")
    if not context.args:
        if state is None:
            context.user_data["guess_state"] = {"num": random.randint(1, 20), "tries": 5}
            return await update.message.reply_text(
                "🎲 Я загадал число от <b>1 до 20</b>! У тебя <b>5</b> попыток.\nПиши: <code>/guess ЧИСЛО</code>",
                parse_mode=ParseMode.HTML,
            )
        return await update.message.reply_text(
            f"Игра уже идёт! Осталось попыток: <b>{state['tries']}</b>. Пиши <code>/guess ЧИСЛО</code>",
            parse_mode=ParseMode.HTML,
        )

    if state is None:
        state = {"num": random.randint(1, 20), "tries": 5}
        context.user_data["guess_state"] = state
    try:
        val = int(context.args[0])
    except ValueError:
        return await update.message.reply_text("Введи число от 1 до 20.")

    state["tries"] -= 1
    if val == state["num"]:
        reward = 60 + state["tries"] * 20
        context.user_data.pop("guess_state", None)
        db.add_farm_reward(uid, money=reward, xp=20, won_game=True)
        return await update.message.reply_text(
            f"🎉 Угадал число <b>{val}</b>! Награда: <b>+{reward}</b> монет и +20 XP!",
            parse_mode=ParseMode.HTML,
        )
    if state["tries"] <= 0:
        ans = state["num"]
        context.user_data.pop("guess_state", None)
        return await update.message.reply_text(f"💥 Попытки закончились! Было загадано число <b>{ans}</b>.", parse_mode=ParseMode.HTML)

    hint = "⬆️ Больше!" if val < state["num"] else "⬇️ Меньше!"
    await update.message.reply_text(f"{hint} (Осталось попыток: {state['tries']})")


async def dice_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not _fun_allowed(update):
        return
    uid = update.effective_user.id
    bet, err = _parse_bet(context.args, uid)
    if err:
        return await update.message.reply_text(err)
    player = random.randint(1, 6)
    bot_roll = random.randint(1, 6)
    if player > bot_roll:
        db.add_farm_reward(uid, money=bet, xp=10, won_game=True)
        res = f"🏆 Победа! <b>+{bet}</b> монет"
    elif player < bot_roll:
        db.execute("UPDATE farm SET money=money-? WHERE user_id=?", (bet, uid))
        res = f"😔 Проигрыш! <b>-{bet}</b> монет"
    else:
        res = "🤝 Ничья! Монеты остались при тебе."
    await update.message.reply_text(
        f"🎲 <b>КУБИКИ</b>\nТы: <b>{player}</b> | Бот: <b>{bot_roll}</b>\n{res}",
        parse_mode=ParseMode.HTML,
    )


async def coinflip_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not _fun_allowed(update):
        return
    uid = update.effective_user.id
    if not context.args or context.args[0].lower() not in ("орел", "орёл", "решка", "o", "r", "h", "t"):
        return await update.message.reply_text(
            "Использование: <code>/coinflip орел|решка [ставка]</code>",
            parse_mode=ParseMode.HTML,
        )
    pick_raw = context.args[0].lower()
    pick = "орёл" if pick_raw in ("орел", "орёл", "o", "h") else "решка"
    bet, err = _parse_bet(context.args[1:], uid)
    if err:
        return await update.message.reply_text(err)
    flipped = random.choice(["орёл", "решка"])
    if flipped == pick:
        db.add_farm_reward(uid, money=bet, xp=8, won_game=True)
        res = f"🎉 Выпало «{flipped}» — <b>+{bet}</b> монет!"
    else:
        db.execute("UPDATE farm SET money=money-? WHERE user_id=?", (bet, uid))
        res = f"😔 Выпало «{flipped}» — <b>-{bet}</b> монет."
    await update.message.reply_text(f"🪙 <b>МОНЕТКА</b>\n{res}", parse_mode=ParseMode.HTML)


async def slots_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not _fun_allowed(update):
        return
    uid = update.effective_user.id
    bet, err = _parse_bet(context.args, uid)
    if err:
        return await update.message.reply_text(err)
    symbols = ["🍒", "🍋", "🍉", "⭐", "💎"]
    weights = [30, 26, 22, 15, 7]
    r1, r2, r3 = random.choices(symbols, weights=weights, k=3)
    line = f"[ {r1} | {r2} | {r3} ]"
    if r1 == r2 == r3:
        mult = 8 if r1 == "💎" else (5 if r1 == "⭐" else 3)
        win = bet * mult
        db.add_farm_reward(uid, money=win, xp=25, won_game=True)
        res = f"🎰 ДЖЕКПОТ ×{mult}! <b>+{win}</b> монет!"
    elif r1 == r2 or r2 == r3 or r1 == r3:
        win = max(1, bet // 2)
        db.add_farm_reward(uid, money=win, xp=5)
        res = f"✨ Пара! <b>+{win}</b> монет."
    else:
        db.execute("UPDATE farm SET money=money-? WHERE user_id=?", (bet, uid))
        res = f"💨 Мимо! <b>-{bet}</b> монет."
    await update.message.reply_text(f"🎰 <b>СЛОТЫ</b>\n{line}\n{res}", parse_mode=ParseMode.HTML)
