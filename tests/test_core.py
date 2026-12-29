"""Comprehensive unit and smoke tests for VECTRA BOT."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import timedelta

# Use an isolated temporary database for tests before importing project modules
_TMP_DIR = tempfile.TemporaryDirectory()
os.environ["DB_PATH"] = os.path.join(_TMP_DIR.name, "test_vectra.db")
os.environ["OWNER_ID"] = "999999"
os.environ["BOT_TOKEN"] = "123456:TESTTOKEN_FOR_BUILDER_CHECK"
os.environ["TIMEZONE"] = "Asia/Almaty"

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import charts  # noqa: E402
from database import db, utc_iso, utc_now  # noqa: E402
from handlers.automod import check_violation  # noqa: E402
from handlers.farm import harvest_ready_plots, plant_seed_for_user, sell_all_crops, water_plots  # noqa: E402
from main import build_application  # noqa: E402
from utils import (  # noqa: E402
    build_info_card,
    build_info_markup,
    local_now,
    parse_day,
    parse_duration_minutes,
    parse_time_hhmm,
    scheduled_staff_now,
)


class VectraBotTests(unittest.TestCase):
    def test_parsers(self) -> None:
        self.assertEqual(parse_duration_minutes("30"), 30)
        self.assertEqual(parse_duration_minutes("2h"), 120)
        self.assertEqual(parse_duration_minutes("2ч"), 120)
        self.assertEqual(parse_duration_minutes("1d"), 1440)
        self.assertEqual(parse_duration_minutes("1w"), 10080)
        self.assertIsNone(parse_duration_minutes("abc"))

        self.assertEqual(parse_time_hhmm("09:30"), 570)
        self.assertEqual(parse_time_hhmm("23:59"), 1439)
        self.assertIsNone(parse_time_hhmm("25:00"))

        self.assertEqual(parse_day("пн-пт"), [0, 1, 2, 3, 4])
        self.assertEqual(parse_day("сб,вс"), [5, 6])
        self.assertEqual(parse_day("ежедневно"), [0, 1, 2, 3, 4, 5, 6])
        self.assertEqual(parse_day("вс-вт"), [6, 0, 1])

    def test_staff_and_permissions(self) -> None:
        self.assertEqual(db.get_rank(999999), 5)
        self.assertTrue(db.is_allowed(999999, "promote"))
        self.assertFalse(db.is_allowed(111111, "punish"))

        db.execute(
            "INSERT OR REPLACE INTO staff(user_id, rank, assigned_by, assigned_at, title) VALUES (?, ?, ?, ?, ?)",
            (111111, 1, 999999, utc_iso(), "Стажёр"),
        )
        self.assertEqual(db.get_rank(111111), 1)
        self.assertTrue(db.is_allowed(111111, "punish"))
        self.assertFalse(db.is_allowed(111111, "promote"))

    def test_schedule_and_duty(self) -> None:
        now = local_now()
        dow = now.weekday()
        db.execute(
            "INSERT INTO shifts(user_id, day_of_week, start_min, end_min, role_note, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (111111, dow, 0, 1439, "Дневная", 999999, utc_iso()),
        )
        active_sched = scheduled_staff_now(now)
        self.assertTrue(any(int(s["user_id"]) == 111111 for s in active_sched))

        self.assertTrue(db.start_duty(111111))
        self.assertFalse(db.start_duty(111111))  # already on duty
        mins = db.end_duty(111111)
        self.assertIsNotNone(mins)
        self.assertGreaterEqual(mins, 1)

    def test_farm_anti_exploit(self) -> None:
        uid = 222222
        db.touch_user(uid, "Фермер Тест", "farmer", local_dt=local_now())
        db.ensure_farm(uid)

        # Cannot harvest nothing (fixes original infinite harvest bug!)
        cnt, harvested, _ = harvest_ready_plots(uid)
        self.assertEqual(cnt, 0)
        self.assertEqual(harvested, {})

        # Plant wheat and verify cannot harvest early
        ok, _ = plant_seed_for_user(uid, "wheat")
        self.assertTrue(ok)
        cnt, _, _ = harvest_ready_plots(uid)
        self.assertEqual(cnt, 0)

        # Watering speeds up growth
        self.assertEqual(water_plots(uid), 1)
        self.assertEqual(water_plots(uid), 0)

        # Simulate ripe plot
        past = utc_iso(utc_now() - timedelta(seconds=5))
        db.execute("UPDATE farm_plots SET ready_at=? WHERE user_id=? AND slot=1", (past, uid))
        cnt, harvested, xp = harvest_ready_plots(uid)
        self.assertEqual(cnt, 1)
        self.assertEqual(harvested.get("wheat"), 1)
        self.assertGreater(xp, 0)

        qty, earned = sell_all_crops(uid)
        self.assertEqual(qty, 1)
        self.assertEqual(earned, 85)

    def test_automod_filters(self) -> None:
        chat_id = -100123456
        db.ensure_chat(chat_id, "Тест Чат")
        db.execute("UPDATE chats SET automod_links=1, automod_caps=1, automod_words=1, flood_max_msgs=3, flood_window_sec=10 WHERE chat_id=?", (chat_id,))
        db.execute("INSERT OR IGNORE INTO banned_words(chat_id, word, added_by, created_at) VALUES (?, ?, ?, ?)", (chat_id, "спамслово", 999999, utc_iso()))
        row = db.ensure_chat(chat_id)

        self.assertIsNotNone(check_violation(row, 333, "Заходи на https://example.com", now_ts=1.0))
        self.assertIsNotNone(check_violation(row, 334, "ЭТО ОЧЕНЬ ГРОМКИЙ КАПС СООБЩЕНИЕ", now_ts=1.0))
        self.assertIsNotNone(check_violation(row, 335, "Тут есть СпамСлово внутри", now_ts=1.0))

        # Flood check: 4th message within window triggers violation
        self.assertIsNone(check_violation(row, 336, "привет 1", now_ts=10.0))
        self.assertIsNone(check_violation(row, 336, "привет 2", now_ts=11.0))
        self.assertIsNone(check_violation(row, 336, "привет 3", now_ts=12.0))
        self.assertIsNotNone(check_violation(row, 336, "привет 4", now_ts=13.0))

    def test_info_card_and_charts_png(self) -> None:
        now = local_now()
        chat_id = -100999
        db.ensure_chat(chat_id, "Главная группа")
        for i in range(5):
            db.touch_user(444444, "Алексей Админ", "alex_admin", inc_message=True, chat_id=chat_id, local_dt=now)
        db.log_mod_action(chat_id, 555555, 444444, "warn", reason="Флуд", local_dt=now)
        db.log_mod_action(chat_id, 555555, 444444, "mute", reason="Спам", duration_min=60, local_dt=now)
        db.execute("INSERT INTO user_notes(user_id, author_id, text, created_at) VALUES (?, ?, ?, ?)", (444444, 999999, "Надёжный модер", utc_iso()))

        card = build_info_card(444444, chat_id)
        self.assertIn("Алексей Админ", card)
        self.assertIn("Надёжный модер", card)
        markup = build_info_markup(999999, 444444, chat_id)
        self.assertGreaterEqual(len(markup.inline_keyboard), 3)

        for fn in (
            lambda: charts.render_activity_chart(days=7),
            lambda: charts.render_moderation_chart(days=14),
            charts.render_staff_kpi_chart,
            charts.render_schedule_chart,
            charts.render_economy_chart,
        ):
            buf = fn()
            raw = buf.getvalue()
            self.assertTrue(raw.startswith(b"\x89PNG"), "Output must be valid PNG")
            self.assertGreater(len(raw), 5000)

    def test_application_builder(self) -> None:
        app = build_application("123456:ABC-DEF_TESTTOKEN")
        self.assertIsNotNone(app)
        self.assertGreater(len(app.handlers.get(0, [])), 40)


if __name__ == "__main__":
    unittest.main()
