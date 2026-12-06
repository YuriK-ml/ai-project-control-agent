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
from src.agent.settings import load_settings
from src.agent.scheduler import save_job, delete_job, load_state
from src.agent.trace import list_runs
from report_helpers import schedules, report
from test_agent_runner import response


SERVER_ID = "00000000-0000-4000-8000-000000000001"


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
        suffix = app.selectbox(key="agent_job_select").value or "new"
        app.text_input(key="agent_job_name_" + suffix).set_value("Контроль сроков")
        app.multiselect(key="agent_job_schedules_" + suffix).set_value(self.keys)
        app.text_area(key="agent_job_request_" + suffix).set_value(self.request)
        app.selectbox(key="agent_job_interval_" + suffix).set_value(12).run(timeout=20)
        self.button(app, "Создать задание" if suffix == "new" else "Сохранить задание").click().run(timeout=20)
        self.assertFalse(app.exception, app.exception)

    def test_settings_restore_after_fresh_session_without_calls(self):
        self.request = "  Особое внимание срокам\nи зависимостям.  "
        app = self.app()
        self.assertFalse(app.checkbox[0].value)
        self.select_and_save(app)
        job = load_settings(self.root / "data/agent_settings.json")["jobs"][0]
        self.assertFalse(job["enabled"])
        restored = self.app()
        restored.selectbox(key="agent_job_select").set_value(job["id"]).run(timeout=20)
        self.assertEqual(restored.multiselect[0].value, self.keys)
        self.assertEqual(restored.text_area[0].value, self.request)
        self.api.assert_not_called()
        self.assertFalse((self.root / "data/analysis_runs").exists())

    def test_legacy_settings_only_prefill_a_paused_new_job(self):
        path = self.root / "data/agent_settings.json"
        path.write_text(json.dumps({"schedules": self.keys, "interval_hours": 12,
                                    "analysis_request": "Прежняя задача", "enabled": True}), encoding="utf-8")
        original = path.read_bytes()
        app = self.app()
        self.assertEqual(app.text_area[0].value, "Прежняя задача")
        self.assertFalse(app.checkbox[0].value)
        self.assertTrue(any("не запускаются автоматически" in w.value for w in app.warning))
        self.assertEqual(path.read_bytes(), original)
        self.api.assert_not_called()

    def test_one_run_persists_json_opens_report_and_archive_and_blocks_double_click(self):
        self.request = "  Точная задача\nбез сокращений.  "
        app = self.app()
        self.select_and_save(app)
        self.button(app, "Запустить сейчас").click().run(timeout=20)
        self.assertFalse(app.exception, app.exception)
        self.create.assert_called_once()
        runs, errors = list_runs(self.root / "data/analysis_runs")
        self.assertEqual(errors, [])
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["analysis_request"], self.request)
        self.assertEqual(set(runs[0]["control_findings"]), {"v1", SERVER_ID})
        self.assertEqual(runs[0]["analysis_date"], date.today().isoformat())
        self.button(app, "Запустить сейчас").click().run(timeout=20)
        self.create.assert_called_once()
        self.button(app, "Открыть отчёт задания").click().run(timeout=20)
        self.assertTrue(any(h.value == "Управленческий отчёт" for h in app.header))
        self.assertFalse(app.expander)
        reopened = self.app()
        reopened.radio[0].set_value("Архив анализов").run(timeout=20)
        self.assertFalse(reopened.exception, reopened.exception)
        self.assertTrue(any(h.value == "Управленческий отчёт" for h in reopened.header))
        self.create.assert_called_once()
        self.rag.assert_not_called()
        self.generate.assert_not_called()

    def test_edit_enable_delete_and_manual_request_independence(self):
        app = self.app()
        self.request = "Контроль агента"
        self.select_and_save(app)
        job_id = app.selectbox(key="agent_job_select").value
        app.checkbox(key="agent_job_enabled_" + job_id).set_value(True)
        app.selectbox(key="agent_job_interval_" + job_id).set_value(3).run(timeout=20)
        self.button(app, "Сохранить задание").click().run(timeout=20)
        job = load_settings(self.root / "data/agent_settings.json")["jobs"][0]
        self.assertTrue(job["enabled"])
        self.assertEqual(job["interval_hours"], 3)
        self.assertIsNotNone(load_state(self.root)["jobs"][job_id]["next_run_at"])
        app.radio[0].set_value("Новый анализ").run(timeout=20)
        app.text_area(key="manual_analysis_request_input").set_value("Ручной акцент").run(timeout=20)
        app.radio[0].set_value("Настройки агента").run(timeout=20)
        app.selectbox(key="agent_job_select").set_value(job_id).run(timeout=20)
        self.assertEqual(app.text_area[0].value, self.request)
        self.button(app, "Удалить задание").click().run(timeout=20)
        self.assertEqual(load_settings(self.root / "data/agent_settings.json"), {"jobs": []})
        self.assertFalse(load_state(self.root)["jobs"])
        app.radio[0].set_value("Новый анализ").run(timeout=20)
        self.assertEqual(app.text_area[0].value, "Ручной акцент")
        self.api.assert_not_called()

    def test_failed_or_incomplete_agent_run_is_not_presented_as_success(self):
        for status in ("failed", "incomplete"):
            with self.subTest(status=status):
                self.create.return_value = response(status=status)
                app = self.app()
                self.select_and_save(app)
                self.button(app, "Запустить сейчас").click().run(timeout=20)
                self.assertFalse(app.exception, app.exception)
                self.assertTrue(any("не завершена успешно" in w.value for w in app.warning))
                self.assertFalse(app.success)

    def test_preparation_failure_never_calls_llm_and_survives_refresh(self):
        app = self.app()
        self.select_and_save(app)
        with patch("src.agent.scheduler.prepare_schedule_data", side_effect=ValueError("PRIVATE")):
            self.button(app, "Запустить сейчас").click().run(timeout=20)
        self.assertFalse(app.exception, app.exception)
        self.assertTrue(any("Результат: Ошибка" == t.value for t in app.text))
        self.assertNotIn("PRIVATE", str(app))
        app.run(timeout=20)
        self.api.assert_not_called()
        self.assertFalse((self.root / "data/analysis_runs").exists())


if __name__ == "__main__":
    unittest.main()
