"""Dark-themed PNG chart generator for VECTRA BOT using matplotlib."""

from __future__ import annotations

import io
from datetime import timedelta

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from config import BOT_NAME, RANKS, TIMEZONE_NAME, WEEKDAYS_SHORT
from database import db
from utils import local_now

# Palette inspired by Telegram dark mode + neon accents
BG_COLOR = "#0f172a"
PANEL_COLOR = "#1e293b"
GRID_COLOR = "#334155"
TEXT_COLOR = "#e2e8f0"
MUTED_COLOR = "#94a3b8"
ACCENT_BLUE = "#38bdf8"
ACCENT_PURPLE = "#a78bfa"
ACCENT_GREEN = "#10b981"
ACCENT_AMBER = "#f59e0b"
ACCENT_RED = "#ef4444"
ACCENT_PINK = "#ec4899"


def _apply_dark_style(fig: plt.Figure, axes: list[plt.Axes]) -> None:
    fig.patch.set_facecolor(BG_COLOR)
    for ax in axes:
        ax.set_facecolor(PANEL_COLOR)
        ax.tick_params(colors=MUTED_COLOR, labelsize=9)
        for spine in ax.spines.values():
            spine.set_color(GRID_COLOR)
            spine.set_linewidth(0.8)
        ax.grid(color=GRID_COLOR, linestyle="--", linewidth=0.6, alpha=0.6)
        ax.set_axisbelow(True)


def _to_png(fig: plt.Figure) -> io.BytesIO:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    buf.seek(0)
    buf.name = "vectra_chart.png"
    return buf


def _short_label(text: str, limit: int = 16) -> str:
    clean = (text or "?").replace("\n", " ").strip()
    return clean if len(clean) <= limit else clean[: limit - 1] + "…"


def render_activity_chart(
    days: int = 14,
    chat_id: int | None = None,
    user_id: int | None = None,
) -> io.BytesIO:
    """Daily message activity line/area chart + 24-hour distribution."""
    now = local_now()
    day_keys = [(now - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(days - 1, -1, -1)]
    day_labels = [(now - timedelta(days=i)).strftime("%d.%m") for i in range(days - 1, -1, -1)]

    where = ["day_key >= ?"]
    params: list = [day_keys[0]]
    if chat_id:
        where.append("chat_id = ?")
        params.append(chat_id)
    if user_id:
        where.append("user_id = ?")
        params.append(user_id)
    cond = " AND ".join(where)

    daily_map = {k: 0 for k in day_keys}
    for row in db.fetchall(f"SELECT day_key, COUNT(*) AS c FROM message_events WHERE {cond} GROUP BY day_key", tuple(params)):
        if row["day_key"] in daily_map:
            daily_map[row["day_key"]] = int(row["c"])

    hour_counts = [0] * 24
    for row in db.fetchall(f"SELECT hour, COUNT(*) AS c FROM message_events WHERE {cond} GROUP BY hour", tuple(params)):
        h = int(row["hour"])
        if 0 <= h < 24:
            hour_counts[h] = int(row["c"])

    counts = [daily_map[k] for k in day_keys]
    total_msgs = sum(counts)

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(10.5, 6.8), gridspec_kw={"height_ratios": [1.3, 1]})
    _apply_dark_style(fig, [ax1, ax2])

    x = np.arange(len(day_keys))
    ax1.fill_between(x, counts, color=ACCENT_BLUE, alpha=0.22)
    ax1.plot(x, counts, color=ACCENT_BLUE, linewidth=2.6, marker="o", markersize=5)
    for idx, val in enumerate(counts):
        if val > 0 and (len(counts) <= 14 or idx % 2 == 0 or val == max(counts)):
            ax1.text(idx, val + max(max(counts) * 0.04, 0.3), str(val), ha="center", va="bottom", color=TEXT_COLOR, fontsize=8)

    if user_id:
        title_scope = f"Пользователь: {_short_label(db.get_user_display(user_id), 28)}"
    elif chat_id:
        crow = db.fetchone("SELECT title FROM chats WHERE chat_id=?", (chat_id,))
        title_scope = f"Чат: {_short_label(crow['title'] if crow else str(chat_id), 28)}"
    else:
        title_scope = "Все чаты"

    ax1.set_title(
        f"{BOT_NAME} — Активность за {days} дн. ({title_scope}) | Всего: {total_msgs}",
        color=TEXT_COLOR,
        fontsize=12.5,
        fontweight="bold",
        pad=12,
    )
    ax1.set_xticks(x)
    ax1.set_xticklabels(day_labels, rotation=25 if days > 10 else 0)
    ax1.set_ylabel("Сообщений", color=MUTED_COLOR, fontsize=9.5)
    ax1.set_ylim(0, max(max(counts) * 1.25, 5))

    hours = np.arange(24)
    bar_colors = [ACCENT_PURPLE if v == max(hour_counts) and v > 0 else ACCENT_BLUE for v in hour_counts]
    ax2.bar(hours, hour_counts, color=bar_colors, alpha=0.88, width=0.72, edgecolor="none")
    ax2.set_title(f"Распределение по часам ({TIMEZONE_NAME})", color=TEXT_COLOR, fontsize=11, pad=8)
    ax2.set_xticks(hours)
    ax2.set_xticklabels([f"{h:02d}" for h in hours], fontsize=8)
    ax2.set_xlabel("Час суток", color=MUTED_COLOR, fontsize=9.5)
    ax2.set_ylabel("Сообщений", color=MUTED_COLOR, fontsize=9.5)
    ax2.set_ylim(0, max(max(hour_counts) * 1.25, 3))

    fig.tight_layout(pad=2.0)
    return _to_png(fig)


