"""Lightweight dark-themed PNG chart generator using Pillow (zero matplotlib/numpy!)."""

from __future__ import annotations

import io
import math
import os
from datetime import timedelta
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

from config import BOT_NAME, TIMEZONE_NAME, WEEKDAYS_SHORT
from database import db
from utils import local_now

# Palette matching Telegram dark mode + neon accents
BG_COLOR = "#0f172a"
PANEL_COLOR = "#1e293b"
GRID_COLOR = "#334155"
TEXT_COLOR = "#e2e8f0"
MUTED_COLOR = "#94a3b8"
ACCENT_BLUE = "#38bdf8"
ACCENT_BLUE_ALPHA = (56, 189, 248, 58)
ACCENT_PURPLE = "#a78bfa"
ACCENT_GREEN = "#10b981"
ACCENT_AMBER = "#f59e0b"
ACCENT_RED = "#ef4444"
ACCENT_PINK = "#ec4899"

# 2x supersampling gives crisp anti-aliased lines, circles & bars
SCALE = 2

_ROOT = os.path.dirname(os.path.abspath(__file__))
_FONT_REGULAR_PATHS = [
    os.path.join(_ROOT, "assets", "DejaVuSans.ttf"),
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
    "/data/data/com.termux/files/usr/share/fonts/TTF/DejaVuSans.ttf",
    "C:/Windows/Fonts/arial.ttf",
]
_FONT_BOLD_PATHS = [
    os.path.join(_ROOT, "assets", "DejaVuSans-Bold.ttf"),
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
    "/data/data/com.termux/files/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
] + _FONT_REGULAR_PATHS


@lru_cache(maxsize=32)
def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = _FONT_BOLD_PATHS if bold else _FONT_REGULAR_PATHS
    px = int(size * SCALE)
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, px)
            except Exception:
                continue
    try:
        return ImageFont.load_default(size=px)
    except TypeError:
        return ImageFont.load_default()


def _canvas(w: int, h: int) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    img = Image.new("RGBA", (w * SCALE, h * SCALE), BG_COLOR)
    draw = ImageDraw.Draw(img, "RGBA")
    return img, draw


def _finalize(img: Image.Image, target_w: int, target_h: int) -> io.BytesIO:
    out = img.resize((target_w, target_h), Image.Resampling.LANCZOS).convert("RGB")
    buf = io.BytesIO()
    out.save(buf, format="PNG", optimize=True)
    buf.seek(0)
    buf.name = "vectra_chart.png"
    return buf


def _text_size(draw: ImageDraw.ImageDraw, text: str, font) -> tuple[int, int]:
    bbox = draw.textbbox((0, 0), text, font=font)
    return bbox[2] - bbox[0], bbox[3] - bbox[1]


def _text(draw: ImageDraw.ImageDraw, x: float, y: float, text: str, font, fill: str, anchor: str = "la") -> None:
    draw.text((x * SCALE, y * SCALE), text, font=font, fill=fill, anchor=anchor)


def _rect(draw: ImageDraw.ImageDraw, box: tuple[float, float, float, float], fill=None, outline=None, width: float = 1, radius: float = 0) -> None:
    sb = (box[0] * SCALE, box[1] * SCALE, box[2] * SCALE, box[3] * SCALE)
    if radius > 0:
        draw.rounded_rectangle(sb, radius=radius * SCALE, fill=fill, outline=outline, width=max(1, int(width * SCALE)) if outline else 0)
    else:
        draw.rectangle(sb, fill=fill, outline=outline, width=max(1, int(width * SCALE)) if outline else 0)


def _dashed_h_line(draw: ImageDraw.ImageDraw, x0: float, x1: float, y: float, color: str = GRID_COLOR) -> None:
    step = 10
    x = x0
    while x < x1:
        draw.line(((x * SCALE, y * SCALE), (min(x + 5, x1) * SCALE, y * SCALE)), fill=color, width=SCALE)
        x += step


def _short_label(text: str, limit: int = 16) -> str:
    clean = (text or "?").replace("\n", " ").strip()
    return clean if len(clean) <= limit else clean[: limit - 1] + "…"


