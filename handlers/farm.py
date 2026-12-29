"""Upgraded VECTRA FARM with real plot timers, multiple crops, watering boost, and anti-exploit checks."""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from config import (
    CROP_ALIASES,
    CROPS,
    DAILY_REWARD_BASE,
    DAILY_STREAK_BONUS,
    MAX_PLOTS,
    PLOT_BASE_COST,
    WATER_BOOST_RATIO,
    WORK_COOLDOWN_SECONDS,
)
from database import db, utc_iso, utc_now
from utils import esc, format_seconds, is_group_chat, resolve_target, track_update, user_link


def _fun_allowed(update: Update) -> bool:
    if not is_group_chat(update):
        return True
    chat = db.ensure_chat(update.effective_chat.id, update.effective_chat.title or "")
    return bool(chat["fun_enabled"])


def _plot_cost(current_count: int) -> int:
    return PLOT_BASE_COST + max(0, current_count - 3) * 250


def plant_seed_for_user(uid: int, crop_key: str) -> tuple[bool, str]:
    """Plant one seed into an empty plot. Returns (ok, message)."""
    if crop_key not in CROPS:
        return False, "Неизвестная культура. Доступно: " + ", ".join(CROPS.keys())
    data = db.ensure_farm(uid)
    seeds = data["seeds"]
    if seeds.get(crop_key, 0) < 1:
        return False, f"Нет семян «{CROPS[crop_key]['name']}». Купи: <code>/buy {crop_key} 1</code>"
    free_plot = db.fetchone(
        "SELECT * FROM farm_plots WHERE user_id=? AND crop_key IS NULL ORDER BY slot ASC LIMIT 1",
        (uid,),
    )
    if not free_plot:
        return False, "Все грядки заняты! Собери урожай (/harvest) или купи грядку (/buyplot)."

    crop = CROPS[crop_key]
    now = utc_now()
    ready = now + timedelta(seconds=crop["grow_seconds"])
    seeds[crop_key] = seeds.get(crop_key, 0) - 1
    db.save_farm_inventory(uid, seeds, data["crops"])
    db.execute(
        "UPDATE farm_plots SET crop_key=?, planted_at=?, ready_at=?, watered=0 WHERE id=?",
        (crop_key, utc_iso(now), utc_iso(ready), free_plot["id"]),
    )
    return True, (
        f"{crop['emoji']} Посажено: <b>{crop['name']}</b> на грядке #{free_plot['slot']}.\n"
        f"⏳ Созреет через <b>{format_seconds(crop['grow_seconds'])}</b>. (Ускорить поливом: /water)"
    )


def harvest_ready_plots(uid: int) -> tuple[int, dict[str, int], int]:
    """Collect ONLY ripe plots (fixes the infinite harvest bug!). Returns (count, harvested_map, xp)."""
    data = db.ensure_farm(uid)
    now = utc_now()
    plots = db.fetchall("SELECT * FROM farm_plots WHERE user_id=? AND crop_key IS NOT NULL", (uid,))
    harvested: dict[str, int] = {}
    total_xp = 0
    count = 0
    crops = data["crops"]

    for p in plots:
        ready = datetime.fromisoformat(p["ready_at"])
        if ready.tzinfo is None:
            ready = ready.replace(tzinfo=timezone.utc)
        if now >= ready:
            ck = p["crop_key"]
            crops[ck] = crops.get(ck, 0) + 1
            harvested[ck] = harvested.get(ck, 0) + 1
            total_xp += CROPS[ck]["xp"] if ck in CROPS else 10
            count += 1
            db.execute(
                "UPDATE farm_plots SET crop_key=NULL, planted_at=NULL, ready_at=NULL, watered=0 WHERE id=?",
                (p["id"],),
            )

    if count > 0:
        db.save_farm_inventory(uid, data["seeds"], crops)
        db.add_farm_reward(uid, money=0, xp=total_xp)
    return count, harvested, total_xp


def water_plots(uid: int) -> int:
    """Water all unwatered growing plots to speed up remaining time by 30%."""
    db.ensure_farm(uid)
    now = utc_now()
    plots = db.fetchall(
        "SELECT * FROM farm_plots WHERE user_id=? AND crop_key IS NOT NULL AND watered=0",
        (uid,),
    )
    watered_count = 0
    for p in plots:
        ready = datetime.fromisoformat(p["ready_at"])
        if ready.tzinfo is None:
            ready = ready.replace(tzinfo=timezone.utc)
        rem = (ready - now).total_seconds()
        if rem > 5:
            new_ready = now + timedelta(seconds=rem * (1.0 - WATER_BOOST_RATIO))
            db.execute("UPDATE farm_plots SET ready_at=?, watered=1 WHERE id=?", (utc_iso(new_ready), p["id"]))
            watered_count += 1
    return watered_count