def render_moderation_chart(days: int = 14, chat_id: int | None = None) -> io.BytesIO:
    """Stacked bar chart of moderation actions over time + breakdown donut."""
    now = local_now()
    day_keys = [(now - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(days - 1, -1, -1)]
    day_labels = [(now - timedelta(days=i)).strftime("%d.%m") for i in range(days - 1, -1, -1)]

    categories = [
        ("warn", "Варны", ACCENT_AMBER),
        ("mute", "Муты", ACCENT_PURPLE),
        ("kick", "Кики", ACCENT_PINK),
        ("ban", "Баны", ACCENT_RED),
        ("automod", "Автомод", ACCENT_BLUE),
    ]
    data: dict[str, dict[str, int]] = {cat: {k: 0 for k in day_keys} for cat, _, _ in categories}

    where = ["day_key >= ?"]
    params: list = [day_keys[0]]
    if chat_id:
        where.append("chat_id = ?")
        params.append(chat_id)
    rows = db.fetchall(
        f"SELECT day_key, action, COUNT(*) AS c FROM mod_logs WHERE {' AND '.join(where)} GROUP BY day_key, action",
        tuple(params),
    )
    for r in rows:
        act = r["action"]
        if act in data and r["day_key"] in data[act]:
            data[act][r["day_key"]] = int(r["c"])

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.5, 5.2), gridspec_kw={"width_ratios": [1.85, 1]})
    _apply_dark_style(fig, [ax1, ax2])
    ax2.grid(False)

    x = np.arange(len(day_keys))
    bottom = np.zeros(len(day_keys))
    totals = []
    labels = []
    colors = []

    for key, label, color in categories:
        vals = np.array([data[key][d] for d in day_keys], dtype=float)
        ax1.bar(x, vals, bottom=bottom, color=color, label=label, width=0.68, alpha=0.92)
        bottom += vals
        t = int(vals.sum())
        if t > 0:
            totals.append(t)
            labels.append(f"{label} ({t})")
            colors.append(color)

    ax1.set_title(f"{BOT_NAME} — Модерация за {days} дн.", color=TEXT_COLOR, fontsize=12.5, fontweight="bold", pad=12)
    ax1.set_xticks(x)
    ax1.set_xticklabels(day_labels, rotation=28, fontsize=8.5)
    ax1.set_ylabel("Действий", color=MUTED_COLOR)
    ax1.set_ylim(0, max(float(bottom.max()) * 1.25, 4.0))
    ax1.legend(facecolor=PANEL_COLOR, edgecolor=GRID_COLOR, labelcolor=TEXT_COLOR, fontsize=8.5, ncol=3, loc="upper left")

    if totals:
        wedges, texts, autotexts = ax2.pie(
            totals,
            colors=colors,
            autopct="%1.0f%%",
            startangle=140,
            pctdistance=0.74,
            wedgeprops={"width": 0.48, "edgecolor": PANEL_COLOR, "linewidth": 2},
        )
        for t in autotexts:
            t.set_color(TEXT_COLOR)
            t.set_fontsize(8.5)
            t.set_fontweight("bold")
        ax2.legend(wedges, labels, loc="lower center", bbox_to_anchor=(0.5, -0.18), facecolor=PANEL_COLOR, edgecolor=GRID_COLOR, labelcolor=TEXT_COLOR, fontsize=8.5)
        ax2.set_title(f"Всего: {sum(totals)}", color=TEXT_COLOR, fontsize=11.5, pad=8)
    else:
        ax2.text(0.5, 0.5, "Пока нет\nданных о\nнаказаниях", ha="center", va="center", color=MUTED_COLOR, fontsize=12, transform=ax2.transAxes)
        ax2.set_xticks([])
        ax2.set_yticks([])
        ax2.set_title("Распределение", color=TEXT_COLOR, fontsize=11.5, pad=8)

    fig.tight_layout(pad=2.0)
    return _to_png(fig)


