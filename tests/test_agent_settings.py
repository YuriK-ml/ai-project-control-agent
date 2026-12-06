import json
import os
import tempfile
import unittest
from contextlib import ExitStack
from datetime import date
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

import streamlit_app as ui
from src.agent.settings import load_settings, save_settings
from src.agent.trace import list_runs
from report_helpers import schedules, report
from test_agent_runner import response


SERVER_ID = "00000000-0000-4000-8000-000000000001"


class AgentSettingsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "data/agent_settings.json"
        self.keys = ["schedule_01", "project_server:" + SERVER_ID]

    def test_save_reload_and_invalid_settings_preserve_previous_file(self):
        self.assertEqual(load_settings(self.path), {"schedules": [], "interval_hours": 24, "analysis_request": ""})
        for interval in (12, 24):
            save_settings(self.path, self.keys, interval)
            self.assertEqual(load_settings(self.path), {"schedules": self.keys, "interval_hours": interval, "analysis_request": ""})
        original = self.path.read_bytes()
        for keys, interval in (([], 24), (self.keys, 1), (self.keys, True), (["../secret"], 12),
                               (["project_server:bad"], 24), (["schedule_01"] * 2, 24)):
            with self.subTest(keys=keys, interval=interval), self.assertRaises(ValueError):
                save_settings(self.path, keys, interval)
            self.assertEqual(self.path.read_bytes(), original)
        self.path.write_text('{"schedules": "bad"}', encoding="utf-8")
        with self.assertRaises(ValueError):
            load_settings(self.path)

    def test_atomic_save_failure_preserves_existing_settings(self):
        save_settings(self.path, self.keys, 12)
        with patch("src.agent.settings.os.replace", side_effect=OSError("No write")), self.assertRaises(OSError):
            save_settings(self.path, self.keys, 24)
        self.assertEqual(load_settings(self.path)["interval_hours"], 12)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_exact_request_roundtrip_legacy_default_and_invalid_text(self):
        request = "  Проверить риски сроков\nи решения руководителя.  "
        save_settings(self.path, self.keys, 12, request)
        self.assertEqual(load_settings(self.path)["analysis_request"], request)
        original = self.path.read_bytes()
        for value in (None, 42, "x" * 2001):
            with self.assertRaises(ValueError):
                save_settings(self.path, self.keys, 12, value)
            self.assertEqual(self.path.read_bytes(), original)
        self.path.write_text(json.dumps({"schedules": self.keys, "interval_hours": 24}), encoding="utf-8")
        self.assertEqual(load_settings(self.path)["analysis_request"], "")


class AgentSettingsInterfaceTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / "data/fixtures/planr/schedule_01").mkdir(parents=True)
        self.keys = ["schedule_01", "project_server:" + SERVER_ID]
        self.request = ""
        self.sources = schedules(2)
        self.sources[1].version_id = SERVER_ID
        self.sources[1].source_system = "project_server"
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(ui, "__file__", str(self.root / "streamlit_app.py")))
        self.stack.enter_context(patch.object(ui, "load_dotenv"))
        self.stack.enter_context(patch.object(ui.st, "image"))
        self.stack.enter_context(patch.object(ui, "render_knowledge_base"))
        self.stack.enter_context(patch.object(ui, "load_schedule_names", return_value={"schedule_01": "Project 1"}))
        self.stack.enter_context(patch.object(ui, "load_project_server_names", return_value={SERVER_ID: "Project 2"}))
        self.stack.enter_context(patch("src.agent.preparation.load_project_schedule", return_value=self.sources[0]))
        self.stack.enter_context(patch("src.agent.preparation.load_project_server_schedule", return_value=self.sources[1]))
        self.stack.enter_context(patch.dict(os.environ, {"OPENAI_API_KEY": "synthetic-test"}))
        self.api = self.stack.enter_context(patch("openai.OpenAI"))
        self.create = self.api.return_value.__enter__.return_value.responses.create
        self.create.return_value = response(text=json.dumps(report(["v1", SERVER_ID])))
        self.rag = self.stack.enter_context(patch("src.agent.tools.search_regulations", side_effect=AssertionError("No RAG")))
        self.generate = self.stack.enter_context(patch.object(ui, "generate_letters", side_effect=AssertionError("No letters")))
        self.stack.enter_context(patch.object(ui, "load_letters", return_value=None))

    def app(self):
        app = AppTest.from_string("import streamlit_app as ui\nui.main()").run(timeout=20)
        self.assertFalse(app.exception, app.exception)
        self.assertNotIn("Агентный контроль (экспериментальный)", [b.label for b in app.button])
        self.assertNotIn("Выводить трассу в терминал", [c.label for c in app.checkbox])
        app.radio[0].set_value("Настройки агента").run(timeout=20)
        self.assertFalse(app.exception, app.exception)
        return app

    @staticmethod
    def button(app, label):
        return next(b for b in app.button if b.label == label)

    def select_and_save(self, app):
        app.multiselect[0].set_value(self.keys)
        app.text_area(key="agent_settings_request").set_value(self.request)
        app.selectbox(key="agent_settings_interval").set_value(12).run(timeout=20)
        self.button(app, "Сохранить настройки").click().run(timeout=20)
        self.assertFalse(app.exception, app.exception)

    def test_settings_restore_after_fresh_session_without_calls(self):
        self.request = "  Особое внимание срокам\nи зависимостям.  "
        app = self.app()
        self.assertTrue(self.button(app, "Запустить проверку сейчас").disabled)
        self.select_and_save(app)
        restored = self.app()
        self.assertEqual(restored.multiselect[0].value, self.keys)
        self.assertEqual(restored.selectbox(key="agent_settings_interval").value, 12)
        self.assertEqual(restored.text_area(key="agent_settings_request").value, self.request)
        self.assertTrue(any("Автоматический запуск по расписанию пока не настроен" in i.value for i in restored.info))
        self.api.assert_not_called()
        self.assertFalse((self.root / "data/analysis_runs").exists())

    def test_one_run_persists_json_opens_report_and_archive_and_blocks_double_click(self):
        self.request = "Сохранённая задача"
        app = self.app()
        self.select_and_save(app)
        actual_request = "  Текущая задача\nбез сокращений.  "
        app.text_area(key="agent_settings_request").set_value(actual_request).run(timeout=20)
        self.button(app, "Запустить проверку сейчас").click().run(timeout=20)
        self.assertFalse(app.exception, app.exception)
        self.create.assert_called_once()
        runs, errors = list_runs(self.root / "data/analysis_runs")
        self.assertEqual(errors, [])
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["analysis_date"], date.today().isoformat())
        self.assertEqual(runs[0]["analysis_request"], actual_request)
        self.assertEqual(load_settings(self.root / "data/agent_settings.json")["analysis_request"], self.request)
        self.assertEqual(set(runs[0]["control_findings"]), {"v1", SERVER_ID})
        self.assertEqual([len(v) for v in runs[0]["control_findings"].values()], [1, 1])
        context = json.loads(self.create.call_args.kwargs["input"][0]["content"])
        self.assertEqual(len(context["schedules"]), 2)
        self.assertEqual(context["analysis_request"], actual_request)
        self.button(app, "Запустить проверку сейчас").click().run(timeout=20)
        self.create.assert_called_once()
        self.button(app, "Открыть отчёт").click().run(timeout=20)
        self.assertTrue(any(h.value == "Управленческий отчёт" for h in app.header))
        self.assertFalse(app.expander)
        self.assertNotIn("project_analysis", app.session_state)
        reopened = self.app()
        self.assertTrue(any("Проверка завершена успешно" in s.value for s in reopened.success))
        reopened.radio[0].set_value("Архив анализов").run(timeout=20)
        self.assertFalse(reopened.exception, reopened.exception)
        self.assertTrue(any(h.value == "Управленческий отчёт" for h in reopened.header))
        self.create.assert_called_once()
        self.rag.assert_not_called()
        self.generate.assert_not_called()

    def test_agent_and_manual_requests_are_independent_across_navigation(self):
        app = self.app()
        self.request = "Контроль агента"
        self.select_and_save(app)
        app.radio[0].set_value("Новый анализ").run(timeout=20)
        manual = app.text_area(key="manual_analysis_request_input")
        self.assertEqual(manual.value, "")
        manual.set_value("Ручной акцент").run(timeout=20)
        app.radio[0].set_value("Настройки агента").run(timeout=20)
        self.assertEqual(app.text_area(key="agent_settings_request").value, self.request)
        self.request = "Другой акцент агента"
        self.select_and_save(app)
        app.radio[0].set_value("Новый анализ").run(timeout=20)
        self.assertEqual(app.text_area(key="manual_analysis_request_input").value, "Ручной акцент")
        self.api.assert_not_called()

    def test_failed_or_incomplete_agent_run_is_not_presented_as_success(self):
        for status in ("failed", "incomplete"):
            with self.subTest(status=status):
                self.create.return_value = response(status=status)
                app = self.app()
                self.select_and_save(app)
                self.button(app, "Запустить проверку сейчас").click().run(timeout=20)
                self.assertFalse(app.exception, app.exception)
                self.assertTrue(any("не завершена успешно" in w.value for w in app.warning))
                self.assertFalse(app.success)

    def test_preparation_failure_never_calls_llm_and_survives_refresh(self):
        app = self.app()
        self.select_and_save(app)
        with patch.object(ui, "prepare_schedule_data", side_effect=ValueError("PRIVATE")):
            self.button(app, "Запустить проверку сейчас").click().run(timeout=20)
        self.assertFalse(app.exception, app.exception)
        self.assertTrue(app.error)
        self.assertNotIn("PRIVATE", app.error[0].value)
        app.run(timeout=20)
        self.api.assert_not_called()
        self.assertFalse((self.root / "data/analysis_runs").exists())


if __name__ == "__main__":
    unittest.main()
