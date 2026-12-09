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
from src.agent.settings import load_settings
from src.agent.trace import load_run
from src.agent.result import RESULT_SCHEMA
from report_helpers import schedules, report
from test_agent_runner import response, tool_call
import test_agent_scheduler as scheduler_fixture
import test_agent_settings as ui_fixture


class ScheduledLanguageTest(unittest.TestCase):
    setUp = scheduler_fixture.SchedulerTest.setUp
    agent = scheduler_fixture.SchedulerTest.agent

    def test_saved_language_used_by_due_and_explicit_runs_without_changing_schedule(self):
        job_id = scheduler.save_job(self.root, name="English", schedules=["schedule_01"],
                                    interval_hours=1, enabled=True, output_language="en")
        before = scheduler.load_state(self.root)
        scheduler.save_job(self.root, name="English", schedules=["schedule_01"],
                           interval_hours=1, enabled=True, output_language="en", job_id=job_id)
        self.assertEqual(scheduler.load_state(self.root), before)
        self.assertEqual(load_settings(self.root / "data/agent_settings.json")["jobs"][0]["output_language"], "en")
        self.now += timedelta(hours=1)
        scheduler.run_due(self.root)
        self.assertEqual(self.run.call_args.kwargs["output_language"], "en")
        scheduler.run_due(self.root, job_id=job_id)
        self.assertEqual(self.run.call_args.kwargs["output_language"], "en")
        self.assertEqual(self.run.call_count, 2)

    def test_old_job_defaults_to_russian_without_rewriting_settings_and_invalid_language_rejected(self):
        job_id = scheduler.save_job(self.root, name="Old", schedules=["schedule_01"], interval_hours=1)
        path = self.root / "data/agent_settings.json"
        content = json.loads(path.read_text(encoding="utf-8"))
        content["jobs"][0].pop("output_language")
        path.write_text(json.dumps(content), encoding="utf-8")
        original = path.read_bytes()
        self.assertNotIn("output_language", load_settings(path)["jobs"][0])
        scheduler.run_due(self.root, job_id=job_id)
        self.assertEqual(self.run.call_args.kwargs["output_language"], "ru")
        self.assertEqual(path.read_bytes(), original)
        with self.assertRaises(ValueError):
            scheduler.save_job(self.root, name="Bad", schedules=["schedule_01"], interval_hours=1,
                               output_language="de")
        self.assertEqual(path.read_bytes(), original)


class RunnerLanguageTest(unittest.TestCase):
    def test_final_instructions_have_one_runtime_language_and_russian_default(self):
        sources = schedules(1)
        base = (Path(ui.__file__).parent / "src/agent/prompts/agent_control.txt").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {"OPENAI_API_KEY": "synthetic-test"}):
            for language in (None, "ru", "en"):
                with self.subTest(language=language), patch("openai.OpenAI") as api:
                    create = api.return_value.__enter__.return_value.responses.create
                    create.return_value = response(text=json.dumps(report(["v1"])))
                    result = run_agent(sources, {"v1": []}, date(2026, 12, 9),
                                       trace_directory=Path(temporary), terminal_output=False,
                                       **({"output_language": language} if language else {}))
                    self.assertEqual(result["status"], "completed")
                    create.assert_called_once()
                    instructions = create.call_args.kwargs["instructions"]
                    self.assertTrue(instructions.startswith(base))
                    self.assertIn("output_language instruction; default to Russian if it is absent.", instructions)
                    self.assertNotIn("Write user-facing text in Russian.", instructions)
                    expected = "английский (English)." if language == "en" else "русский."
                    other = "русский." if language == "en" else "английский (English)."
                    runtime = instructions[len(base):]
                    self.assertIn("ЯЗЫК КОНЕЧНОГО РЕЗУЛЬТАТА: " + expected, runtime)
                    self.assertNotIn(other, runtime)
                    self.assertEqual(runtime.count("ЯЗЫК КОНЕЧНОГО РЕЗУЛЬТАТА:"), 1)

    def test_direct_generation_in_both_languages_keeps_schema_context_rag_and_archive(self):
        sources = schedules(2)
        findings = {s.version_id: [] for s in sources}
        schema = deepcopy(RESULT_SCHEMA)
        request = "Не переводить эту задачу"
        fragment = {"source": "Регламент.docx", "text": "Исходный нормативный текст"}
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, {"OPENAI_API_KEY": "synthetic-test"}):
            for language in ("ru", "en"):
                with self.subTest(language=language), patch("openai.OpenAI") as api, patch(
                    "src.agent.runner.execute_tool", return_value={"status": "completed", "query": "Сроки", "fragments": [fragment]}
                ) as search:
                    payload = report([s.version_id for s in sources])
                    if language == "en":
                        payload["summary"] = "Review the current forecasts."
                        for project in payload["projects"]:
                            project["assessment"] = "Confirm the current task status."
                    create = api.return_value.__enter__.return_value.responses.create
                    create.side_effect = [response([tool_call()]), response(text=json.dumps(payload))]
                    result = run_agent(sources, findings, date(2026, 12, 9), output_language=language,
                                       analysis_request=request, trace_directory=Path(temporary), terminal_output=False)
                    self.assertEqual(result["status"], "completed")
                    self.assertEqual(result["output_language"], language)
                    self.assertEqual(result["management_result"]["summary"], payload["summary"])
                    self.assertEqual(result["analysis_request"], request)
                    self.assertEqual(create.call_count, 2)  # RAG + final result; no translation call.
                    search.assert_called_once()
                    calls = create.call_args_list
                    self.assertIn("английский (English)." if language == "en" else "русский.", calls[0].kwargs["instructions"])
                    self.assertIn("Сохраняй без перевода исходные названия", calls[0].kwargs["instructions"])
                    self.assertEqual(calls[0].kwargs["instructions"], calls[1].kwargs["instructions"])
                    self.assertEqual(calls[0].kwargs["text"]["format"]["schema"], schema)
                    self.assertIn(request, calls[0].kwargs["input"][0]["content"])
                    self.assertEqual(json.loads(calls[1].kwargs["input"][-1]["output"])["fragments"], [fragment])
                    path = Path(temporary) / (result["run_id"] + ".json")
                    self.assertEqual(load_run(path)["output_language"], language)
                    legacy = json.loads(path.read_text(encoding="utf-8"))
                    legacy.pop("output_language")
                    path.write_text(json.dumps(legacy), encoding="utf-8")
                    before = path.read_bytes()
                    self.assertEqual(load_run(path).get("output_language", "ru"), "ru")
                    self.assertEqual(path.read_bytes(), before)
                    legacy["output_language"] = "de"
                    path.write_text(json.dumps(legacy), encoding="utf-8")
                    with self.assertRaises(ValueError):
                        load_run(path)
        self.assertEqual(RESULT_SCHEMA, schema)