def render_staff_kpi_chart() -> io.BytesIO:
    """Horizontal bar comparison of staff KPI: mod actions, tickets, duty hours."""
    staff_ids = db.list_staff_ids(min_rank=1)
    names: list[str] = []
    mod_acts: list[int] = []
    tickets_done: list[int] = []
    duty_hours: list[float] = []

    for uid in staff_ids[:15]:
        rank = db.get_rank(uid)
        u_name = _short_label(db.get_user_display(uid), 18)
        names.append(f"{u_name} [{rank}]")
        mod_acts.append(int(db.fetchone("SELECT COUNT(*) AS c FROM mod_logs WHERE admin_id=?", (uid,))["c"]))
        tickets_done.append(
            int(
                db.fetchone(
                    "SELECT COUNT(*) AS c FROM tickets WHERE replied_by=? OR claimed_by=?",
                    (uid, uid),
                )["c"]
            )
        )
        dmin = int(
            db.fetchone(
                "SELECT COALESCE(SUM(duration_min), 0) AS s FROM duty_sessions WHERE user_id=?",
                (uid,),
            )["s"]
        )
        duty_hours.append(round(dmin / 60.0, 1))

    fig, ax = plt.subplots(figsize=(10.5, max(4.5, 0.65 * max(len(names), 3) + 2)))
    _apply_dark_style(fig, [ax])

    if not names:
        ax.text(0.5, 0.5, "Список персонала пуст.\nНазначь сотрудников через /setstaff", ha="center", va="center", color=MUTED_COLOR, fontsize=13)
        ax.set_xticks([])
        ax.set_yticks([])
        ax.set_title(f"{BOT_NAME} — KPI персонала", color=TEXT_COLOR, fontsize=12.5, fontweight="bold")
        return _to_png(fig)

    y = np.arange(len(names))
    h = 0.26
    ax.barh(y + h, mod_acts, height=h, color=ACCENT_AMBER, label="Модерация (действий)")
    ax.barh(y, tickets_done, height=h, color=ACCENT_BLUE, label="Тикеты (в работе/закрыто)")
    ax.barh(y - h, duty_hours, height=h, color=ACCENT_GREEN, label="Смены (часов)")

    ax.set_yticks(y)
    ax.set_yticklabels(names, color=TEXT_COLOR, fontsize=9)
    ax.invert_yaxis()
    ax.set_xlabel("Значение", color=MUTED_COLOR)
    ax.set_title(f"{BOT_NAME} — KPI и активность персонала", color=TEXT_COLOR, fontsize=12.5, fontweight="bold", pad=12)
    ax.legend(facecolor=PANEL_COLOR, edgecolor=GRID_COLOR, labelcolor=TEXT_COLOR, fontsize=9, loc="lower right")
    max_val = max(mod_acts + tickets_done + duty_hours + [1])
    ax.set_xlim(0, max_val * 1.18)

    fig.tight_layout(pad=1.8)
    return _to_png(fig)


