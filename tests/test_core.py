"""Comprehensive unit and smoke tests for Vectrabot-2.0 (ranks 1-6 + Iris commands)."""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from types import SimpleNamespace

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
from handlers.iris import handle_iris_command  # noqa: E402
from handlers.staff import addcreator_cmd, delcreator_cmd  # noqa: E402
from main import build_application  # noqa: E402
from utils import (  # noqa: E402
    build_info_card,
    build_info_markup,
    local_now,
    parse_duration_minutes,
    parse_ru_period,
)


class _DummyMessage:
    def __init__(self, text: str = "", reply_user=None) -> None:
        self.text = text
        self.caption = None
        self.message_id = 100
        self.replies: list[str] = []
        self.reply_to_message = SimpleNamespace(from_user=reply_user, message_id=99) if reply_user else None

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

        self.assertEqual(parse_ru_period(["2", "часа", "спам"]), (120, ["спам"]))
        self.assertEqual(parse_ru_period(["30", "мин", "флуд"]), (30, ["флуд"]))
        self.assertEqual(parse_ru_period(["сутки", "оск"]), (1440, ["оск"]))
        self.assertEqual(parse_ru_period(["15м", "капс"]), (15, ["капс"]))
        self.assertEqual(parse_ru_period(["безвремени"]), (None, ["безвремени"]))

    def test_ranks_1_to_6_and_creators(self) -> None:
        from config import RANKS
        from handlers.staff import build_permissions_view

        self.assertEqual(RANKS[1], "Младший модератор")
        self.assertEqual(RANKS[2], "Модератор")
        self.assertEqual(RANKS[3], "Старший модератор")
        self.assertEqual(RANKS[4], "Младший администратор")
        self.assertEqual(RANKS[5], "Старший администратор")
        self.assertEqual(RANKS[6], "Создатель")

        self.assertEqual(db.get_rank(999999), 6)
        self.assertEqual(db.get_rank(888888), 6)
        self.assertTrue(db.is_creator(999999))
        self.assertTrue(db.is_allowed(888888, "promote"))

        txt_all, kb_all = build_permissions_view()
        self.assertIn("РЕДАКТОР ПРАВ", txt_all)
        self.assertGreaterEqual(len(kb_all.inline_keyboard), 5)
        txt_r2, kb_r2 = build_permissions_view(2)
        self.assertIn("Модератор", txt_r2)
        self.assertGreaterEqual(len(kb_r2.inline_keyboard), 10)

        self.assertTrue(db.add_creator(777777, 999999))
        self.assertEqual(db.get_rank(777777), 6)
        ok_env, _ = db.remove_creator(888888)
        self.assertFalse(ok_env)
        ok_dyn, _ = db.remove_creator(777777)
        self.assertTrue(ok_dyn)

        db.execute(
            "INSERT OR REPLACE INTO staff(user_id, rank, assigned_by, assigned_at, title) VALUES (?, ?, ?, ?, ?)",
            (555000, 5, 999999, utc_iso(), "Ст. админ"),
        )
        self.assertEqual(db.get_rank(555000), 5)
        self.assertTrue(db.is_allowed(555000, "remove_staff"))
        self.assertFalse(db.is_creator(555000))

    def test_iris_commands_end_to_end(self) -> None:
        async def run_checks() -> None:
            owner = SimpleNamespace(id=999999, full_name="Owner", username="owner", is_bot=False)
            target = SimpleNamespace(id=123456, full_name="Иван", username="ivan", is_bot=False)
            chat = SimpleNamespace(id=-10055, title="Ирис Чат", type="supergroup")

            async def _noop(*a, **kw):
                return None

            bot_mock = SimpleNamespace(
                set_chat_permissions=_noop,
                restrict_chat_member=_noop,
                delete_messages=_noop,
                delete_message=_noop,
                send_message=_noop,
            )
            ctx = SimpleNamespace(args=[], bot=bot_mock)

            # повысить 1 -> 2 -> 5 -> blocked 6 -> понизить -> разжаловать
            m1 = _DummyMessage("повысить 1", reply_user=target)
            self.assertTrue(await handle_iris_command(SimpleNamespace(effective_user=owner, effective_chat=chat, message=m1), ctx))
            self.assertEqual(db.get_rank(123456), 1)
            await handle_iris_command(SimpleNamespace(effective_user=owner, effective_chat=chat, message=_DummyMessage("повысить", reply_user=target)), ctx)
            self.assertEqual(db.get_rank(123456), 2)
            await handle_iris_command(SimpleNamespace(effective_user=owner, effective_chat=chat, message=_DummyMessage("повысить 5", reply_user=target)), ctx)
            self.assertEqual(db.get_rank(123456), 5)
            m6 = _DummyMessage("повысить 6", reply_user=target)
            await handle_iris_command(SimpleNamespace(effective_user=owner, effective_chat=chat, message=m6), ctx)
            self.assertEqual(db.get_rank(123456), 5)
            await handle_iris_command(SimpleNamespace(effective_user=owner, effective_chat=chat, message=_DummyMessage("понизить", reply_user=target)), ctx)
            self.assertEqual(db.get_rank(123456), 4)
            await handle_iris_command(SimpleNamespace(effective_user=owner, effective_chat=chat, message=_DummyMessage("разжаловать тест", reply_user=target)), ctx)
            self.assertEqual(db.get_rank(123456), 0)

            # -чат / + чат (with space!) / -смс / +смс
            m_close = _DummyMessage("-чат")
            self.assertTrue(await handle_iris_command(SimpleNamespace(effective_user=owner, effective_chat=chat, message=m_close), ctx))
            self.assertTrue(any("закрыт" in r for r in m_close.replies))

            m_open = _DummyMessage("+ чат")
            self.assertTrue(await handle_iris_command(SimpleNamespace(effective_user=owner, effective_chat=chat, message=m_open), ctx))
            self.assertTrue(any("открыт" in r for r in m_open.replies))

            m_dsms = _DummyMessage("- смс 5")
            self.assertTrue(await handle_iris_command(SimpleNamespace(effective_user=owner, effective_chat=chat, message=m_dsms), ctx))

            m_psms = _DummyMessage("+ смс", reply_user=target)
            self.assertTrue(await handle_iris_command(SimpleNamespace(effective_user=owner, effective_chat=chat, message=m_psms), ctx))
            self.assertTrue(any("+смс" in r for r in m_psms.replies))

            # Permissions editing: дк очистка 2 & право 1 очистка вкл
            self.assertTrue(await handle_iris_command(SimpleNamespace(effective_user=owner, effective_chat=chat, message=_DummyMessage("дк очистка 2")), ctx))
            self.assertEqual(db.fetchone("SELECT enabled FROM permissions WHERE rank=2 AND action='purge'")["enabled"], 1)
            self.assertEqual(db.fetchone("SELECT enabled FROM permissions WHERE rank=1 AND action='purge'")["enabled"], 0)
            self.assertTrue(await handle_iris_command(SimpleNamespace(effective_user=owner, effective_chat=chat, message=_DummyMessage("право 1 очистка вкл")), ctx))
            self.assertEqual(db.fetchone("SELECT enabled FROM permissions WHERE rank=1 AND action='purge'")["enabled"], 1)

            # кто админ & правила
            ma = _DummyMessage("кто админ")
            self.assertTrue(await handle_iris_command(SimpleNamespace(effective_user=owner, effective_chat=chat, message=ma), ctx))
            self.assertTrue(any("ПЕРСОНАЛ" in r for r in ma.replies))
            self.assertTrue(await handle_iris_command(SimpleNamespace(effective_user=owner, effective_chat=chat, message=_DummyMessage("+правила Не спамить!")), ctx))
            mr_get = _DummyMessage("правила")
            self.assertTrue(await handle_iris_command(SimpleNamespace(effective_user=target, effective_chat=chat, message=mr_get), ctx))
            self.assertTrue(any("Не спамить!" in r for r in mr_get.replies))

        asyncio.run(run_checks())

    def test_addcreator_delcreator_dm_only(self) -> None:
        async def run_checks() -> None:
            ctx = SimpleNamespace(args=["666666"], bot=None)
            msg_grp = _DummyMessage()
            await addcreator_cmd(
                SimpleNamespace(
                    effective_user=SimpleNamespace(id=999999, full_name="Owner", username="owner", is_bot=False),
                    effective_chat=SimpleNamespace(id=-1001, title="Chat", type="supergroup"),
                    message=msg_grp,
                ),
                ctx,
            )
            self.assertFalse(db.is_creator(666666))

            msg_dm = _DummyMessage()
            await addcreator_cmd(
                SimpleNamespace(
                    effective_user=SimpleNamespace(id=888888, full_name="CoOwner", username="coowner", is_bot=False),
                    effective_chat=SimpleNamespace(id=888888, title="", type="private"),
                    message=msg_dm,
                ),
                ctx,
            )
            self.assertTrue(db.is_creator(666666))

            msg_del_dm = _DummyMessage()
            await delcreator_cmd(
                SimpleNamespace(
                    effective_user=SimpleNamespace(id=888888, full_name="CoOwner", username="coowner", is_bot=False),
                    effective_chat=SimpleNamespace(id=888888, title="", type="private"),
                    message=msg_del_dm,
                ),
                ctx,
            )
            self.assertFalse(db.is_creator(666666))

        asyncio.run(run_checks())

    def test_farm_anti_exploit(self) -> None:
        uid = 222222
        db.touch_user(uid, "Фермер Тест", "farmer", local_dt=local_now())
        db.ensure_farm(uid)
        self.assertEqual(harvest_ready_plots(uid)[0], 0)
        self.assertTrue(plant_seed_for_user(uid, "wheat")[0])
        self.assertEqual(harvest_ready_plots(uid)[0], 0)
        self.assertEqual(water_plots(uid), 1)
        db.execute("UPDATE farm_plots SET ready_at=? WHERE user_id=? AND slot=1", (utc_iso(utc_now() - timedelta(seconds=5)), uid))
        self.assertEqual(harvest_ready_plots(uid)[0], 1)
        self.assertEqual(sell_all_crops(uid)[1], 85)

    def test_automod_filters(self) -> None:
        chat_id = -100123456
        db.ensure_chat(chat_id, "Тест Чат")
        db.execute("UPDATE chats SET automod_links=1, automod_caps=1, automod_words=1, flood_max_msgs=3, flood_window_sec=10 WHERE chat_id=?", (chat_id,))
        db.execute("INSERT OR IGNORE INTO banned_words(chat_id, word, added_by, created_at) VALUES (?, ?, ?, ?)", (chat_id, "спамслово", 999999, utc_iso()))
        row = db.ensure_chat(chat_id)
        self.assertIsNotNone(check_violation(row, 333, "https://example.com", now_ts=1.0))
        self.assertIsNotNone(check_violation(row, 334, "ЭТО ОЧЕНЬ ГРОМКИЙ КАПС", now_ts=1.0))
        self.assertIsNotNone(check_violation(row, 335, "Тут СпамСлово внутри", now_ts=1.0))
        self.assertIsNone(check_violation(row, 336, "1", now_ts=10.0))
        self.assertIsNone(check_violation(row, 336, "2", now_ts=11.0))
        self.assertIsNone(check_violation(row, 336, "3", now_ts=12.0))
        self.assertIsNotNone(check_violation(row, 336, "4", now_ts=13.0))

    def test_info_card_and_charts_png(self) -> None:
        now = local_now()
        chat_id = -100999
        db.ensure_chat(chat_id, "Главная группа")
        for _ in range(5):
            db.touch_user(444444, "Алексей Админ", "alex_admin", inc_message=True, chat_id=chat_id, local_dt=now)
        db.log_mod_action(chat_id, 555555, 444444, "warn", reason="Флуд", local_dt=now)
        card = build_info_card(444444, chat_id)
        self.assertIn("Алексей Админ", card)
        self.assertGreaterEqual(len(build_info_markup(999999, 444444, chat_id).inline_keyboard), 3)
        for fn in (lambda: charts.render_activity_chart(days=7), lambda: charts.render_moderation_chart(days=14), charts.render_staff_kpi_chart, charts.render_economy_chart):
            raw = fn().getvalue()
            self.assertTrue(raw.startswith(b"\x89PNG"))
            self.assertGreater(len(raw), 5000)

    def test_application_builder(self) -> None:
        app = build_application("123456:ABC-DEF_TESTTOKEN")
        cmds = set()
        for h in app.handlers.get(0, []):
            if hasattr(h, "commands"):
                cmds.update(h.commands)
        self.assertIn("addcreator", cmds)
        self.assertIn("delcreator", cmds)
        self.assertNotIn("schedule", cmds)


if __name__ == "__main__":
    unittest.main()