def build_farm_text(uid: int) -> tuple[str, InlineKeyboardMarkup]:
    data = db.ensure_farm(uid)
    now = utc_now()
    plots = db.fetchall("SELECT * FROM farm_plots WHERE user_id=? ORDER BY slot ASC", (uid,))
    seeds_txt = ", ".join(
        f"{CROPS[k]['emoji']}{v}" for k, v in data["seeds"].items() if k in CROPS and v > 0
    ) or "нет"
    crops_txt = ", ".join(
        f"{CROPS[k]['emoji']}{v}" for k, v in data["crops"].items() if k in CROPS and v > 0
    ) or "нет"

    plot_lines = []
    for p in plots:
        if not p["crop_key"]:
            plot_lines.append(f"  {p['slot']}. 🟫 <i>Пустая грядка</i>")
            continue
        crop = CROPS[p["crop_key"]]
        ready = datetime.fromisoformat(p["ready_at"])
        if ready.tzinfo is None:
            ready = ready.replace(tzinfo=timezone.utc)
        rem = int((ready - now).total_seconds())
        w_mark = " 💧" if p["watered"] else ""
        if rem <= 0:
            plot_lines.append(f"  {p['slot']}. {crop['emoji']} <b>{crop['name']}</b> — ✅ готово к сбору!")
        else:
            plot_lines.append(f"  {p['slot']}. {crop['emoji']} {crop['name']}{w_mark} — ⏳ {format_seconds(rem)}")

    text = (
        "🌱 <b>VECTRA FARM</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"💰 Баланс: <b>{data['money']}</b> | ⭐ Уровень: <b>{data['level']}</b> (XP: {data['xp']})\n"
        f"🔥 Серия /daily: <b>{data['daily_streak']}</b> | 🪴 Грядок: <b>{data['plots_count']}/{MAX_PLOTS}</b>\n"
        f"🌰 Семена: {seeds_txt}\n"
        f"🧺 Склад урожая: {crops_txt}\n\n"
        "<b>Грядки:</b>\n" + "\n".join(plot_lines) + "\n\n"
        "<i>/plant [культура] • /water • /harvest • /sell • /shop • /buyplot • /daily • /work</i>"
    )
    kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🌾 Посадить", callback_data="frm:plant:wheat"),
            InlineKeyboardButton("🍅 Посадить", callback_data="frm:plant:tomato"),
        ],
        [
            InlineKeyboardButton("💧 Полить", callback_data="frm:water"),
            InlineKeyboardButton("🧺 Собрать", callback_data="frm:harvest"),
            InlineKeyboardButton("💰 Продать", callback_data="frm:sell"),
        ],
        [
            InlineKeyboardButton("🏪 Магазин", callback_data="frm:shop"),
            InlineKeyboardButton("🔄 Обновить", callback_data="frm:view"),
        ],
    ])
    return text, kb


async def farm_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not _fun_allowed(update):
        return await update.message.reply_text("Игры и ферма отключены в этом чате.")
    text, markup = build_farm_text(update.effective_user.id)
    await update.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)


async def plant_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not _fun_allowed(update):
        return
    uid = update.effective_user.id
    if context.args:
        raw = context.args[0].lower()
        crop_key = CROP_ALIASES.get(raw)
        if not crop_key:
            return await update.message.reply_text("Доступные культуры: wheat, tomato, watermelon, dragon")
    else:
        data = db.ensure_farm(uid)
        crop_key = next((k for k, v in data["seeds"].items() if v > 0 and k in CROPS), "wheat")
    _, msg = plant_seed_for_user(uid, crop_key)
    await update.message.reply_text(msg, parse_mode=ParseMode.HTML)


async def water_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not _fun_allowed(update):
        return
    cnt = water_plots(update.effective_user.id)
    if cnt:
        await update.message.reply_text(f"💧 Полито грядок: <b>{cnt}</b>! Рост ускорен на 30%.", parse_mode=ParseMode.HTML)
    else:
        await update.message.reply_text("Нет растущих неполитых грядок.")


async def harvest_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not _fun_allowed(update):
        return
    count, harvested, xp = harvest_ready_plots(update.effective_user.id)
    if count == 0:
        return await update.message.reply_text("⏳ Пока нет созревшего урожая. Проверь время в /farm!")
    items = ", ".join(f"{CROPS[k]['emoji']} {CROPS[k]['name']} ×{v}" for k, v in harvested.items())
    await update.message.reply_text(
        f"🧺 Собрано: <b>{items}</b> (+{xp} XP)!\nПродать: /sell",
        parse_mode=ParseMode.HTML,
    )


