import importlib.util
import json
import os
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import UUID

from src.agent.context import build_context
from src.agent.model import ProjectAnalysis
from src.agent.runner import run_agent
from src.canonical.model import ProjectSchedule, ScheduleItem
from src.workflows.schedule_actuality import check_schedule_actuality


class AgentRunnerTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.date = date(2026, 11, 14)
        self.schedules = [
            ProjectSchedule(
                f"private-version-{number}", f"PRIVATE-PROJECT-{number}",
                [ScheduleItem(
                    id="shared-id", code="10", name=f"PRIVATE-WORK-{number}",
                    type="work", parent_id=None, level=0, start=None,
                    finish=datetime(2026, 11, 12, tzinfo=timezone.utc),
                    progress=100 if number == 2 else 50,
                    status="completed" if number == 1 else "in_progress",
                    predecessors=None, successors=None,
                )], [],
            )
            for number in (1, 2, 3)
        ]
        self.findings = {
            schedule.version_id: check_schedule_actuality(schedule.items, self.date)
            for schedule in self.schedules
        }

    def test_three_iterations_reuse_context_and_save_only_compact_technical_data(self):
        with patch(
            "src.agent.runner.build_context", wraps=build_context
        ) as context, patch(
            "openai.OpenAI"
        ) as client, patch(
            "src.rag.search.search"
        ) as retrieve, patch(
            "src.agent.analyzer.analyze_project"
        ) as analyze, patch(
            "src.agent.letters.generate_letters"
        ) as letters, patch(
            "src.workflows.schedule_actuality.check_schedule_actuality"
        ) as check, patch.dict(os.environ, {"OPENAI_API_KEY": "never-log-this-secret"}):
            result = run_agent(
                self.schedules, self.findings, self.date, trace_directory=self.directory
            )
            context.assert_called_once_with(self.schedules, self.findings, self.date)
            for forbidden in (client, retrieve, analyze, letters, check):
                forbidden.assert_not_called()
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["mode"], "demo")
        self.assertEqual(result["schedule_count"], 3)
        self.assertEqual(result["finding_count"], 3)
        self.assertEqual([step["iteration"] for step in result["iterations"]], [1, 2, 3])
        self.assertTrue(all(step["status"] == "completed" for step in result["iterations"]))
        UUID(result["run_id"])
        self.assertEqual(datetime.fromisoformat(result["started_at"]).tzinfo, timezone.utc)
        paths = list(self.directory.iterdir())
        self.assertEqual(len(paths), 1)
        raw = paths[0].read_text(encoding="utf-8")
        self.assertEqual(json.loads(raw), result)
        for private in ("PRIVATE-", "private-version", "shared-id", "never-log-this-secret"):
            self.assertNotIn(private, raw)
        self.assertLess(len(raw), 2000)

    def test_single_schedule_counts_only_selected_findings_and_each_run_has_own_trace(self):
        first = run_agent(
            self.schedules[:1], self.findings, self.date, trace_directory=self.directory
        )
        second = run_agent(
            self.schedules[1:2], self.findings, self.date, trace_directory=self.directory
        )
        self.assertEqual((first["schedule_count"], first["finding_count"]), (1, 2))
        self.assertEqual((second["schedule_count"], second["finding_count"]), (1, 0))
        self.assertNotEqual(first["run_id"], second["run_id"])
        self.assertEqual(len(list(self.directory.glob("*.json"))), 2)

    def test_default_directory_is_under_project_data(self):
        module_path = self.directory / "src/agent/runner.py"
        with patch("src.agent.runner.__file__", str(module_path)):
            result = run_agent(self.schedules, self.findings, self.date)
        self.assertTrue(
            (self.directory / "data/agent_runs" / (result["run_id"] + ".json")).is_file()
        )

    def test_failed_step_is_logged_without_private_exception_text(self):
        with patch("src.agent.runner.build_context", side_effect=ValueError("PRIVATE-SECRET")):
            result = run_agent(
                self.schedules, self.findings, self.date, trace_directory=self.directory
            )
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["iterations"][0]["status"], "failed")
        trace = next(self.directory.glob("*.json")).read_text(encoding="utf-8")
        self.assertNotIn("PRIVATE-SECRET", trace)
        self.assertEqual(json.loads(trace)["status"], "failed")

    def test_trace_write_failure_is_not_reported_as_success(self):
        blocked = self.directory / "file"
        blocked.write_text("not a directory", encoding="utf-8")
        with self.assertRaises(OSError):
            run_agent(self.schedules, self.findings, self.date, trace_directory=blocked)

    def test_streamlit_demo_is_independent_of_manual_results_and_rag_mode(self):
        st = MagicMock()
        st.session_state = {}
        spec = importlib.util.spec_from_file_location(
            "runner_ui_test", Path(__file__).resolve().parents[1] / "streamlit_app.py"
        )
        ui = importlib.util.module_from_spec(spec)
        with patch.dict("sys.modules", {"streamlit": st}):
            spec.loader.exec_module(ui)
        keys = ["schedule_01", "schedule_02", "schedule_03"]
        st.multiselect.return_value = keys
        st.date_input.return_value = self.date
        st.columns.return_value = [MagicMock(), MagicMock()]
        st.button.side_effect = lambda label, **kwargs: label == "Агентный контроль (демо)"
        analysis = ProjectAnalysis([], [], [], [])
        for use_rag in (False, True):
            with self.subTest(use_rag=use_rag), patch.object(
                ui, "load_dotenv"
            ), patch.object(ui, "render_knowledge_base"), patch.object(
                ui, "load_schedule_names", return_value={
                    key: schedule.name for key, schedule in zip(keys, self.schedules)
                }
            ), patch.object(
                ui, "load_project_schedule",
                side_effect=lambda path: self.schedules[int(path.name[-1]) - 1],
            ) as load, patch.object(
                ui, "check_schedule_actuality", wraps=check_schedule_actuality
            ) as check, patch.object(
                ui, "run_agent", side_effect=lambda *args: run_agent(
                    *args, trace_directory=self.directory
                )
            ) as runner, patch.object(ui, "analyze_project") as analyze, patch.object(
                ui, "generate_letters"
            ) as letters, patch("src.rag.search.search") as retrieve, patch(
                "openai.OpenAI"
            ) as client, patch.object(Path, "is_dir", return_value=True):
                st.checkbox.return_value = use_rag
                st.session_state.clear()
                manual = {
                    "selection": (tuple(sorted(keys)), self.date, use_rag),
                    "schedules": self.schedules, "findings": self.findings, "analysis": analysis,
                }
                st.session_state["project_analysis"] = manual
                drafts = [{
                    "version_id": self.schedules[0].version_id, "subject": "Test",
                    "body": "Добрый день!",
                }]
                st.session_state["project_letters"] = drafts
                st.button.side_effect = lambda label, **kwargs: label == "Агентный контроль (демо)"
                ui.main()
                self.assertIs(st.session_state["project_analysis"], manual)
                self.assertIs(st.session_state["project_letters"], drafts)
                self.assertEqual(load.call_count, 3)
                self.assertEqual(check.call_count, 3)
                runner.assert_called_once_with(self.schedules, self.findings, self.date)
                demo = st.session_state["agent_demo"]
                self.assertEqual(demo["result"]["finding_count"], 3)
                for forbidden in (analyze, letters, retrieve, client):
                    forbidden.assert_not_called()
                st.header.assert_any_call("Агентный контроль — демо")
                st.button.side_effect = lambda *args, **kwargs: False
                ui.main()
                self.assertIs(st.session_state["agent_demo"], demo)
                self.assertEqual(load.call_count, 3)
                runner.assert_called_once()
                # A manual run keeps the demo snapshot in its own state.
                analyze.return_value = analysis
                st.button.side_effect = lambda label, **kwargs: label == "Провести анализ"
                with patch.dict(os.environ, {"OPENAI_API_KEY": "test"}):
                    st.checkbox.return_value = False
                    ui.main()
                self.assertIs(st.session_state["agent_demo"], demo)
                self.assertEqual(analyze.call_count, 1)
                retrieve.assert_not_called()
                # A failed demo cannot destroy a successful manual analysis.
                manual = st.session_state["project_analysis"]
                st.session_state["project_letters"] = drafts
                runner.side_effect = OSError("Trace storage unavailable")
                st.button.side_effect = lambda label, **kwargs: label == "Агентный контроль (демо)"
                ui.main()
                self.assertIs(st.session_state["project_analysis"], manual)
                self.assertIs(st.session_state["project_letters"], drafts)
                self.assertNotIn("agent_demo", st.session_state)
                # Demo also works before any manual analysis.
                st.session_state.clear()
                runner.side_effect = lambda *args: run_agent(
                    *args, trace_directory=self.directory
                )
                ui.main()
                self.assertIn("agent_demo", st.session_state)
                self.assertNotIn("project_analysis", st.session_state)
                self.assertNotIn("project_letters", st.session_state)
