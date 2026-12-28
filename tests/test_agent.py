import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ai_client import GeminiClient, extract_agent_tags, parse_json_safe, validate_quiz_question
from config import Settings, interactive_termux_setup, load_env_file, save_env_values
from storage import JsonStore
from tools import extract_urls, parse_reminder_time, read_document_text, split_message


class TestConfig(unittest.TestCase):
    def test_save_and_load_env_preserves_comments(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / ".env"
            env_path.write_text("# Comment\nOLD=1\nTG_TOKEN=old\n", encoding="utf-8")
            old_env = os.environ.copy()
            try:
                save_env_values({"TG_TOKEN": "123:ABC", "GEMINI_API_KEY": "AIzaTest"}, env_path=env_path)
                content = env_path.read_text(encoding="utf-8")
                self.assertIn("# Comment", content)
                self.assertIn("OLD=1", content)
                self.assertIn("TG_TOKEN=123:ABC", content)
                self.assertIn("GEMINI_API_KEY=AIzaTest", content)

                os.environ.pop("TG_TOKEN", None)
                os.environ.pop("GEMINI_API_KEY", None)
                loaded = load_env_file(env_path)
                self.assertEqual(loaded["TG_TOKEN"], "123:ABC")
                self.assertEqual(loaded["GEMINI_API_KEY"], "AIzaTest")
            finally:
                os.environ.clear()
                os.environ.update(old_env)

    def test_interactive_setup_prompts_and_saves(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / ".env"
            old_env = os.environ.copy()
            try:
                for k in ("TG_TOKEN", "GEMINI_API_KEY", "API_KEY", "OWNER_ID", "GEMINI_MODEL"):
                    os.environ.pop(k, None)
                inputs = iter(["999999:ValidToken", "AIzaFakeKey123", "12345", "1"])
                with (
                    mock.patch("sys.stdin.isatty", return_value=True),
                    mock.patch("builtins.input", lambda _: next(inputs)),
                    mock.patch("config._verify_telegram_token", return_value=(True, "@aziz_bot")),
                    mock.patch("config._verify_gemini_key", return_value=(True, "OK")),
                ):
                    cfg = interactive_termux_setup(force=True, env_path=env_path)
                self.assertEqual(cfg.tg_token, "999999:ValidToken")
                self.assertEqual(cfg.gemini_api_key, "AIzaFakeKey123")
                self.assertEqual(cfg.owner_id, 12345)
                self.assertEqual(cfg.model, "gemini-2.5-flash")
                self.assertTrue(env_path.exists())
            finally:
                os.environ.clear()
                os.environ.update(old_env)


class TestStorage(unittest.TestCase):
    def test_history_facts_notes_and_reminders(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "memory.json"
            store = JsonStore(db_path)
            store.add_history(101, "Sálem", "Sálem, dos!")
            store.add_fact(101, "Atı: Dilshod")
            store.add_fact(101, "Atı: Dilshod")  # deduplicated
            note = store.add_note(101, "Python úyreniw")
            store.toggle_or_delete_note(101, note["id"], delete=False)

            c = store.chat(101)
            c["remind"] = "20:00"
            store.save()

            reloaded = JsonStore(db_path)
            rc = reloaded.chat(101)
            self.assertEqual(len(rc["history"]), 2)
            self.assertEqual(rc["facts"], ["Atı: Dilshod"])
            self.assertTrue(rc["notes"][0]["done"])
            self.assertEqual(len(reloaded.all_reminders()), 1)

            reloaded.clear_chat_memory(101, keep_facts=True)
            self.assertEqual(reloaded.chat(101)["history"], [])
            self.assertEqual(reloaded.chat(101)["facts"], ["Atı: Dilshod"])


class TestTools(unittest.TestCase):
    def test_split_message(self):
        long_text = ("Sálem qaraqalpaqsha tekst.\n\n" * 300).strip()
        chunks = split_message(long_text, limit=3900)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(c) <= 3900 for c in chunks))
        self.assertIn("Sálem", chunks[0])

    def test_pure_python_docx_reader(self):
        with tempfile.TemporaryDirectory() as tmp:
            docx_path = Path(tmp) / "sample.docx"
            xml_doc = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                "<w:body><w:p><w:r><w:t>Qaraqalpaqstan Respublikası</w:t></w:r></w:p>"
                "<w:p><w:r><w:t>Nókis qalası</w:t></w:r></w:p></w:body></w:document>"
            )
            with zipfile.ZipFile(docx_path, "w") as zf:
                zf.writestr("word/document.xml", xml_doc)
            extracted = read_document_text(str(docx_path))
            self.assertIn("Qaraqalpaqstan Respublikası", extracted)
            self.assertIn("Nókis qalası", extracted)

    def test_parse_reminder_time_and_urls(self):
        self.assertEqual(parse_reminder_time("8:05"), "08:05")
        self.assertEqual(parse_reminder_time("23:59"), "23:59")
        with self.assertRaises(ValueError):
            parse_reminder_time("25:00")
        urls = extract_urls("Mına maqalanı oqı: https://example.com/news?a=1 rahmet")
        self.assertEqual(urls, ["https://example.com/news?a=1"])