def render_schedule_chart() -> io.BytesIO:
    """7-day x 24-hour duty coverage heatmap + current local time indicator."""
    matrix = np.zeros((7, 24), dtype=int)
    shifts = db.fetchall("SELECT day_of_week, start_min, end_min FROM shifts")

    for sh in shifts:
        day = int(sh["day_of_week"]) % 7
        start = int(sh["start_min"])
        end = int(sh["end_min"])
        if start < end:
            for hour in range(24):
                h_start, h_end = hour * 60, (hour + 1) * 60
                if start < h_end and end > h_start:
                    matrix[day, hour] += 1
        elif start > end:
            # Overnight shift wraps to next day
            next_day = (day + 1) % 7
            for hour in range(24):
                h_start, h_end = hour * 60, (hour + 1) * 60
                if start < h_end and 1440 > h_start:
                    matrix[day, hour] += 1
                if 0 < h_end and end > h_start:
                    matrix[next_day, hour] += 1

    fig, ax = plt.subplots(figsize=(11.5, 4.8))
    _apply_dark_style(fig, [ax])
    ax.grid(False)

    from matplotlib.colors import LinearSegmentedColormap

    dark_cmap = LinearSegmentedColormap.from_list(
        "vectra_dark",
        ["#1e293b", "#0f766e", "#0284c7", "#38bdf8", "#a78bfa"],
    )
    vmax = max(int(matrix.max()), 3)
    im = ax.imshow(matrix, cmap=dark_cmap, aspect="auto", vmin=0, vmax=vmax, interpolation="nearest")

    ax.set_xticks(np.arange(24))
    ax.set_xticklabels([f"{h:02d}" for h in range(24)], fontsize=8.5, color=TEXT_COLOR)
    ax.set_yticks(np.arange(7))
    ax.set_yticklabels(WEEKDAYS_SHORT, fontsize=10, color=TEXT_COLOR, fontweight="bold")

    # Draw cell grid & counts
    for d in range(7):
        for h in range(24):
            val = int(matrix[d, h])
            if val > 0:
                ax.text(
                    h, d, str(val),
                    ha="center", va="center",
                    color="#0f172a" if val >= vmax * 0.72 else "#f8fafc",
                    fontsize=8.5, fontweight="bold",
                )

    ax.set_xticks(np.arange(-0.5, 24, 1), minor=True)
    ax.set_yticks(np.arange(-0.5, 7, 1), minor=True)
    ax.grid(which="minor", color=BG_COLOR, linestyle="-", linewidth=1.2)
    ax.tick_params(which="minor", bottom=False, left=False)

    now = local_now()
    ax.plot(now.hour, now.weekday(), marker="o", markersize=15, markerfacecolor="none", markeredgecolor=ACCENT_RED, markeredgewidth=2.6)

    cbar = fig.colorbar(im, ax=ax, fraction=0.025, pad=0.02)
    cbar.ax.tick_params(colors=MUTED_COLOR, labelsize=8)
    cbar.set_label("Админов на смене", color=MUTED_COLOR, fontsize=9)

    ax.set_title(
        f"{BOT_NAME} — График покрытия дежурствами ({TIMEZONE_NAME}) | Красный круг = сейчас ({WEEKDAYS_SHORT[now.weekday()]} {now.strftime('%H:%M')})",
        color=TEXT_COLOR,
        fontsize=11.5,
        fontweight="bold",
        pad=12,
    )
    ax.set_xlabel("Час суток", color=MUTED_COLOR, fontsize=9.5)

    fig.tight_layout(pad=1.8)
    return _to_png(fig)


def render_economy_chart(limit: int = 10) -> io.BytesIO:
    """Top farm players balance and total earned comparison chart."""
    rows = db.fetchall(
        """
        SELECT f.user_id, f.money, f.total_earned, f.level, u.full_name
        FROM farm f
        LEFT JOIN users u ON u.user_id = f.user_id
        ORDER BY f.money DESC
        LIMIT ?
        """,
        (limit,),
    )

    fig, ax = plt.subplots(figsize=(10.2, 5.2))
    _apply_dark_style(fig, [ax])

    if not rows:
        ax.text(0.5, 0.5, "Данных по экономике фермы пока нет.", ha="center", va="center", color=MUTED_COLOR, fontsize=13)
        ax.set_xticks([])
        ax.set_yticks([])
        ax.set_title(f"{BOT_NAME} — Топ фермеров", color=TEXT_COLOR, fontsize=12.5, fontweight="bold")
        return _to_png(fig)

    labels = [
        f"{_short_label(r['full_name'] or str(r['user_id']), 15)} (ур.{r['level']})"
        for r in rows
    ]
    balances = [int(r["money"]) for r in rows]
    earned = [int(r["total_earned"]) for r in rows]

    y = np.arange(len(labels))
    h = 0.36
    ax.barh(y + h / 2, balances, height=h, color=ACCENT_GREEN, label="Текущий баланс")
    ax.barh(y - h / 2, earned, height=h, color=ACCENT_AMBER, alpha=0.85, label="Всего заработано")

    ax.set_yticks(y)
    ax.set_yticklabels(labels, color=TEXT_COLOR, fontsize=9.5)
    ax.invert_yaxis()
    ax.set_xlabel("Монеты", color=MUTED_COLOR)
    ax.set_title(f"{BOT_NAME} — Экономика фермы (Топ-{len(rows)})", color=TEXT_COLOR, fontsize=12.5, fontweight="bold", pad=12)
    ax.legend(facecolor=PANEL_COLOR, edgecolor=GRID_COLOR, labelcolor=TEXT_COLOR, fontsize=9, loc="lower right")
    max_val = max(balances + earned + [100])
    ax.set_xlim(0, max_val * 1.18)

    fig.tight_layout(pad=1.8)
    return _to_png(fig)
