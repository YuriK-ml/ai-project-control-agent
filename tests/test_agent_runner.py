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
from src.agent.result import RESULT_SCHEMA, render_result, replace_version_ids
from src.canonical.model import ProjectSchedule, ScheduleItem
from src.workflows.schedule_actuality import check_schedule_actuality


def tool_call(call_id="call-1", name="search_regulations", arguments='{"query":"Изменение сроков"}'):
    return ResponseFunctionToolCall(
        type="function_call", call_id=call_id, name=name, arguments=arguments
    )


def response(output=None, text=None, status="completed"):
    if text is None:
        text = json.dumps({"summary": "Проверить актуальность сроков.", "issues": []}, ensure_ascii=False)
    return SimpleNamespace(
        output=output or [], output_text=text, status=status,
        usage=SimpleNamespace(input_tokens=20, output_tokens=10, total_tokens=30),
    )


def issue(version="private-version-1", priority="medium"):
    return {
        "title": "Проверка согласованности исполнения",
        "references": [{"version_id": version, "item_id": "shared-id", "code": "10"}],
        "facts": ["В исходных данных указаны статус completed и прогресс 50%."],
        "management_assessment": "Не установлено, отражает ли статус завершение работы. "
                                 "Нужна сверка регистрации исполнения до управленческого решения.",
        "priority": priority, "priority_reason": "Достоверность данных требует проверки.",
        "uncertainty": "Причина расхождения неизвестна.",
        "recommended_action": "Сверить регистрацию исполнения.", "normative_sources": [],
    }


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

    def test_structured_issues_keep_model_text_priorities_scoped_references_and_trace(self):
        issues = [issue("private-version-1", "low"), issue("private-version-2", "high"),
                  issue("private-version-3", "medium")]
        issues[1]["references"].append({"version_id": "private-version-1", "item_id": None, "code": None})
        payload = {"summary": "Сверить достоверность исполнения выбранных графиков.", "issues": issues}
        result = self.invoke(iter([response(text=json.dumps(payload, ensure_ascii=False))]))
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["management_result"]["issues"], issues)
        self.assertEqual(result["final_answer"], render_result(result["management_result"]))
        stored = json.loads(next(self.directory.glob("*.json")).read_text(encoding="utf-8"))
        self.assertEqual(stored["management_result"], result["management_result"])
        events = [e for e in result["semantic_events"] if e["event"] == "issue_identified"]
        self.assertEqual(len(events), 3)
        for event, expected in zip(events, issues):
            for key in ("title", "priority", "references", "recommended_action"):
                self.assertEqual(event[key], expected[key])
        self.assertEqual(self.requests[0]["text"]["format"]["schema"], RESULT_SCHEMA)
        self.assertEqual(result["rag_calls"], 0)
        self.assertEqual(result["token_usage"], {"input_tokens": 20, "output_tokens": 10, "total_tokens": 30})

    def test_display_names_do_not_change_structured_summary_or_references(self):
        payload = {"summary": "Проверить private-version-1 и private-version-2; unknown-version остаётся.",
                   "issues": [issue()]}
        result = self.invoke(iter([response(text=json.dumps(payload))]))
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["management_result"]["summary"], payload["summary"])
        self.assertEqual(result["management_result"]["issues"], payload["issues"])
        self.assertTrue(result["final_answer"].startswith(
            "Проверить PRIVATE-PROJECT-1 и PRIVATE-PROJECT-2; unknown-version остаётся."
        ))
        stored = json.loads(next(self.directory.glob("*.json")).read_text(encoding="utf-8"))
        self.assertEqual(stored["management_result"]["issues"][0]["references"][0]["version_id"], "private-version-1")
        self.assertEqual(stored["management_result"]["summary"], payload["summary"])

    def test_identifier_substitution_is_literal_bounded_and_does_not_cascade(self):
        projects = [{"version_id": "v1", "name": "График v2"}, {"version_id": "v2", "name": "График 2"}]
        original = "(v1), v2. v10 prefix-v1 v1-suffix _v1 unknown"
        self.assertEqual(replace_version_ids(original, projects),
                         "(График v2), График 2. v10 prefix-v1 v1-suffix _v1 unknown")
        self.assertEqual(replace_version_ids(original, []), original)

    def test_invalid_json_schema_references_priorities_and_sources_fail_closed(self):
        valid = {"summary": "Проверка", "issues": [issue()]}
        invalid = ["plain text", "{bad-json", '[]', '{"summary":"A","summary":"B","issues":[]}']
        for field, value in (
            ("priority", "urgent"), ("priority", 1), ("facts", "not an array"),
            ("facts", []), ("management_assessment", ""), ("uncertainty", None),
            ("references", []), ("references", [{"version_id": "unknown", "item_id": None, "code": None}]),
            ("references", [{"version_id": "private-version-1", "item_id": "unknown", "code": "10"}]),
            ("references", [{"version_id": "private-version-1", "item_id": "shared-id", "code": None}]),
            ("references", [{"version_id": "private-version-1", "item_id": None, "code": "10"}]),
            ("normative_sources", [{"source": "Not-retrieved.docx", "clause": None}]),
        ):
            payload = deepcopy(valid)
            payload["issues"][0][field] = value
            invalid.append(json.dumps(payload))
        missing = deepcopy(valid)
        del missing["issues"][0]["priority_reason"]
        invalid.extend([json.dumps(missing), json.dumps({**valid, "projects": []})])
        for text in invalid:
            with self.subTest(text=text):
                result = self.invoke(iter([response(text=text)]))
                self.assertEqual(result["status"], "failed")
                self.assertIsNone(result["management_result"])
                self.assertEqual(result["final_answer"], "")
                self.assertFalse(any(e["event"] == "issue_identified" for e in result["semantic_events"]))

    def test_rag_sources_and_explicit_clause_are_validated_against_this_run(self):
        payload = {"summary": "Проверить", "issues": [issue()]}
        for clause, expected in ((None, "completed"), ("7", "completed"), ("8", "failed"), ("2", "failed")):
            with self.subTest(clause=clause), patch("src.agent.tools.search_regulations", return_value={
                "status": "completed", "fragments": [{"source": "Synthetic.docx", "text": "Пункт 7. Проверить данные. 2026 год."}],
            }):
                payload["issues"][0]["normative_sources"] = [{"source": "Synthetic.docx", "clause": clause}]
                result = self.invoke(iter([response([tool_call()]), response(text=json.dumps(payload))]))
                self.assertEqual(result["status"], expected)
                self.assertEqual(result["rag_calls"], 1)
                self.assertEqual(result["token_usage"]["total_tokens"], 60)
                if expected == "completed":
                    self.assertEqual(result["management_result"]["issues"], payload["issues"])
        # Evidence from a previous run must not authorize a source in a fresh run.
        result = self.invoke(iter([response(text=json.dumps(payload))]))
        self.assertEqual(result["status"], "failed")

    def test_work_reference_cannot_resolve_from_another_schedule(self):
        schedules = deepcopy(self.schedules)
        schedules[1].items[0].id = "only-in-second"
        schedules[1].items[0].code = "20"
        payload = {"summary": "Проверка", "issues": [issue()]}
        payload["issues"][0]["references"] = [{
            "version_id": schedules[0].version_id, "item_id": "only-in-second", "code": "20",
        }]
        result = self.invoke(iter([response(text=json.dumps(payload))]), schedules=schedules)
        self.assertEqual(result["status"], "failed")
        payload["issues"][0]["references"][0]["version_id"] = schedules[1].version_id
        result = self.invoke(iter([response(text=json.dumps(payload))]), schedules=schedules)
        self.assertEqual(result["status"], "completed")

    def test_rag_budget_blocks_extra_calls_in_batch_and_allows_finalization(self):
        calls = [tool_call(f"rag-{n}") for n in range(5)]
        with patch("src.agent.tools.search_regulations", return_value={
            "status": "completed", "fragments": [{"source": "Synthetic.docx", "text": "Evidence"}],
        }) as search:
            result = self.invoke(iter([response(calls), response()]))
        self.assertEqual(result["status"], "completed")
        self.assertEqual(search.call_count, 3)
        self.assertEqual(result["rag_calls"], 3)
        self.assertEqual(self.requests[1]["tool_choice"], "none")
        outputs = [i for i in self.requests[1]["input"] if isinstance(i, dict) and i.get("type") == "function_call_output"]
        self.assertEqual([o["call_id"] for o in outputs], [c.call_id for c in calls])
        self.assertTrue(all(json.loads(o["output"])["error"]["type"] == "rag_limit_reached" for o in outputs[3:]))
        self.assertEqual(result["token_usage"], {"input_tokens": 40, "output_tokens": 20, "total_tokens": 60})

    def test_invalid_tool_arguments_do_not_spend_rag_budget_and_failed_search_does(self):
        with patch("src.agent.tools.search_regulations", return_value={
            "status": "failed", "fragments": [], "error": {"type": "regulations_unavailable"},
        }) as search:
            result = self.invoke(iter([
                response([tool_call("invalid", arguments="{}"), tool_call("valid")]), response(),
            ]))
        search.assert_called_once()
        self.assertEqual(result["rag_calls"], 1)
        self.assertEqual(result["status"], "completed")

    def test_no_tools_execute_on_last_request_even_if_model_ignores_tool_choice(self):
        values = [response([tool_call(f"unknown-{n}", name="unknown")]) for n in range(7)]
        with patch("src.agent.runner.execute_tool", return_value={"status": "failed", "fragments": []}) as execute:
            result = self.invoke(iter(values + [response([tool_call("too-late")])]))
        self.assertEqual(execute.call_count, 7)
        self.assertEqual(self.requests[-1]["tool_choice"], "none")
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["token_usage"]["total_tokens"], 240)
        self.assertIsNone(result["management_result"])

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
        self.assertEqual(result["management_result"]["projects"], [
            {"version_id": s.version_id, "name": s.name} for s in self.schedules
        ])
        self.assertTrue(self.requests[0]["text"]["format"]["strict"])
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
        for private in ("PRIVATE-WORK", "shared-id", "never-log-this-secret"):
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
                result = self.invoke(iter([response([call], text=""), response(text=json.dumps({"summary": "Нормативные сведения недоступны.", "issues": []}))]))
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