def sell_all_crops(uid: int) -> tuple[int, int]:
    data = db.ensure_farm(uid)
    crops = data["crops"]
    total = 0
    qty = 0
    for k, v in list(crops.items()):
        if k in CROPS and v > 0:
            total += CROPS[k]["sell_price"] * int(v)
            qty += int(v)
    if qty == 0:
        return 0, 0
    db.save_farm_inventory(uid, data["seeds"], {})
    db.add_farm_reward(uid, money=total, xp=qty * 5)
    return qty, total


async def sell_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not _fun_allowed(update):
        return
    qty, total = sell_all_crops(update.effective_user.id)
    if qty == 0:
        return await update.message.reply_text("На складе нет урожая для продажи.")
    await update.message.reply_text(f"💰 Продано <b>{qty}</b> шт. на сумму <b>{total}</b> монет!", parse_mode=ParseMode.HTML)


def build_shop_text(uid: int) -> str:
    data = db.ensure_farm(uid)
    lines = [
        "🏪 <b>VECTRA SHOP</b>",
        f"Твой баланс: <b>{data['money']}</b> монет\n",
    ]
    for key, c in CROPS.items():
        lines.append(
            f"{c['emoji']} <b>{c['name']}</b> (<code>{key}</code>) — "
            f"семя: <b>{c['seed_cost']}</b> | продажа: <b>{c['sell_price']}</b> | "
            f"рост: {format_seconds(c['grow_seconds'])}"
        )
    if data["plots_count"] < MAX_PLOTS:
        lines.append(f"\n🪴 Новая грядка (/buyplot): <b>{_plot_cost(data['plots_count'])}</b> монет")
    lines.append("\nПокупка семян: <code>/buy культура количество</code>\nПример: <code>/buy tomato 3</code>")
    return "\n".join(lines)


async def shop_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not _fun_allowed(update):
        return
    await update.message.reply_text(build_shop_text(update.effective_user.id), parse_mode=ParseMode.HTML)


async def buy_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not _fun_allowed(update):
        return
    uid = update.effective_user.id
    data = db.ensure_farm(uid)
    if not context.args:
        return await update.message.reply_text(build_shop_text(uid), parse_mode=ParseMode.HTML)

    # Support /buy 5 (wheat) or /buy tomato 3
    if context.args[0].isdigit():
        crop_key = "wheat"
        amount = int(context.args[0])
    else:
        crop_key = CROP_ALIASES.get(context.args[0].lower())
        if not crop_key:
            return await update.message.reply_text("Неизвестная культура. Смотри /shop")
        try:
            amount = int(context.args[1]) if len(context.args) >= 2 else 1
        except ValueError:
            return await update.message.reply_text("Укажи количество числом.")

    if not 1 <= amount <= 100:
        return await update.message.reply_text("Количество от 1 до 100.")
    crop = CROPS[crop_key]
    cost = crop["seed_cost"] * amount
    if data["money"] < cost:
        return await update.message.reply_text(f"Недостаточно монет! Нужно <b>{cost}</b>, у тебя <b>{data['money']}</b>.", parse_mode=ParseMode.HTML)
    seeds = data["seeds"]
    seeds[crop_key] = seeds.get(crop_key, 0) + amount
    db.save_farm_inventory(uid, seeds, data["crops"])
    db.execute("UPDATE farm SET money=money-? WHERE user_id=?", (cost, uid))
    await update.message.reply_text(
        f"✅ Куплено: {crop['emoji']} <b>{crop['name']}</b> ×{amount} за <b>{cost}</b> монет!",
        parse_mode=ParseMode.HTML,
    )


async def buyplot_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not _fun_allowed(update):
        return
    uid = update.effective_user.id
    data = db.ensure_farm(uid)
    cur = int(data["plots_count"])
    if cur >= MAX_PLOTS:
        return await update.message.reply_text(f"У тебя уже максимум грядок ({MAX_PLOTS})!")
    cost = _plot_cost(cur)
    if data["money"] < cost:
        return await update.message.reply_text(f"Нужно <b>{cost}</b> монет для грядки #{cur + 1}.", parse_mode=ParseMode.HTML)
    new_cnt = cur + 1
    db.execute("UPDATE farm SET money=money-?, plots_count=? WHERE user_id=?", (cost, new_cnt, uid))
    db.execute("INSERT OR IGNORE INTO farm_plots(user_id, slot) VALUES (?, ?)", (uid, new_cnt))
    await update.message.reply_text(f"🪴 Открыта грядка <b>#{new_cnt}</b>! Потрачено {cost} монет.", parse_mode=ParseMode.HTML)


