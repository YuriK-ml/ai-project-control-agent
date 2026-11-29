import importlib.util
import json
import os
from copy import deepcopy
from types import SimpleNamespace
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import UUID

from src.agent.context import build_context
from openai.types.responses import ResponseFunctionToolCall, ResponseReasoningItem
from src.agent.model import ProjectAnalysis
from src.agent.runner import run_agent
from src.canonical.model import ProjectSchedule, ScheduleItem
from src.workflows.schedule_actuality import check_schedule_actuality


def tool_call(call_id="call-1", name="search_regulations", arguments='{"query":"Изменение сроков"}'):
    return ResponseFunctionToolCall(
        type="function_call", call_id=call_id, name=name, arguments=arguments
    )


def response(output=None, text="Проверить актуальность сроков.", status="completed"):
    return SimpleNamespace(
        output=output or [], output_text=text, status=status,
        usage=SimpleNamespace(input_tokens=20, output_tokens=10, total_tokens=30),
    )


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


    def invoke(self, outputs, schedules=None, terminal_output=False, analysis_request=None):
        self.requests = []
        def create(**kwargs):
            self.requests.append(deepcopy(kwargs))
            value = next(outputs)
            if isinstance(value, Exception):
                raise value
            return value
        with patch("openai.OpenAI") as factory, patch.dict(
            os.environ, {"OPENAI_API_KEY": "never-log-this-secret"}
        ):
            self.client_factory = factory
            self.create = factory.return_value.__enter__.return_value.responses.create
            self.create.side_effect = create
            return run_agent(
                self.schedules if schedules is None else schedules, self.findings, self.date,
                trace_directory=self.directory, terminal_output=terminal_output,
                analysis_request=analysis_request,
            )

    def test_user_focus_is_passed_in_context_and_safely_recorded_without_changing_loop(self):
        self.invoke(iter([response()]))
        baseline = deepcopy(self.requests[0])
        for request in ("", "Проверь только PRIVATE-PROJECT-1. never-log-this-secret " + "x" * 500):
            with self.subTest(request=bool(request)):
                result = self.invoke(iter([response()]), analysis_request=request)
                options = self.requests[0]
                self.assertEqual(options["instructions"], baseline["instructions"])
                self.assertEqual(options["tools"], baseline["tools"])
                self.assertEqual(options["store"], False)
                context = json.loads(options["input"][0]["content"])
                if request:
                    self.assertEqual(context.pop("analysis_request"), request)
                self.assertEqual(context, json.loads(baseline["input"][0]["content"]))
                self.assertEqual(len(context["schedules"]), 3)
                task = next(e for e in result["semantic_events"] if e["event"] == "task_started")
                if request:
                    self.assertTrue(task["analysis_request_present"])
                    self.assertNotIn("never-log-this-secret", task["analysis_request"])
                    self.assertLessEqual(len(task["analysis_request"]), 301)
                    self.assertNotEqual(task["analysis_request"], request)
                else:
                    self.assertNotIn("analysis_request", task)

    def test_final_without_tools_preserves_full_context_and_one_safe_trace(self):
        with patch("src.agent.runner.build_context", wraps=build_context) as context, patch(
            "src.agent.runner.execute_tool"
        ) as execute, patch("src.agent.analyzer.analyze_project") as analyze, patch(
            "src.agent.letters.generate_letters"
        ) as letters, patch("src.workflows.schedule_actuality.check_schedule_actuality") as check:
            result = self.invoke(iter([response()]))
        context.assert_called_once_with(self.schedules, self.findings, self.date, analysis_request=None)
        for unused in (execute, analyze, letters, check):
            unused.assert_not_called()
        self.assertEqual((result["schedule_count"], result["finding_count"], result["llm_calls"]), (3, 3, 1))
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["mode"], "agent")
        self.assertEqual(result["final_answer"], "Проверить актуальность сроков.")
        self.assertEqual(self.requests[0]["input"], [{
            "role": "user", "content": build_context(self.schedules, self.findings, self.date)
        }])
        self.assertFalse(self.requests[0]["store"])
        self.assertNotIn("previous_response_id", self.requests[0])
        self.assertEqual(self.client_factory.call_args.kwargs["max_retries"], 0)
        self.assertTrue(result["technical_events"])
        self.assertTrue(result["semantic_events"])
        UUID(result["run_id"])
        self.assertEqual(datetime.fromisoformat(result["started_at"]).tzinfo, timezone.utc)
        paths = list(self.directory.iterdir())
        self.assertEqual(len(paths), 1)
        self.assertEqual(paths[0].name, result["run_id"] + ".json")
        raw = paths[0].read_text(encoding="utf-8")
        self.assertEqual(json.loads(raw), result)
        for private in ("PRIVATE-", "private-version", "shared-id", "never-log-this-secret"):
            self.assertNotIn(private, raw)
        llm_response = next(e for e in result["technical_events"] if e["event"] == "llm_response")
        self.assertEqual(llm_response["usage"]["total_tokens"], 30)

    def test_tools_continue_with_matching_ids_and_preserve_reasoning_in_memory_only(self):
        reasoning = ResponseReasoningItem(
            id="reason-1", type="reasoning", summary=[], encrypted_content="ENCRYPTED-PRIVATE"
        )
        calls = [tool_call("call-A"), tool_call("call-B", arguments='{"query":"Актуализация графика"}')]
        fragments = {"status": "completed", "fragments": [
            {"source": "Synthetic.docx", "text": "PRIVATE-DOCUMENT-FRAGMENT"}
        ], "query": "Изменение сроков"}
        with patch("src.agent.runner.execute_tool", return_value=fragments) as execute:
            result = self.invoke(iter([response([reasoning, *calls], text=""), response()]))
        self.assertEqual(result["llm_calls"], 2)
        self.assertEqual(execute.call_count, 2)
        history = self.requests[1]["input"]
        self.assertEqual(history[:1], self.requests[0]["input"])
        self.assertEqual(history[1].encrypted_content, "ENCRYPTED-PRIVATE")
        outputs = [item for item in history if isinstance(item, dict) and item.get("type") == "function_call_output"]
        self.assertEqual([item["call_id"] for item in outputs], ["call-A", "call-B"])
        self.assertEqual(json.loads(outputs[0]["output"])["fragments"][0]["source"], "Synthetic.docx")
        raw = next(self.directory.glob("*.json")).read_text(encoding="utf-8")
        self.assertNotIn("ENCRYPTED-PRIVATE", raw)
        self.assertNotIn("PRIVATE-DOCUMENT-FRAGMENT", raw)
        self.assertIn("Synthetic.docx", raw)
        self.assertTrue(any(e["event"] == "information_search" for e in result["semantic_events"]))
        self.assertTrue(any(e["event"] == "management_conclusion" for e in result["semantic_events"]))

    def test_tool_errors_are_returned_safely_and_model_can_finish(self):
        for call, error_type in (
            (tool_call(name="execute_python"), "unknown_tool"),
            (tool_call(arguments="{bad-json"), "invalid_arguments"),
            (tool_call(), "regulations_unavailable"),
        ):
            with self.subTest(error_type=error_type), patch(
                "src.agent.tools.search", side_effect=RuntimeError("PRIVATE-ERROR")
            ) as search:
                result = self.invoke(iter([response([call], text=""), response(text="Нормативные сведения недоступны.")]))
                self.assertEqual(result["status"], "completed")
                output = self.requests[1]["input"][-1]
                self.assertEqual(json.loads(output["output"])["error"]["type"], error_type)
                self.assertNotIn("PRIVATE-ERROR", output["output"])
                if error_type != "regulations_unavailable":
                    search.assert_not_called()
                errors = [e for e in result["technical_events"] if e["event"] == "tool_result"]
                self.assertEqual(errors[0]["status"], "failed")
                self.assertEqual(errors[0]["error_type"], error_type)

    def test_eight_requests_limit_returns_incomplete(self):
        values = [response([tool_call(f"call-{n}", name="unknown")], text="") for n in range(8)]
        result = self.invoke(iter(values))
        self.assertEqual(self.create.call_count, 8)
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["final_answer"], "")
        self.assertTrue(any(e["event"] == "call_limit_reached" for e in result["technical_events"]))

    def test_unexpected_tool_failure_is_safely_returned_to_model(self):
        with patch("src.agent.runner.execute_tool", side_effect=RuntimeError("PRIVATE-ERROR")):
            result = self.invoke(iter([response([tool_call()], text=""), response()]))
        self.assertEqual(result["status"], "completed")
        output = json.loads(self.requests[1]["input"][-1]["output"])
        self.assertEqual(output["error"]["type"], "tool_error")
        self.assertNotIn("PRIVATE-ERROR", json.dumps(result))

    def test_final_answer_on_eighth_call_is_success_and_duplicate_ids_fail_safely(self):
        outputs = [response([tool_call(f"c-{n}", name="unknown")], text="") for n in range(7)]
        result = self.invoke(iter(outputs + [response()]))
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["llm_calls"], 8)
        with patch("src.agent.runner.execute_tool") as execute:
            execute.return_value = {"status": "completed", "fragments": []}
            result = self.invoke(iter([response([tool_call("same"), tool_call("same")], text="")]))
        self.assertEqual(result["status"], "failed")
        execute.assert_called_once()

    def test_default_directory_is_under_project_data(self):
        path = self.directory / "src/agent/runner.py"
        prompt = path.parent / "prompts/agent_control.txt"
        prompt.parent.mkdir(parents=True)
        prompt.write_text("Synthetic prompt", encoding="utf-8")
        with patch("src.agent.runner.__file__", str(path)), patch(
            "openai.OpenAI"
        ) as client, patch.dict(os.environ, {"OPENAI_API_KEY": "test"}):
            client.return_value.__enter__.return_value.responses.create.return_value = response()
            result = run_agent(self.schedules, self.findings, self.date, terminal_output=False)
        self.assertEqual(result["status"], "completed")
        self.assertTrue((self.directory / "data/agent_runs" / (result["run_id"] + ".json")).is_file())

    def test_api_error_and_incomplete_or_empty_response_do_not_report_success(self):
        for value, status in (
            (RuntimeError("PRIVATE-API-ERROR"), "failed"),
            (response(status="incomplete", text="Partial answer"), "incomplete"),
            (response(status="failed"), "failed"),
            (response(text=""), "failed"),
        ):
            with self.subTest(status=status):
                result = self.invoke(iter([value]))
                self.assertEqual(result["status"], status)
                self.assertEqual(result["llm_calls"], 1)
                self.assertEqual(result["final_answer"], "")
                self.assertNotIn("PRIVATE-API-ERROR", json.dumps(result))

    def test_context_is_not_reused_between_runs_and_only_selected_findings_are_counted(self):
        first = self.invoke(iter([response()]), schedules=self.schedules[:1])
        first_request = deepcopy(self.requests[0])
        second = self.invoke(iter([response()]), schedules=self.schedules[1:2])
        self.assertEqual((first["schedule_count"], first["finding_count"]), (1, 2))
        self.assertEqual((second["schedule_count"], second["finding_count"]), (1, 0))
        self.assertNotEqual(first["run_id"], second["run_id"])
        self.assertNotEqual(first_request["input"], self.requests[0]["input"])
        self.assertEqual(len(self.requests[0]["input"]), 1)
        self.assertEqual(len(list(self.directory.glob("*.json"))), 2)

    def test_bad_context_or_missing_key_is_traced_without_api_calls(self):
        with patch("src.agent.runner.build_context", side_effect=ValueError("PRIVATE-SECRET")):
            result = self.invoke(iter([]))
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["llm_calls"], 0)
        self.create.assert_not_called()
        self.assertNotIn("PRIVATE-SECRET", json.dumps(result))
        with patch.dict(os.environ, {}, clear=True), patch("openai.OpenAI") as client:
            result = run_agent(self.schedules, self.findings, self.date,
                               trace_directory=self.directory, terminal_output=False)
        self.assertEqual(result["status"], "failed")
        client.assert_not_called()

    def test_trace_write_failure_is_not_reported_as_success(self):
        blocked = self.directory / "file"
        blocked.write_text("not a directory", encoding="utf-8")
        with patch("openai.OpenAI") as client, patch.dict(os.environ, {"OPENAI_API_KEY": "test"}):
            client.return_value.__enter__.return_value.responses.create.return_value = response()
            with self.assertRaises(OSError):
                run_agent(self.schedules, self.findings, self.date,
                          trace_directory=blocked, terminal_output=False)

    def test_streamlit_agent_preserves_manual_results_and_ignores_manual_rag_flag(self):
        st = MagicMock()
        st.session_state = {}
        st.text_area.return_value = ""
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
        analysis = ProjectAnalysis([], [], [], [])
        for use_rag in (False, True):
            with self.subTest(use_rag=use_rag), patch.object(ui, "load_dotenv"), patch.object(
                ui, "render_knowledge_base"
            ), patch.object(ui, "load_schedule_names", return_value={
                key: schedule.name for key, schedule in zip(keys, self.schedules)
            }), patch.object(ui, "load_project_schedule",
                             side_effect=lambda p: self.schedules[int(p.name[-1]) - 1]) as load, patch.object(
                ui, "check_schedule_actuality", wraps=check_schedule_actuality
            ) as check, patch.object(
                ui, "run_agent", side_effect=lambda *args, **kwargs: self.invoke(iter([response()]))
            ) as runner, patch.object(ui, "analyze_project") as analyze, patch.object(
                ui, "generate_letters"
            ) as letters, patch("src.rag.search.search") as retrieve, patch.object(
                Path, "is_dir", return_value=True
            ):
                st.checkbox.side_effect = lambda label, **kwargs: use_rag if label.startswith("Использовать") else False
                st.session_state.clear()
                manual = {
                    "selection": (tuple(sorted(keys)), self.date, use_rag, ""),
                    "schedules": self.schedules, "findings": self.findings, "analysis": analysis,
                }
                st.session_state["project_analysis"] = manual
                drafts = [{"version_id": self.schedules[0].version_id, "subject": "Test", "body": "Добрый день!"}]
                st.session_state["project_letters"] = drafts
                st.button.side_effect = lambda label, **kwargs: label == "Агентный контроль (экспериментальный)"
                ui.main()
                self.assertIs(st.session_state["project_analysis"], manual)
                self.assertIs(st.session_state["project_letters"], drafts)
                self.assertEqual(load.call_count, 3)
                self.assertEqual(check.call_count, 3)
                runner.assert_called_once_with(self.schedules, self.findings, self.date, terminal_output=False, analysis_request="")
                agent = st.session_state["agent_run"]
                self.assertEqual(agent["result"]["finding_count"], 3)
                for unused in (analyze, letters, retrieve):
                    unused.assert_not_called()
                st.header.assert_any_call("Агентный контроль — экспериментальный")
                st.button.side_effect = lambda *args, **kwargs: False
                ui.main()
                self.assertIs(st.session_state["agent_run"], agent)
                runner.assert_called_once()
                analyze.return_value = analysis
                st.button.side_effect = lambda label, **kwargs: label == "Провести анализ"
                with patch.dict(os.environ, {"OPENAI_API_KEY": "test"}):
                    st.checkbox.side_effect = lambda *args, **kwargs: False
                    ui.main()
                self.assertIs(st.session_state["agent_run"], agent)
                self.assertEqual(analyze.call_count, 1)
                retrieve.assert_not_called()
                manual = st.session_state["project_analysis"]
                st.session_state["project_letters"] = drafts
                runner.side_effect = OSError("Trace storage unavailable")
                st.button.side_effect = lambda label, **kwargs: label == "Агентный контроль (экспериментальный)"
                ui.main()
                self.assertIs(st.session_state["project_analysis"], manual)
                self.assertIs(st.session_state["project_letters"], drafts)
                self.assertNotIn("agent_run", st.session_state)
                st.session_state.clear()
                runner.side_effect = lambda *args, **kwargs: self.invoke(iter([response()]))
                ui.main()
                self.assertIn("agent_run", st.session_state)
                self.assertNotIn("project_analysis", st.session_state)
                self.assertNotIn("project_letters", st.session_state)
