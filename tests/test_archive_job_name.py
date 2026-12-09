import json
import os
import tempfile
import unittest
from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

import streamlit_app as ui
from src.agent import scheduler
from src.agent.runner import run_agent
from src.agent.trace import load_run
from report_helpers import schedules, report
from test_agent_runner import response
import test_agent_scheduler as scheduler_fixture
import test_mail_ui as mail_fixture


class ScheduledJobNameTest(unittest.TestCase):
    setUp = scheduler_fixture.SchedulerTest.setUp
    agent = scheduler_fixture.SchedulerTest.agent
    job = scheduler_fixture.SchedulerTest.job

    def test_due_and_manual_runs_receive_name_at_time_of_launch(self):
        job_id = self.job(name="Первое название")
        self.now += timedelta(hours=1)
        scheduler.run_due(self.root)
        self.assertEqual(self.run.call_args.kwargs["job_name"], "Первое название")
        self.job(name="Новое название", job_id=job_id)
        scheduler.run_due(self.root, job_id=job_id)
        self.assertEqual(self.run.call_args.kwargs["job_name"], "Новое название")
        self.assertEqual(self.run.call_args_list[0].kwargs["job_name"], "Первое название")


class JobNameArchiveTest(unittest.TestCase):
    def test_runner_saves_snapshot_without_adding_it_to_llm_context_and_validates_optional_field(self):
        sources = schedules(1)
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {"OPENAI_API_KEY": "synthetic-test"}), patch("openai.OpenAI") as api:
            create = api.return_value.__enter__.return_value.responses.create
            create.return_value = response(text=json.dumps(report(["v1"])))
            for name in (None, "Контроль сроков"):
                result = run_agent(sources, {"v1": []}, date(2026, 12, 9), job_name=name,
                                   trace_directory=Path(temporary), terminal_output=False)
                self.assertEqual(result["status"], "completed")
                path = Path(temporary) / (result["run_id"] + ".json")
                original = path.read_bytes()
                loaded = load_run(path)
                if name is None:
                    self.assertNotIn("job_name", loaded)
                else:
                    self.assertEqual(loaded["job_name"], name)
                    self.assertNotIn(name, create.call_args.kwargs["input"][0]["content"])
                self.assertEqual(path.read_bytes(), original)
                for bad in (None, 42, "", "  ", "x" * 201):
                    value = deepcopy(result)
                    value["job_name"] = bad
                    path.write_text(json.dumps(value), encoding="utf-8")
                    with self.assertRaises(ValueError):
                        load_run(path)
                value["job_name"] = "x" * 200
                path.write_text(json.dumps(value), encoding="utf-8")
                self.assertEqual(load_run(path)["job_name"], "x" * 200)
            self.assertEqual(create.call_count, 2)


class JobNamePresentationTest(unittest.TestCase):
    setUp = mail_fixture.MailInterfaceTest.setUp

    def test_ru_en_labels_use_run_ids_with_duplicate_names_and_legacy_fallback(self):
        current = deepcopy(self.run)
        current["job_name"] = "Контроль сроков"
        duplicate = deepcopy(current)
        duplicate["run_id"] = "00000000-0000-4000-8000-000000000002"
        legacy = deepcopy(self.run)
        legacy.pop("job_name", None)
        legacy["run_id"] = "00000000-0000-4000-8000-000000000003"
        with patch.object(ui, "list_runs", return_value=([current, duplicate, legacy], [])), patch.object(ui, "render_letters"):
            code = 'import streamlit as st\nfrom pathlib import Path\nimport streamlit_app as ui\nst.selectbox("RU / EN", ("RU", "EN"), key="ui_language")\nui.render_archive(Path("unused"))'
            app = AppTest.from_string(code).run(timeout=20)
            self.assertFalse(app.exception, app.exception)
            picker = app.selectbox(key="report_run_id")
            stamp = ui.format_moscow_time(current["started_at"])
            self.assertEqual(picker.options, [stamp + " · Контроль сроков", stamp + " · Контроль сроков", stamp + " · Архивный анализ"])
            picker.set_value(duplicate["run_id"]).run(timeout=20)
            self.assertIn("Запуск: " + duplicate["run_id"], [c.value for c in app.caption])
            app.selectbox(key="ui_language").set_value("EN").run(timeout=20)
            self.assertEqual(app.selectbox(key="report_run_id").value, duplicate["run_id"])
            self.assertTrue(app.selectbox(key="report_run_id").options[-1].endswith(" · Archived analysis"))
            texts = [t.value for t in app.text]
            self.assertFalse(any(t.startswith(("Mode:", "Режим:")) for t in texts))
            self.assertTrue(any(t.startswith("Schedules: ") and "Project 1" in t for t in texts))
            self.assertTrue(any(t.startswith("Execution: ") for t in texts))
            self.assertTrue(any(t.startswith("Report language: ") for t in texts))
            self.assertTrue(any(t.startswith("RAG mode: ") for t in texts))
            self.assertIn(current["management_result"]["summary"], [t.value for t in app.markdown])
            app.selectbox(key="report_run_id").set_value(legacy["run_id"]).run(timeout=20)
            self.assertEqual(app.selectbox(key="report_run_id").value, legacy["run_id"])
            self.assertFalse(app.exception, app.exception)
        self.smtp.assert_not_called()
        self.openai.assert_not_called()
        self.generate.assert_not_called()
