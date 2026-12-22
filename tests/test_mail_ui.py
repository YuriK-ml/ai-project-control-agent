import json
import tempfile
import smtplib
import unittest
from contextlib import ExitStack
from datetime import date
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest
from report_helpers import schedules, report
from src.agent.result import validate_result
from src.agent.trace import new_run, save_run
from src.agent.letters import load_letters
from src.mail.actions import load_actions, record_decision, approve_and_send
from src.mail.recipients import load_recipients, save_recipient
from src.mail.smtp import smtp_settings
import streamlit_app as ui


CONFIG = {"SMTP_HOST": "smtp.example.test", "SMTP_PORT": "465", "SMTP_USER": "synthetic-user",
          "SMTP_PASSWORD": "synthetic-password", "SMTP_FROM": "sender@example.test"}


class MailInterfaceTest(unittest.TestCase):
    def test_english_drafts_support_existing_decisions_and_mock_smtp_without_regeneration(self):
        self.set_english_drafts()
        before = {path: path.read_bytes() for path in self.source_bytes}
        recipient = save_recipient("Test manager", "recipient@example.test", path=self.book)
        app = self.app()
        self.assertTrue(all(w.value.startswith("Dear Project Manager,") for w in app.text_area))
        self.widget(app.selectbox, "mail_recipient_", "v1").set_value(recipient["id"])
        self.widget(app.button, "mail_defer_", "v1").click().run(timeout=20)
        app = self.app()
        self.assertEqual(self.widget(app.text_area, "mail_body_", "v1").value,
                         "Dear Project Manager,\n\nPlease confirm the current schedule status.")
        self.widget(app.button, "mail_reject_", "v2").click().run(timeout=20)
        self.widget(app.button, "mail_send_", "v1").click().run(timeout=20)
        self.assertFalse(app.exception, app.exception)
        self.smtp.return_value.send_message.assert_called_once()
        message = self.smtp.return_value.send_message.call_args.args[0]
        self.assertTrue(message.get_content().startswith("Dear Project Manager,"))
        app = self.app()
        self.assertFalse(any(b.key.startswith("mail_send_") and b.key.endswith("v1") for b in app.button))
        self.smtp.return_value.send_message.assert_called_once()
        self.openai.assert_not_called()
        self.generate.assert_not_called()
        for path, content in before.items():
            self.assertEqual(path.read_bytes(), content)

    def set_english_drafts(self):
        self.run["output_language"] = "en"
        (self.root / "runs" / (self.run["run_id"] + ".json")).write_text(json.dumps(self.run), encoding="utf-8")
        for letter in self.drafts["letters"]:
            letter["subject"] = "Schedule clarification: " + letter["name"]
            letter["body"] = "Dear Project Manager,\n\nPlease confirm the current schedule status."
        self.draft_path.write_text(json.dumps(self.drafts), encoding="utf-8")

    def setUp(self):
        role = patch("ui_access.current_role", return_value="full")
        role.start()
        self.addCleanup(role.stop)
        temporary = tempfile.TemporaryDirectory(); self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name); self.book = self.root / "recipients.json"
        self.actions = self.root / "actions"; self.letters = self.root / "letters"
        self.letters.mkdir(); self.config = CONFIG.copy()
        sources = schedules(); sources[1].source_system = "project_server"
        run = new_run("agent", sources, {}, date(2026, 12, 5), "synthetic-model")
        run["management_result"] = validate_result(json.dumps(report()), sources, [])
        run["status"] = "completed"; self.run = save_run(run, self.root / "runs")
        self.drafts = {"run_id": run["run_id"], "prepared_at": self.run["finished_at"], "model": "synthetic-model",
                       "metrics": {"input_tokens": None, "output_tokens": None, "total_tokens": None},
                       "letters": [{"version_id": s.version_id, "name": s.name, "subject": "Исходная тема",
                                    "body": "Добрый день! Исходный AI-черновик."} for s in sources]}
        self.draft_path = self.letters / (run["run_id"] + ".json")
        self.draft_path.write_text(json.dumps(self.drafts), encoding="utf-8")
        self.source_bytes = {p: p.read_bytes() for p in (self.draft_path, self.root / "runs" / (run["run_id"] + ".json"))}
        stack = ExitStack(); self.addCleanup(stack.close)
        stack.enter_context(patch.object(ui, "load_letters", side_effect=lambda r: load_letters(r, directory=self.letters)))
        stack.enter_context(patch.object(ui, "load_recipients", side_effect=lambda: load_recipients(self.book)))
        stack.enter_context(patch.object(ui, "save_recipient", side_effect=lambda *a, **kw: save_recipient(*a, **kw, path=self.book)))
        stack.enter_context(patch.object(ui, "load_actions", side_effect=lambda *a: load_actions(*a, directory=self.actions)))
        stack.enter_context(patch.object(ui, "record_decision", side_effect=lambda *a: record_decision(
            *a, directory=self.actions, recipients_path=self.book)))
        stack.enter_context(patch.object(ui, "approve_and_send", side_effect=lambda *a: approve_and_send(
            *a, directory=self.actions, recipients_path=self.book, env=self.config)))
        stack.enter_context(patch.object(ui, "smtp_settings", side_effect=lambda: smtp_settings(self.config)))
        self.smtp = stack.enter_context(patch("src.mail.smtp.smtplib.SMTP_SSL"))
        self.smtp.return_value.send_message.return_value = {}
        self.openai = stack.enter_context(patch("openai.OpenAI", side_effect=AssertionError("No LLM allowed")))
        self.generate = stack.enter_context(patch.object(ui, "generate_letters", side_effect=AssertionError("No generation on reopen")))
        self.loader = stack.enter_context(patch("src.agent.preparation.load_project_schedule", side_effect=AssertionError("No source reads")))
        self.rag = stack.enter_context(patch("src.rag.search.search", side_effect=AssertionError("No RAG")))
        self.code = "from pathlib import Path\nimport streamlit_app as ui\nui.render_archive(Path(" + repr(str(self.root / "runs")) + "))"

    def app(self):
        app = AppTest.from_string(self.code).run(timeout=20)
        self.assertFalse(app.exception, app.exception)
        return app

    @staticmethod
    def widget(elements, prefix, version=""):
        return next(e for e in elements if e.key and e.key.startswith(prefix) and e.key.endswith(version))

    def test_edit_defer_f5_reject_approve_and_offline_reopen_from_archive(self):
        app = self.app()
        self.smtp.assert_not_called(); self.generate.assert_not_called()
        self.widget(app.text_input, "mail_directory_name_").set_value("Тестовый руководитель")
        self.widget(app.text_input, "mail_directory_email_").set_value("recipient@example.test")
        self.widget(app.button, "mail_directory_save").click().run(timeout=20)
        self.assertFalse(app.exception, app.exception)
        recipient = load_recipients(self.book)[0]
        self.widget(app.text_input, "mail_subject_", "v1").set_value("Уточнение сроков")
        self.widget(app.text_area, "mail_body_", "v1").set_value("Добрый день! Просим уточнить состояние работ.")
        self.widget(app.selectbox, "mail_recipient_", "v1").set_value(recipient["id"])
        self.widget(app.button, "mail_defer_", "v1").click().run(timeout=20)
        self.assertFalse(app.exception, app.exception)
        self.smtp.assert_not_called()
        app = self.app()  # A fresh session, like F5 or restarting the application.
        self.assertEqual(self.widget(app.text_input, "mail_subject_", "v1").value, "Уточнение сроков")
        self.assertEqual(self.widget(app.selectbox, "mail_recipient_", "v1").value, recipient["id"])
        self.widget(app.button, "mail_reject_", "v2").click().run(timeout=20)
        self.assertFalse(app.exception, app.exception)
        self.assertFalse(any(b.key.endswith("v2") and b.key.startswith("mail_send_") for b in app.button))
        self.widget(app.button, "mail_send_", "v1").click().run(timeout=20)
        self.assertFalse(app.exception, app.exception)
        self.smtp.return_value.send_message.assert_called_once()
        message = self.smtp.return_value.send_message.call_args.args[0]
        self.assertEqual(str(message["Subject"]), "Уточнение сроков")
        self.assertEqual(message.get_content().strip(), "Добрый день! Просим уточнить состояние работ.")
        self.assertEqual(str(message["To"]), recipient["email"])
        self.assertFalse(any(b.key.endswith("v1") and b.key.startswith("mail_send_") for b in app.button))
        save_recipient("Новое имя", "changed@example.test", recipient_id=recipient["id"], path=self.book)
        self.config.clear()
        app = self.app()
        self.assertTrue(any("recipient@example.test" in t.value for t in app.text))
        self.assertTrue(self.widget(app.button, "mail_send_", "v3").disabled)
        self.assertIn("Уточнение сроков", app.code[0].value)
        self.smtp.return_value.send_message.assert_called_once()
        self.openai.assert_not_called(); self.generate.assert_not_called(); self.rag.assert_not_called(); self.loader.assert_not_called()
        for path, value in self.source_bytes.items(): self.assertEqual(path.read_bytes(), value)

    def test_missing_smtp_disables_send_but_saves_edits_without_recipient(self):
        self.config.clear(); app = self.app()
        self.assertTrue(all(b.disabled for b in app.button if b.key.startswith("mail_send_")))
        self.widget(app.text_input, "mail_subject_", "v3").set_value("Сохранено без SMTP")
        self.widget(app.button, "mail_defer_", "v3").click().run(timeout=20)
        app = self.app()
        self.assertEqual(self.widget(app.text_input, "mail_subject_", "v3").value, "Сохранено без SMTP")
        self.smtp.assert_not_called()

    def test_archive_and_letter_times_display_moscow_without_changing_json(self):
        stamp = "2026-12-05T22:54:25.725898+00:00"
        display = "06.12.2026, 01:54 МСК"
        self.run.update(started_at=stamp, finished_at=stamp)
        for project in self.run["management_result"]["projects"]:
            project["assessed_at"] = stamp
        run_path = self.root / "runs" / (self.run["run_id"] + ".json")
        run_path.write_text(json.dumps(self.run), encoding="utf-8")
        self.drafts["prepared_at"] = stamp
        self.draft_path.write_text(json.dumps(self.drafts), encoding="utf-8")
        recipient = save_recipient("Адресат", "recipient@example.test", path=self.book)
        with patch("src.mail.actions._now", return_value=stamp):
            approve_and_send(self.run, self.drafts, "v1", "Тема", "Текст", recipient["id"],
                             directory=self.actions, recipients_path=self.book, env=self.config)
        action_path = self.actions / (self.run["run_id"] + ".json")
        before = {path: path.read_bytes() for path in (run_path, self.draft_path, action_path)}
        app = self.app()
        self.assertIn(display, app.selectbox[0].options[0])
        self.assertTrue(any("Выполнение: " + display + " — " + display == text.value for text in app.text))
        self.assertTrue(any(text.value == "Дата анализа: 2026-12-05" for text in app.text))
        captions = [caption.value for caption in app.caption]
        for prefix in ("Подготовлены: ", "Решение: ", "Попытка SMTP: ", "Результат зафиксирован: "):
            self.assertTrue(any(prefix + display in value for value in captions), prefix)
        self.assertTrue(any("Оценка: " + display in value for value in captions))
        for path, contents in before.items():
            self.assertEqual(path.read_bytes(), contents)
            self.assertIn(stamp, path.read_text(encoding="utf-8"))
        self.openai.assert_not_called()

    def test_smtp_failure_is_displayed_and_refresh_does_not_repeat_attempt(self):
        recipient = save_recipient("Синтетический адресат", "recipient@example.test", path=self.book)
        self.smtp.return_value.login.side_effect = smtplib.SMTPAuthenticationError(535, b"Synthetic denial")
        app = self.app()
        self.widget(app.selectbox, "mail_recipient_", "v1").set_value(recipient["id"]).run(timeout=20)
        self.assertFalse(self.widget(app.button, "mail_send_", "v1").disabled)
        self.widget(app.button, "mail_send_", "v1").click().run(timeout=20)
        self.assertFalse(app.exception, app.exception)
        self.assertTrue(any("Отправка не выполнена. Можно исправить причину и повторить" in t.value for t in app.text))
        app = self.app()
        self.assertEqual(self.widget(app.button, "mail_send_", "v1").label, "Повторить отправку")
        self.smtp.return_value.login.assert_called_once()
        self.smtp.return_value.send_message.assert_not_called()
        self.smtp.return_value.login.side_effect = None
        self.widget(app.text_input, "mail_subject_", "v1").set_value("Тема после исправления")
        self.widget(app.button, "mail_send_", "v1").click().run(timeout=20)
        self.assertFalse(app.exception, app.exception)
        self.smtp.return_value.send_message.assert_called_once()
        self.assertEqual(str(self.smtp.return_value.send_message.call_args.args[0]["Subject"]), "Тема после исправления")
        app = self.app()
        self.assertFalse(any(b.key.startswith("mail_send_") and b.key.endswith("v1") for b in app.button))
        self.assertTrue(any("SMTPAuthenticationError" in c.value for c in app.caption))
        self.smtp.return_value.send_message.assert_called_once()