def _hex_to_rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _lerp_color(stops: list[str], t: float) -> str:
    t = max(0.0, min(1.0, t))
    if t == 1.0:
        return stops[-1]
    seg = t * (len(stops) - 1)
    idx = int(seg)
    frac = seg - idx
    c0 = _hex_to_rgb(stops[idx])
    c1 = _hex_to_rgb(stops[idx + 1])
    rgb = tuple(int(c0[i] + (c1[i] - c0[i]) * frac) for i in range(3))
    return f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"


def _draw_legend_row(draw: ImageDraw.ImageDraw, x: float, y: float, items: list[tuple[str, str]], font) -> None:
    cx = x
    for label, color in items:
        _rect(draw, (cx, y + 3, cx + 14, y + 13), fill=color, radius=2)
        _text(draw, cx + 19, y + 8, label, font, TEXT_COLOR, anchor="lm")
        w, _ = _text_size(draw, label, font)
        cx += 19 + w / SCALE + 18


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
    for r in db.fetchall(f"SELECT day_key, COUNT(*) AS c FROM message_events WHERE {cond} GROUP BY day_key", tuple(params)):
        if r["day_key"] in daily_map:
            daily_map[r["day_key"]] = int(r["c"])

    hour_counts = [0] * 24
    for r in db.fetchall(f"SELECT hour, COUNT(*) AS c FROM message_events WHERE {cond} GROUP BY hour", tuple(params)):
        h = int(r["hour"])
        if 0 <= h < 24:
            hour_counts[h] = int(r["c"])

    counts = [daily_map[k] for k in day_keys]
    total_msgs = sum(counts)

    if user_id:
        scope = _short_label(db.get_user_display(user_id), 26)
    elif chat_id:
        crow = db.fetchone("SELECT title FROM chats WHERE chat_id=?", (chat_id,))
        scope = _short_label(crow["title"] if crow else str(chat_id), 26)
    else:
        scope = "Все чаты"

    W, H = 1040, 660
    img, draw = _canvas(W, H)
    f_title = _font(19, bold=True)
    f_sub = _font(14, bold=True)
    f_sm = _font(11)

    _text(draw, W / 2, 26, f"{BOT_NAME} — Активность за {days} дн. ({scope}) | Всего: {total_msgs}", f_title, TEXT_COLOR, anchor="mm")

    # Top panel: area + line chart
    px0, py0, px1, py1 = 68, 60, W - 36, 330
    _rect(draw, (px0, py0, px1, py1), fill=PANEL_COLOR, outline=GRID_COLOR, width=1, radius=8)
    raw_ymax = max(max(counts), 4)
    ymax = max(4, int(math.ceil(raw_ymax / 4)) * 4)
    for step_i in range(5):
        gy = py1 - 30 - (py1 - py0 - 52) * step_i / 4
        val = int(ymax * step_i / 4)
        _dashed_h_line(draw, px0 + 12, px1 - 12, gy)
        _text(draw, px0 - 10, gy, str(val), f_sm, MUTED_COLOR, anchor="rm")

    usable_w = (px1 - 24) - (px0 + 24)
    usable_h = (py1 - 30) - (py0 + 22)
    pts = []
    n = max(len(counts) - 1, 1)
    for i, v in enumerate(counts):
        x = (px0 + 24) + usable_w * i / n if len(counts) > 1 else (px0 + px1) / 2
        y = (py1 - 30) - usable_h * (v / ymax)
        pts.append((x, y))

    if len(pts) >= 2:
        overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
        odraw = ImageDraw.Draw(overlay, "RGBA")
        poly = [(pts[0][0] * SCALE, (py1 - 30) * SCALE)] + [(x * SCALE, y * SCALE) for x, y in pts] + [(pts[-1][0] * SCALE, (py1 - 30) * SCALE)]
        odraw.polygon(poly, fill=(56, 189, 248, 58))
        img = Image.alpha_composite(img, overlay)
        draw = ImageDraw.Draw(img, "RGBA")
        draw.line([(x * SCALE, y * SCALE) for x, y in pts], fill=ACCENT_BLUE, width=int(2.6 * SCALE))

    for i, (x, y) in enumerate(pts):
        draw.ellipse(((x - 4.5) * SCALE, (y - 4.5) * SCALE, (x + 4.5) * SCALE, (y + 4.5) * SCALE), fill=ACCENT_BLUE, outline=BG_COLOR, width=SCALE)
        if counts[i] > 0 and (len(counts) <= 14 or i % 2 == 0 or counts[i] == max(counts)):
            _text(draw, x, y - 13, str(counts[i]), f_sm, TEXT_COLOR, anchor="mm")
        if len(counts) <= 14 or i % 2 == 0 or i == len(counts) - 1:
            _text(draw, x, py1 - 14, day_labels[i], f_sm, MUTED_COLOR, anchor="mm")

    # Bottom panel: hourly bars
    _text(draw, W / 2, 362, f"Распределение сообщений по часам ({TIMEZONE_NAME})", f_sub, TEXT_COLOR, anchor="mm")
    bx0, by0, bx1, by1 = 68, 384, W - 36, H - 40
    _rect(draw, (bx0, by0, bx1, by1), fill=PANEL_COLOR, outline=GRID_COLOR, width=1, radius=8)
    hmax = max(3, int(math.ceil(max(hour_counts) / 3)) * 3)
    for step_i in range(4):
        gy = by1 - 28 - (by1 - by0 - 46) * step_i / 3
        val = int(hmax * step_i / 3)
        _dashed_h_line(draw, bx0 + 12, bx1 - 12, gy)
        _text(draw, bx0 - 10, gy, str(val), f_sm, MUTED_COLOR, anchor="rm")

    slot_w = ((bx1 - 16) - (bx0 + 16)) / 24
    peak = max(hour_counts)
    for h, v in enumerate(hour_counts):
        cx = bx0 + 16 + slot_w * h + slot_w / 2
        bw = slot_w * 0.68
        bh = ((by1 - 28) - (by0 + 18)) * (v / hmax)
        if bh > 1:
            col = ACCENT_PURPLE if (v == peak and v > 0) else ACCENT_BLUE
            _rect(draw, (cx - bw / 2, by1 - 28 - bh, cx + bw / 2, by1 - 28), fill=col, radius=3)
        _text(draw, cx, by1 - 13, f"{h:02d}", f_sm, MUTED_COLOR, anchor="mm")

    _text(draw, W / 2, H - 16, "Час суток", f_sm, MUTED_COLOR, anchor="mm")
    return _finalize(img, W, H)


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
        if r["action"] in data and r["day_key"] in data[r["action"]]:
            data[r["action"]][r["day_key"]] = int(r["c"])

    W, H = 1080, 520
    img, draw = _canvas(W, H)
    f_title = _font(19, bold=True)
    f_sub = _font(15, bold=True)
    f_sm = _font(11)
    f_pct = _font(12, bold=True)

    # Left stacked bar panel
    px0, py0, px1, py1 = 60, 56, 690, H - 50
    _text(draw, (px0 + px1) / 2, 26, f"{BOT_NAME} — Модерация за {days} дн.", f_title, TEXT_COLOR, anchor="mm")
    _rect(draw, (px0, py0, px1, py1), fill=PANEL_COLOR, outline=GRID_COLOR, width=1, radius=8)
    _draw_legend_row(draw, px0 + 16, py0 + 12, [(lbl, col) for _, lbl, col in categories], f_sm)

    day_totals = [sum(data[k][d] for k, _, _ in categories) for d in day_keys]
    ymax = max(4, int(math.ceil(max(day_totals) / 4)) * 4)
    plot_top, plot_bot = py0 + 46, py1 - 32
    for step_i in range(5):
        gy = plot_bot - (plot_bot - plot_top) * step_i / 4
        val = int(ymax * step_i / 4)
        _dashed_h_line(draw, px0 + 12, px1 - 12, gy)
        _text(draw, px0 - 10, gy, str(val), f_sm, MUTED_COLOR, anchor="rm")

    slot_w = ((px1 - 18) - (px0 + 18)) / max(len(day_keys), 1)
    for i, dk in enumerate(day_keys):
        cx = px0 + 18 + slot_w * i + slot_w / 2
        bw = slot_w * 0.66
        cur_y = plot_bot
        for key, _, col in categories:
            v = data[key][dk]
            if v > 0:
                bh = (plot_bot - plot_top) * (v / ymax)
                _rect(draw, (cx - bw / 2, cur_y - bh, cx + bw / 2, cur_y), fill=col)
                cur_y -= bh
        if len(day_keys) <= 14 or i % 2 == 0 or i == len(day_keys) - 1:
            _text(draw, cx, py1 - 14, day_labels[i], f_sm, MUTED_COLOR, anchor="mm")

    # Right donut panel
    rx0, ry0, rx1, ry1 = 716, 56, W - 28, H - 50
    totals = [(lbl, col, sum(data[key].values())) for key, lbl, col in categories]
    totals = [(lbl, col, t) for lbl, col, t in totals if t > 0]
    grand = sum(t for _, _, t in totals)

    _text(draw, (rx0 + rx1) / 2, 26, f"Всего: {grand}", f_sub, TEXT_COLOR, anchor="mm")
    _rect(draw, (rx0, ry0, rx1, ry1), fill=PANEL_COLOR, outline=GRID_COLOR, width=1, radius=8)

    if grand > 0:
        cx, cy = (rx0 + rx1) / 2, ry0 + 148
        rad = 112
        bbox = ((cx - rad) * SCALE, (cy - rad) * SCALE, (cx + rad) * SCALE, (cy + rad) * SCALE)
        start_deg = -90.0
        for lbl, col, t in totals:
            sweep = 360.0 * t / grand
            draw.pieslice(bbox, start=start_deg, end=start_deg + sweep, fill=col, outline=PANEL_COLOR, width=int(2.5 * SCALE))
            mid_rad = math.radians(start_deg + sweep / 2)
            if sweep >= 24:
                tx = cx + math.cos(mid_rad) * (rad * 0.72)
                ty = cy + math.sin(mid_rad) * (rad * 0.72)
                _text(draw, tx, ty, f"{int(round(t / grand * 100))}%", f_pct, "#ffffff", anchor="mm")
            start_deg += sweep
        # Donut hole
        hr = rad * 0.48
        draw.ellipse(((cx - hr) * SCALE, (cy - hr) * SCALE, (cx + hr) * SCALE, (cy + hr) * SCALE), fill=PANEL_COLOR)
        _text(draw, cx, cy, str(grand), f_title, TEXT_COLOR, anchor="mm")

        ly = ry0 + 286
        for lbl, col, t in totals:
            _rect(draw, (rx0 + 44, ly - 5, rx0 + 62, ly + 5), fill=col, radius=2)
            _text(draw, rx0 + 70, ly, f"{lbl} ({t})", f_sm, TEXT_COLOR, anchor="lm")
            ly += 22
    else:
        _text(draw, (rx0 + rx1) / 2, (ry0 + ry1) / 2, "Пока нет данных\nо наказаниях", f_sub, MUTED_COLOR, anchor="mm")

    return _finalize(img, W, H)