class LanguageInterfaceTest(unittest.TestCase):
    setUp = ui_fixture.AgentSettingsInterfaceTest.setUp

    def test_new_defaults_to_interface_existing_language_is_independent_and_saved(self):
        code = 'import streamlit_app as ui\nui.main()'
        app = AppTest.from_string(code)
        app.run(timeout=20)
        self.assertEqual(app.selectbox(key="agent_job_output_language_new").value, "ru")
        app.selectbox(key="ui_language").set_value("EN").run(timeout=20)
        self.assertEqual(app.selectbox(key="agent_job_output_language_new").value, "en")
        app.text_input(key="agent_job_name_new").set_value("English report")
        app.multiselect(key="agent_job_schedules_new").set_value(self.keys).run(timeout=20)
        app.button(key="agent_job_save").click().run(timeout=20)
        job_id = app.selectbox(key="agent_job_select").value
        self.assertEqual(load_settings(self.root / "data/agent_settings.json")["jobs"][0]["output_language"], "en")
        app.selectbox(key="ui_language").set_value("RU").run(timeout=20)
        self.assertEqual(app.selectbox(key="agent_job_output_language_" + job_id).value, "en")
        self.assertEqual(app.selectbox(key="agent_job_output_language_" + job_id).label, "Язык отчёта")
        app.button(key="agent_job_run").click().run(timeout=20)
        from src.agent.trace import list_runs
        runs, errors = list_runs(self.root / "data/analysis_runs")
        self.assertEqual(errors, [])
        self.assertEqual(runs[0]["output_language"], "en")
        self.assertEqual(self.create.call_count, 1)
        self.assertIn("английский (English).", self.create.call_args.kwargs["instructions"])
        with patch.object(ui, "render_letters"):
            code_report = 'from pathlib import Path\nimport streamlit_app as ui\nui.render_archive(Path(' + repr(str(self.root / "data/analysis_runs")) + '))'
            viewer = AppTest.from_string(code_report)
            viewer.session_state["ui_language"] = "EN"
            viewer.run(timeout=20)
            self.assertIn("Report language: English", [text.value for text in viewer.text])
            self.assertIn(runs[0]["management_result"]["summary"], [text.value for text in viewer.markdown])
        reopened = AppTest.from_string(code).run(timeout=20)
        self.assertEqual(reopened.selectbox(key="agent_job_output_language_" + job_id).value, "en")
        self.assertFalse(app.exception, app.exception)

    def test_legacy_job_and_new_russian_job_default_to_russian(self):
        job_id = scheduler.save_job(self.root, name="Old", schedules=self.keys, interval_hours=1)
        path = self.root / "data/agent_settings.json"
        content = json.loads(path.read_text(encoding="utf-8"))
        content["jobs"][0].pop("output_language")
        path.write_text(json.dumps(content), encoding="utf-8")
        original = path.read_bytes()
        app = AppTest.from_string('import streamlit_app as ui\nui.main()').run(timeout=20)
        self.assertEqual(app.selectbox(key="agent_job_output_language_" + job_id).value, "ru")
        app.selectbox(key="ui_language").set_value("EN").run(timeout=20)
        self.assertEqual(app.selectbox(key="agent_job_output_language_" + job_id).value, "ru")
        self.assertEqual(path.read_bytes(), original)
        self.api.assert_not_called()
        app.selectbox(key="ui_language").set_value("RU").run(timeout=20)
        app.selectbox(key="agent_job_select").set_value(None).run(timeout=20)
        self.assertEqual(app.selectbox(key="agent_job_output_language_new").value, "ru")
