"""Comprehensive unit and smoke tests for Vectrabot-2.0."""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from types import SimpleNamespace

# Use an isolated temporary database for tests before importing project modules
_TMP_DIR = tempfile.TemporaryDirectory()
os.environ["DB_PATH"] = os.path.join(_TMP_DIR.name, "test_vectra.db")
os.environ["OWNER_IDS"] = "999999,888888"
os.environ["BOT_TOKEN"] = "123456:TESTTOKEN_FOR_BUILDER_CHECK"
os.environ["TIMEZONE"] = "Asia/Almaty"

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import charts  # noqa: E402
from database import db, utc_iso, utc_now  # noqa: E402
from handlers.automod import check_violation  # noqa: E402
from handlers.farm import harvest_ready_plots, plant_seed_for_user, sell_all_crops, water_plots  # noqa: E402
from handlers.staff import addcreator_cmd, delcreator_cmd  # noqa: E402
from main import build_application  # noqa: E402
from utils import (  # noqa: E402
    build_info_card,
    build_info_markup,
    local_now,
    parse_duration_minutes,
)


class _DummyMessage:
    def __init__(self) -> None:
        self.replies: list[str] = []
        self.reply_to_message = None

    async def reply_text(self, text: str, **kwargs) -> None:
        self.replies.append(text)