def render_staff_kpi_chart() -> io.BytesIO:
    """Horizontal bar comparison of staff KPI: mod actions, tickets, duty hours."""
    staff_ids = db.list_staff_ids(min_rank=1)
    entries = []
    for uid in staff_ids[:15]:
        rank = db.get_rank(uid)
        u_name = _short_label(db.get_user_display(uid), 18)
        mod_acts = int(db.fetchone("SELECT COUNT(*) AS c FROM mod_logs WHERE admin_id=?", (uid,))["c"])
        tickets_done = int(
            db.fetchone("SELECT COUNT(*) AS c FROM tickets WHERE replied_by=? OR claimed_by=?", (uid, uid))["c"]
        )
        dmin = int(db.fetchone("SELECT COALESCE(SUM(duration_min), 0) AS s FROM duty_sessions WHERE user_id=?", (uid,))["s"])
        entries.append((f"{u_name} [{rank}]", mod_acts, tickets_done, round(dmin / 60.0, 1)))

    W = 1000
    row_h = 56
    H = max(400, 140 + row_h * max(len(entries), 1))
    img, draw = _canvas(W, H)
    f_title = _font(19, bold=True)
    f_sm = _font(12)
    f_val = _font(11, bold=True)

    _text(draw, W / 2, 28, f"{BOT_NAME} — KPI и активность персонала", f_title, TEXT_COLOR, anchor="mm")
    _draw_legend_row(
        draw,
        240,
        54,
        [("Модерация", ACCENT_AMBER), ("Тикеты", ACCENT_BLUE), ("Часы смен", ACCENT_GREEN)],
        f_sm,
    )

    px0, py0, px1, py1 = 230, 84, W - 40, H - 36
    _rect(draw, (px0, py0, px1, py1), fill=PANEL_COLOR, outline=GRID_COLOR, width=1, radius=8)

    if not entries:
        _text(draw, (px0 + px1) / 2, (py0 + py1) / 2, "Список персонала пуст.\nНазначь сотрудников через /setstaff", f_sm, MUTED_COLOR, anchor="mm")
        return _finalize(img, W, H)

    vmax = max(max(a, b, c) for _, a, b, c in entries)
    vmax = max(vmax * 1.18, 4.0)
    bar_area_w = px1 - px0 - 52
    bh = 11

    for i, (label, mod_a, tkt, hrs) in enumerate(entries):
        cy = py0 + 28 + i * row_h + row_h / 2 - 14
        _text(draw, px0 - 12, cy, label, f_sm, TEXT_COLOR, anchor="rm")
        for off, val, col in ((-13, mod_a, ACCENT_AMBER), (0, tkt, ACCENT_BLUE), (13, hrs, ACCENT_GREEN)):
            bw = bar_area_w * (val / vmax)
            if bw > 2:
                _rect(draw, (px0 + 8, cy + off - bh / 2, px0 + 8 + bw, cy + off + bh / 2), fill=col, radius=3)
            _text(draw, px0 + 14 + bw, cy + off, str(val), f_val, MUTED_COLOR, anchor="lm")

    return _finalize(img, W, H)