class TestAIClient(unittest.TestCase):
    def test_parse_json_and_validate_quiz(self):
        raw = '```json\n{"question": "Nókis qayerde?", "options": ["Qaraqalpaqstan", "Xiva"], "correct": "B", "explanation": "Paytaxt"}\n```'
        parsed = parse_json_safe(raw)
        q = validate_quiz_question(parsed)
        self.assertEqual(q["correct"], 1)
        self.assertEqual(q["options"][q["correct"]], "Xiva")

        # Out-of-bounds index safely clamped
        q2 = validate_quiz_question({"question": "Test", "options": ["A", "B"], "correct": 99})
        self.assertEqual(q2["correct"], 0)

    def test_extract_agent_tags(self):
        text = "Búgin hawa ashıq boladı ☀️ [YAD_SAQLA: Nókiste jasaydı]"
        cleaned, sq, mems = extract_agent_tags(text)
        self.assertEqual(cleaned, "Búgin hawa ashıq boladı ☀️")
        self.assertIsNone(sq)
        self.assertEqual(mems, ["Nókiste jasaydı"])

        text2 = "[IZLE: Nukus weather today]"
        cleaned2, sq2, mems2 = extract_agent_tags(text2)
        self.assertEqual(cleaned2, "")
        self.assertEqual(sq2, "Nukus weather today")
        self.assertEqual(mems2, [])

    def test_payload_role_alternation(self):
        cfg = Settings(tg_token="1:a", gemini_api_key="k")
        client = GeminiClient(cfg)
        history = [
            {"role": "assistant", "content": "Old model message"},
            {"role": "user", "content": "Sálem"},
            {"role": "user", "content": "Qalaysań?"},
            {"role": "assistant", "content": "Jaqsı!"},
        ]
        payload = client._build_payload([{"text": "Búgin ne jańalıq?"}], history=history)
        roles = [c["role"] for c in payload["contents"]]
        self.assertEqual(roles, ["user", "model", "user"])


class TestBotHandlers(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        import types

        tg = types.ModuleType("telegram")
        tg.BotCommand = lambda cmd, desc: (cmd, desc)
        tg.InlineKeyboardButton = type("InlineKeyboardButton", (), {"__init__": lambda self, text, callback_data=None: setattr(self, "text", text) or setattr(self, "cb", callback_data)})
        tg.InlineKeyboardMarkup = type("InlineKeyboardMarkup", (), {"__init__": lambda self, rows: setattr(self, "rows", rows)})
        tg.Update = type("Update", (), {})

        tg_ext = types.ModuleType("telegram.ext")
        tg_ext.Application = type("Application", (), {})
        tg_ext.CallbackQueryHandler = object
        tg_ext.CommandHandler = object
        tg_ext.MessageHandler = object
        tg_ext.filters = types.SimpleNamespace(
            Document=types.SimpleNamespace(ALL=1), PHOTO=2, VOICE=3, TEXT=4, COMMAND=5
        )
        tg_ext.ContextTypes = types.SimpleNamespace(DEFAULT_TYPE=object)

        sys.modules.setdefault("telegram", tg)
        sys.modules.setdefault("telegram.ext", tg_ext)

    async def test_commands_and_chat_flow(self):
        import bot

        with tempfile.TemporaryDirectory() as tmp:
            bot.settings = Settings(tg_token="1:a", gemini_api_key="k", owner_id=0)
            bot.store = JsonStore(Path(tmp) / "mem.json")
            bot.ai = GeminiClient(bot.settings)

            sent_msgs = []

            async def fake_send_chat_action(cid, action):
                pass

            async def fake_send_message(cid, text, reply_markup=None):
                sent_msgs.append((cid, text, reply_markup))

            update = mock.MagicMock()
            update.effective_chat.id = 777
            update.effective_user.id = 777
            update.effective_user.first_name = "Dilshod"
            update.callback_query = None
            update.message.text = "Sálem, men Nókistenmen"

            context = mock.MagicMock()
            context.args = ["Ertenge", "kitap", "oqıw"]
            context.bot.send_chat_action = fake_send_chat_action
            context.bot.send_message = fake_send_message

            await bot.cmd_note(update, context)
            self.assertIn("Saqlandı", sent_msgs[-1][1])

            context.args = ["20:30", "Sabaq"]
            with mock.patch("bot.schedule_daily_job"):
                await bot.cmd_remind(update, context)
            self.assertIn("20:30", sent_msgs[-1][1])

            with mock.patch.object(
                bot.ai,
                "chat_with_tools",
                new=mock.AsyncMock(return_value=("Sálem Dilshod, Nókiste jaqsı waqıtpa?", ["Nókisten"])),
            ):
                await bot.on_text(update, context)

            self.assertIn("Nókisten", bot.store.chat(777)["facts"])
            self.assertIn("Sálem Dilshod", sent_msgs[-1][1])

            # Test owner lock toggles properly
            with mock.patch("bot.save_env_values"):
                await bot.cmd_lock(update, context)
            self.assertEqual(bot.settings.owner_id, 777)

            other_update = mock.MagicMock()
            other_update.effective_user.id = 999
            other_update.callback_query = None
            other_update.effective_chat.send_message = mock.AsyncMock()
            self.assertTrue(await bot.reject_if_unauthorized(other_update))


if __name__ == "__main__":
    unittest.main()