class VectraBotTests(unittest.TestCase):
    def test_parsers(self) -> None:
        self.assertEqual(parse_duration_minutes("30"), 30)
        self.assertEqual(parse_duration_minutes("2h"), 120)
        self.assertEqual(parse_duration_minutes("2ч"), 120)
        self.assertEqual(parse_duration_minutes("1d"), 1440)
        self.assertEqual(parse_duration_minutes("1w"), 10080)
        self.assertIsNone(parse_duration_minutes("abc"))

    def test_multi_creators_and_permissions(self) -> None:
        self.assertEqual(db.get_rank(999999), 5)
        self.assertEqual(db.get_rank(888888), 5)
        self.assertTrue(db.is_creator(999999))
        self.assertTrue(db.is_creator(888888))
        self.assertTrue(db.is_allowed(888888, "promote"))
        self.assertFalse(db.is_allowed(111111, "punish"))

        # Add dynamic creator
        self.assertTrue(db.add_creator(777777, 999999))
        self.assertTrue(db.is_creator(777777))
        self.assertEqual(db.get_rank(777777), 5)
        self.assertFalse(db.add_creator(777777, 999999))

        # Cannot remove permanent .env creator
        ok_env, _ = db.remove_creator(888888)
        self.assertFalse(ok_env)

        # Can remove dynamic creator
        ok_dyn, _ = db.remove_creator(777777)
        self.assertTrue(ok_dyn)
        self.assertFalse(db.is_creator(777777))

        # Regular staff check
        db.execute(
            "INSERT OR REPLACE INTO staff(user_id, rank, assigned_by, assigned_at, title) VALUES (?, ?, ?, ?, ?)",
            (111111, 1, 999999, utc_iso(), "Стажёр"),
        )
        self.assertEqual(db.get_rank(111111), 1)
        self.assertTrue(db.is_allowed(111111, "punish"))
        self.assertFalse(db.is_allowed(111111, "promote"))

    def test_addcreator_delcreator_dm_only(self) -> None:
        async def run_checks() -> None:
            ctx = SimpleNamespace(args=["666666"], bot=None)

            # Group chat MUST be rejected
            msg_grp = _DummyMessage()
            upd_grp = SimpleNamespace(
                effective_user=SimpleNamespace(id=999999, full_name="Owner", username="owner", is_bot=False),
                effective_chat=SimpleNamespace(id=-1001, title="Chat", type="supergroup"),
                message=msg_grp,
            )
            await addcreator_cmd(upd_grp, ctx)
            self.assertFalse(db.is_creator(666666))
            self.assertTrue(any("только в ЛС" in r for r in msg_grp.replies))

            # Non-creator in DM MUST be rejected
            msg_user = _DummyMessage()
            upd_user = SimpleNamespace(
                effective_user=SimpleNamespace(id=123123, full_name="User", username="user", is_bot=False),
                effective_chat=SimpleNamespace(id=123123, title="", type="private"),
                message=msg_user,
            )
            await addcreator_cmd(upd_user, ctx)
            self.assertFalse(db.is_creator(666666))

            # Creator in DM MUST succeed (and delcreator in group MUST fail)
            msg_dm = _DummyMessage()
            upd_dm = SimpleNamespace(
                effective_user=SimpleNamespace(id=888888, full_name="CoOwner", username="coowner", is_bot=False),
                effective_chat=SimpleNamespace(id=888888, title="", type="private"),
                message=msg_dm,
            )
            await addcreator_cmd(upd_dm, ctx)
            self.assertTrue(db.is_creator(666666))

            msg_del_grp = _DummyMessage()
            upd_del_grp = SimpleNamespace(
                effective_user=SimpleNamespace(id=888888, full_name="CoOwner", username="coowner", is_bot=False),
                effective_chat=SimpleNamespace(id=-1001, title="Chat", type="supergroup"),
                message=msg_del_grp,
            )
            await delcreator_cmd(upd_del_grp, ctx)
            self.assertTrue(db.is_creator(666666))

            msg_del_dm = _DummyMessage()
            upd_del_dm = SimpleNamespace(
                effective_user=SimpleNamespace(id=888888, full_name="CoOwner", username="coowner", is_bot=False),
                effective_chat=SimpleNamespace(id=888888, title="", type="private"),
                message=msg_del_dm,
            )
            await delcreator_cmd(upd_del_dm, ctx)
            self.assertFalse(db.is_creator(666666))

        asyncio.run(run_checks())

    def test_farm_anti_exploit(self) -> None:
        uid = 222222
        db.touch_user(uid, "Фермер Тест", "farmer", local_dt=local_now())
        db.ensure_farm(uid)

        cnt, harvested, _ = harvest_ready_plots(uid)
        self.assertEqual(cnt, 0)
        self.assertEqual(harvested, {})

        ok, _ = plant_seed_for_user(uid, "wheat")
        self.assertTrue(ok)
        cnt, _, _ = harvest_ready_plots(uid)
        self.assertEqual(cnt, 0)

        self.assertEqual(water_plots(uid), 1)
        self.assertEqual(water_plots(uid), 0)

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

        self.assertIsNone(check_violation(row, 336, "привет 1", now_ts=10.0))
        self.assertIsNone(check_violation(row, 336, "привет 2", now_ts=11.0))
        self.assertIsNone(check_violation(row, 336, "привет 3", now_ts=12.0))
        self.assertIsNotNone(check_violation(row, 336, "привет 4", now_ts=13.0))

    def test_info_card_and_charts_png(self) -> None:
        now = local_now()
        chat_id = -100999
        db.ensure_chat(chat_id, "Главная группа")
        for _ in range(5):
            db.touch_user(444444, "Алексей Админ", "alex_admin", inc_message=True, chat_id=chat_id, local_dt=now)
        db.log_mod_action(chat_id, 555555, 444444, "warn", reason="Флуд", local_dt=now)
        db.log_mod_action(chat_id, 555555, 444444, "mute", reason="Спам", duration_min=60, local_dt=now)
        db.execute("INSERT INTO user_notes(user_id, author_id, text, created_at) VALUES (?, ?, ?, ?)", (444444, 999999, "Надёжный модер", utc_iso()))

        card = build_info_card(444444, chat_id)
        self.assertIn("Алексей Админ", card)
        self.assertIn("Надёжный модер", card)
        self.assertNotIn("дежурств", card.lower())
        markup = build_info_markup(999999, 444444, chat_id)
        self.assertGreaterEqual(len(markup.inline_keyboard), 3)

        for fn in (
            lambda: charts.render_activity_chart(days=7),
            lambda: charts.render_moderation_chart(days=14),
            charts.render_staff_kpi_chart,
            charts.render_economy_chart,
        ):
            buf = fn()
            raw = buf.getvalue()
            self.assertTrue(raw.startswith(b"\x89PNG"), "Output must be valid PNG")
            self.assertGreater(len(raw), 5000)

    def test_application_builder_no_schedule(self) -> None:
        app = build_application("123456:ABC-DEF_TESTTOKEN")
        cmds = set()
        for h in app.handlers.get(0, []):
            if hasattr(h, "commands"):
                cmds.update(h.commands)
        self.assertIn("addcreator", cmds)
        self.assertIn("delcreator", cmds)
        self.assertIn("creators", cmds)
        self.assertNotIn("schedule", cmds)
        self.assertNotIn("dutyon", cmds)
        self.assertNotIn("addshift", cmds)


if __name__ == "__main__":
    unittest.main()