async def daily_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not _fun_allowed(update):
        return
    uid = update.effective_user.id
    data = db.ensure_farm(uid)
    now = utc_now()
    last = data.get("last_daily")
    streak = int(data["daily_streak"])
    if last:
        last_dt = datetime.fromisoformat(last)
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=timezone.utc)
        elapsed = (now - last_dt).total_seconds()
        if elapsed < 86400:
            return await update.message.reply_text(
                f"⏳ Бонус уже получен! Следующий через <b>{format_seconds(86400 - elapsed)}</b>.",
                parse_mode=ParseMode.HTML,
            )
        streak = streak + 1 if elapsed < 172800 else 1
    else:
        streak = 1

    reward = DAILY_REWARD_BASE + min(streak - 1, 7) * DAILY_STREAK_BONUS
    db.execute("UPDATE farm SET daily_streak=?, last_daily=? WHERE user_id=?", (streak, utc_iso(now), uid))
    lvl, up = db.add_farm_reward(uid, money=reward, xp=25)
    extra = f"\n🎉 Новый уровень: <b>{lvl}</b> (+бонус монет!)" if up else ""
    await update.message.reply_text(
        f"🎁 Ежедневный бонус: <b>+{reward}</b> монет и +25 XP!\n🔥 Серия: <b>{streak}</b> дн.{extra}",
        parse_mode=ParseMode.HTML,
    )


async def work_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not _fun_allowed(update):
        return
    uid = update.effective_user.id
    data = db.ensure_farm(uid)
    now = utc_now()
    last = data.get("last_work")
    if last:
        last_dt = datetime.fromisoformat(last)
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=timezone.utc)
        elapsed = (now - last_dt).total_seconds()
        if elapsed < WORK_COOLDOWN_SECONDS:
            return await update.message.reply_text(
                f"😴 Отдохни ещё <b>{format_seconds(WORK_COOLDOWN_SECONDS - elapsed)}</b>.",
                parse_mode=ParseMode.HTML,
            )
    jobs = [
        ("настроил автомод для чата", 90, 150),
        ("помог на ферме соседа", 70, 130),
        ("перебрал тикеты поддержки", 100, 180),
        ("доставил ящик арбузов", 85, 160),
    ]
    desc, lo, hi = random.choice(jobs)
    earn = random.randint(lo, hi)
    db.execute("UPDATE farm SET last_work=? WHERE user_id=?", (utc_iso(now), uid))
    db.add_farm_reward(uid, money=earn, xp=15)
    await update.message.reply_text(f"💼 Ты {esc(desc)} и заработал <b>+{earn}</b> монет!", parse_mode=ParseMode.HTML)


async def balance_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    data = db.ensure_farm(update.effective_user.id)
    await update.message.reply_text(
        f"💰 Баланс: <b>{data['money']}</b> монет | ⭐ Ур. <b>{data['level']}</b> (XP: {data['xp']})",
        parse_mode=ParseMode.HTML,
    )


async def pay_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    if not _fun_allowed(update):
        return
    sender = update.effective_user.id
    target_id, target_name, rem = resolve_target(update, context.args or [])
    if not target_id or not rem or target_id == sender:
        return await update.message.reply_text("Использование: <code>/pay [реплай/ID/@user] сумма</code>", parse_mode=ParseMode.HTML)
    try:
        amount = int(rem[0])
        if amount < 1:
            raise ValueError
    except ValueError:
        return await update.message.reply_text("Укажи положительную сумму.")
    sdata = db.ensure_farm(sender)
    if sdata["money"] < amount:
        return await update.message.reply_text("Недостаточно монет.")
    db.ensure_farm(target_id)
    db.execute("UPDATE farm SET money=money-? WHERE user_id=?", (amount, sender))
    db.execute("UPDATE farm SET money=money+? WHERE user_id=?", (amount, target_id))
    await update.message.reply_text(
        f"💸 Переведено <b>{amount}</b> монет → {user_link(target_id, target_name)}",
        parse_mode=ParseMode.HTML,
    )


async def farmtop_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track_update(update)
    rows = db.fetchall("SELECT user_id, money, level FROM farm ORDER BY money DESC LIMIT 10")
    if not rows:
        return await update.message.reply_text("Фермеров пока нет.")
    medals = ["🥇", "🥈", "🥉"]
    lines = ["🏆 <b>ТОП ФЕРМЕРОВ</b>"]
    for i, r in enumerate(rows):
        p = medals[i] if i < 3 else f"{i + 1}."
        lines.append(f"{p} {user_link(r['user_id'])} — <b>{r['money']}</b> монет (ур.{r['level']})")
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)