def render_schedule_chart() -> io.BytesIO:
    """7-day x 24-hour duty coverage heatmap with dark slate palette and current-time marker."""
    matrix = [[0] * 24 for _ in range(7)]
    for sh in db.fetchall("SELECT day_of_week, start_min, end_min FROM shifts"):
        day = int(sh["day_of_week"]) % 7
        start, end = int(sh["start_min"]), int(sh["end_min"])
        if start < end:
            for hour in range(24):
                if start < (hour + 1) * 60 and end > hour * 60:
                    matrix[day][hour] += 1
        elif start > end:
            next_day = (day + 1) % 7
            for hour in range(24):
                if start < (hour + 1) * 60 and 1440 > hour * 60:
                    matrix[day][hour] += 1
                if 0 < (hour + 1) * 60 and end > hour * 60:
                    matrix[next_day][hour] += 1

    now = local_now()
    W, H = 1120, 440
    img, draw = _canvas(W, H)
    f_title = _font(17, bold=True)
    f_day = _font(13, bold=True)
    f_sm = _font(11)
    f_num = _font(12, bold=True)

    _text(
        draw, W / 2, 26,
        f"{BOT_NAME} — График покрытия дежурствами ({TIMEZONE_NAME}) | Красный круг = сейчас ({WEEKDAYS_SHORT[now.weekday()]} {now.strftime('%H:%M')})",
        f_title, TEXT_COLOR, anchor="mm",
    )

    gx0, gy0, gx1, gy1 = 62, 58, W - 98, H - 56
    cw = (gx1 - gx0) / 24
    ch = (gy1 - gy0) / 7
    stops = ["#1e293b", "#0f766e", "#0284c7", "#38bdf8", "#a78bfa"]
    vmax = max(max(row) for row in matrix)
    vmax = max(vmax, 3)

    for d in range(7):
        _text(draw, gx0 - 12, gy0 + d * ch + ch / 2, WEEKDAYS_SHORT[d], f_day, TEXT_COLOR, anchor="rm")
        for h in range(24):
            val = matrix[d][h]
            col = _lerp_color(stops, val / vmax)
            x0, y0 = gx0 + h * cw + 1.2, gy0 + d * ch + 1.2
            x1, y1 = gx0 + (h + 1) * cw - 1.2, gy0 + (d + 1) * ch - 1.2
            _rect(draw, (x0, y0, x1, y1), fill=col, radius=3)
            if val > 0:
                fg = "#0f172a" if val >= vmax * 0.72 else "#f8fafc"
                _text(draw, (x0 + x1) / 2, (y0 + y1) / 2, str(val), f_num, fg, anchor="mm")

    for h in range(24):
        _text(draw, gx0 + h * cw + cw / 2, gy1 + 16, f"{h:02d}", f_sm, MUTED_COLOR, anchor="mm")
    _text(draw, (gx0 + gx1) / 2, H - 16, "Час суток", f_sm, MUTED_COLOR, anchor="mm")

    # Current time red ring
    ncx = gx0 + now.hour * cw + cw / 2
    ncy = gy0 + now.weekday() * ch + ch / 2
    rr = min(cw, ch) * 0.38
    draw.ellipse(((ncx - rr) * SCALE, (ncy - rr) * SCALE, (ncx + rr) * SCALE, (ncy + rr) * SCALE), outline=ACCENT_RED, width=int(3 * SCALE))

    # Colorbar legend (continuous pixel-by-pixel gradient)
    cbx0, cbx1 = W - 76, W - 56
    total_px = int((gy1 - gy0) * SCALE)
    for py_off in range(total_px + 1):
        t = 1.0 - py_off / max(total_px, 1)
        yy = gy0 * SCALE + py_off
        draw.line(((cbx0 * SCALE, yy), (cbx1 * SCALE, yy)), fill=_lerp_color(stops, t), width=1)
    _rect(draw, (cbx0, gy0, cbx1, gy1), outline=GRID_COLOR, width=1)
    for tick in range(vmax + 1):
        ty = gy1 - (gy1 - gy0) * (tick / vmax)
        _text(draw, cbx1 + 8, ty, str(tick), f_sm, MUTED_COLOR, anchor="lm")

    return _finalize(img, W, H)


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
    W = 1000
    row_h = 44
    H = max(380, 140 + row_h * max(len(rows), 1))
    img, draw = _canvas(W, H)
    f_title = _font(19, bold=True)
    f_sm = _font(12)
    f_val = _font(11, bold=True)

    _text(draw, W / 2, 28, f"{BOT_NAME} — Экономика фермы (Топ-{len(rows)})", f_title, TEXT_COLOR, anchor="mm")
    _draw_legend_row(draw, 330, 54, [("Баланс", ACCENT_GREEN), ("Всего заработано", ACCENT_AMBER)], f_sm)

    px0, py0, px1, py1 = 220, 84, W - 40, H - 36
    _rect(draw, (px0, py0, px1, py1), fill=PANEL_COLOR, outline=GRID_COLOR, width=1, radius=8)

    if not rows:
        _text(draw, (px0 + px1) / 2, (py0 + py1) / 2, "Данных по экономике фермы пока нет.", f_sm, MUTED_COLOR, anchor="mm")
        return _finalize(img, W, H)

    vmax = max(max(int(r["money"]), int(r["total_earned"])) for r in rows)
    vmax = max(vmax * 1.18, 100.0)
    bar_area_w = px1 - px0 - 70
    bh = 13

    for i, r in enumerate(rows):
        label = f"{_short_label(r['full_name'] or str(r['user_id']), 15)} (ур.{r['level']})"
        cy = py0 + 24 + i * row_h + row_h / 2 - 12
        _text(draw, px0 - 12, cy, label, f_sm, TEXT_COLOR, anchor="rm")
        for off, val, col in ((-8, int(r["money"]), ACCENT_GREEN), (8, int(r["total_earned"]), ACCENT_AMBER)):
            bw = bar_area_w * (val / vmax)
            if bw > 2:
                _rect(draw, (px0 + 8, cy + off - bh / 2, px0 + 8 + bw, cy + off + bh / 2), fill=col, radius=3)
            _text(draw, px0 + 14 + bw, cy + off, str(val), f_val, MUTED_COLOR, anchor="lm")

    return _finalize(img, W, H)
