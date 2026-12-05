import json
import os
import tempfile
import unittest
from copy import deepcopy
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

from openai.types.responses import ResponseFunctionToolCall, ResponseReasoningItem
from src.agent.context import build_context
from src.agent.runner import run_agent
from src.agent.result import RESULT_SCHEMA, replace_version_ids
from src.canonical.model import ProjectSchedule, ScheduleItem
from src.workflows.schedule_actuality import check_schedule_actuality
from report_helpers import report, issue


def tool_call(call_id="call-1", name="search_regulations", arguments='{"query":"Изменение сроков"}'):
    return ResponseFunctionToolCall(type="function_call", call_id=call_id, name=name, arguments=arguments)


def response(output=None, text=None, status="completed"):
    return SimpleNamespace(output=output or [], output_text=text or "", status=status,
        default_report=text is None,
        usage=SimpleNamespace(input_tokens=20, output_tokens=10, total_tokens=30))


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
            if getattr(value, "default_report", False):
                chosen = self.schedules if schedules is None else schedules
                value.output_text = json.dumps(report([s.version_id for s in chosen]))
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

    def payload(self, issues=None):
        return report([s.version_id for s in self.schedules], issues)

    def test_one_and_three_schedules_full_context_findings_metrics_and_safe_file(self):
        for count in (1, 3):
            chosen = self.schedules[:count]
            with patch("src.agent.runner.execute_tool") as tool:
                result = self.invoke(iter([response()]), schedules=chosen)
            tool.assert_not_called()
            self.assertEqual(result["status"], "completed")
            self.assertEqual(len(result["management_result"]["projects"]), count)
            self.assertEqual(result["metrics"]["llm_calls"], 1)
            self.assertEqual(result["metrics"]["total_tokens"], 30)
            self.assertNotIn("final_answer", result)
            self.assertEqual(result["control_findings"], json.loads(json.dumps({
                s.version_id: [__import__('dataclasses').asdict(f) for f in self.findings[s.version_id]] for s in chosen
            }, default=lambda v: v.isoformat())))
            self.assertEqual(json.loads((self.directory / (result["run_id"] + ".json")).read_text(encoding="utf-8")), result)
            self.assertEqual(json.loads(self.requests[0]["input"][0]["content"])["as_of_date"], self.date.isoformat())
            self.assertEqual(self.requests[0]["text"]["format"]["schema"], RESULT_SCHEMA)
            self.assertFalse(self.requests[0]["store"])
            for project in result["management_result"]["projects"]:
                self.assertEqual(datetime.fromisoformat(project["assessed_at"]).utcoffset().total_seconds(), 0)
                self.assertEqual(project["status"], "insufficient_data")
            raw = (self.directory / (result["run_id"] + ".json")).read_text(encoding="utf-8")
            self.assertNotIn("never-log-this-secret", raw)
            self.assertNotIn('"schedule":', raw)

    def test_structured_priorities_issue_timestamps_and_semantic_events(self):
        issues = [issue(s.version_id, "shared-id", "10", p) for s, p in zip(self.schedules, ("low", "high", "medium"))]
        payload = self.payload(issues)
        result = self.invoke(iter([response(text=json.dumps(payload))]))
        self.assertEqual(result["status"], "completed")
        saved_issues = [i for p in result["management_result"]["projects"] for i in p["issues"]]
        for actual, expected in zip(saved_issues, issues):
            self.assertEqual({k:v for k,v in actual.items() if k != "observed_at"}, expected)
            self.assertEqual(datetime.fromisoformat(actual["observed_at"]).utcoffset().total_seconds(), 0)
        self.assertEqual(len([e for e in result["semantic_events"] if e["event"] == "issue_identified"]), 3)

    def test_tools_replay_reasoning_and_matching_outputs_without_persisting_excerpts(self):
        reasoning = ResponseReasoningItem(id="reason-1", type="reasoning", summary=[], encrypted_content="PRIVATE-REASONING")
        with patch("src.agent.tools.search_regulations", return_value={"status": "completed", "fragments": [
            {"source": "Synthetic.docx", "text": "PRIVATE-EXCERPT"}]}):
            result = self.invoke(iter([response([reasoning, tool_call("a"), tool_call("b")]), response()]))
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["metrics"]["rag_calls"], 2)
        self.assertEqual(result["metrics"]["total_tokens"], 60)
        history = self.requests[1]["input"]
        self.assertEqual(history[1].encrypted_content, "PRIVATE-REASONING")
        self.assertEqual([x["call_id"] for x in history if isinstance(x,dict) and x.get("type") == "function_call_output"], ["a", "b"])
        self.assertNotIn("PRIVATE-REASONING", json.dumps(result))
        self.assertNotIn("PRIVATE-EXCERPT", json.dumps(result))

    def test_invalid_json_and_incomplete_api_are_not_successful(self):
        for value, expected in [(response(text="bad json"), "failed"), (response(text=""), "failed"),
                                (response(status="incomplete"), "incomplete"), (RuntimeError("PRIVATE-ERROR"), "failed")]:
            with self.subTest(expected=expected):
                result = self.invoke(iter([value]))
                self.assertEqual(result["status"], expected)
                self.assertIsNone(result["management_result"])
                self.assertNotIn("PRIVATE-ERROR", json.dumps(result))

    def test_tool_errors_are_safe_and_allow_finalization(self):
        for call, kind in [(tool_call(name="unknown"), "unknown_tool"),
                           (tool_call(arguments="{bad"), "invalid_arguments"), (tool_call(), "regulations_unavailable")]:
            with self.subTest(kind=kind), patch("src.agent.tools.search", side_effect=RuntimeError("PRIVATE-ERROR")):
                result = self.invoke(iter([response([call]), response()]))
            self.assertEqual(result["status"], "completed")
            output = json.loads(self.requests[1]["input"][-1]["output"])
            self.assertEqual(output["error"]["type"], kind)
            self.assertNotIn("PRIVATE-ERROR", json.dumps(result))

    def test_rag_budget_with_batch_and_total_request_budget(self):
        with patch("src.agent.tools.search_regulations", return_value={"status": "completed", "fragments": []}) as search:
            result = self.invoke(iter([response([tool_call(str(n)) for n in range(5)]), response()]))
        self.assertEqual(search.call_count, 3)
        self.assertEqual(result["metrics"]["rag_calls"], 3)
        self.assertEqual(self.requests[1]["tool_choice"], "none")
        outputs = [x for x in self.requests[1]["input"] if isinstance(x,dict) and x.get("type") == "function_call_output"]
        self.assertEqual([o["call_id"] for o in outputs], [str(n) for n in range(5)])
        self.assertEqual(json.loads(outputs[-1]["output"])["error"]["type"], "rag_limit_reached")
        with patch("src.agent.runner.execute_tool", return_value={"status": "failed", "fragments": []}) as execute:
            result = self.invoke(iter([response([tool_call(str(n),name="unknown")]) for n in range(8)]))
        self.assertEqual(execute.call_count, 7)
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["metrics"]["total_tokens"], 240)
        self.assertEqual(self.requests[-1]["tool_choice"], "none")

    def test_eighth_request_can_finalize_and_duplicate_call_id_fails(self):
        result = self.invoke(iter([response([tool_call(str(n),name="unknown")]) for n in range(7)] + [response()]))
        self.assertEqual(result["status"], "completed")
        with patch("src.agent.runner.execute_tool", return_value={"status": "completed", "fragments": []}) as execute:
            result = self.invoke(iter([response([tool_call("same"),tool_call("same")])]))
        self.assertEqual(result["status"], "failed")
        execute.assert_called_once()

    def test_user_focus_keeps_every_schedule_and_is_redacted_in_trace(self):
        request = "Проверь первый график never-log-this-secret " + "x"*500
        result = self.invoke(iter([response()]), analysis_request=request)
        context = json.loads(self.requests[0]["input"][0]["content"])
        self.assertEqual(context["analysis_request"], request)
        self.assertEqual(len(context["schedules"]), 3)
        task = next(e for e in result["semantic_events"] if e["event"] == "task_started")
        self.assertNotIn("never-log-this-secret", task["analysis_request"])
        self.assertLessEqual(len(task["analysis_request"]),301)

    def test_exact_task_and_auto_mode_persist_even_when_agent_does_not_search(self):
        for request in (None, "", "  Проверить сроки\nбез догадок  "):
            with self.subTest(request=request):
                result = self.invoke(iter([response()]), analysis_request=request)
            self.assertEqual(result["analysis_request"], request if request is not None else "")
            self.assertEqual(result["rag_mode"], "auto")
            self.assertEqual(result["metrics"]["rag_calls"], 0)
            stored = json.loads((self.directory / (result["run_id"] + ".json")).read_text(encoding="utf-8"))
            self.assertEqual(stored["analysis_request"], result["analysis_request"])

    def test_bad_context_and_missing_key_do_not_call_api(self):
        result = self.invoke(iter([]), schedules=[])
        self.assertEqual(result["status"], "failed")
        self.create.assert_not_called()
        with patch.dict(os.environ, {}, clear=True), patch("openai.OpenAI") as client:
            result = run_agent(self.schedules,self.findings,self.date,trace_directory=self.directory,terminal_output=False)
        self.assertEqual(result["status"], "failed")
        client.assert_not_called()

    def test_write_failure_is_not_reported_as_success(self):
        blocked = self.directory / "blocked"
        blocked.write_text("file")
        with patch("openai.OpenAI") as factory, patch.dict(os.environ,{"OPENAI_API_KEY":"test"}):
            factory.return_value.__enter__.return_value.responses.create.return_value = response(text=json.dumps(self.payload()))
            with self.assertRaises(OSError):
                run_agent(self.schedules,self.findings,self.date,trace_directory=blocked,terminal_output=False)

    def test_unknown_token_usage_is_not_invented(self):
        value = response()
        value.usage = None
        result = self.invoke(iter([value]))
        self.assertIsNone(result["metrics"]["total_tokens"])

    def test_partial_usage_is_not_misreported_as_complete_run_total(self):
        value = response([tool_call(name="unknown")])
        value.usage = None
        result = self.invoke(iter([value, response()]))
        self.assertEqual(result["metrics"]["llm_calls"], 2)
        self.assertIsNone(result["metrics"]["total_tokens"])
        self.assertEqual(result["status"], "completed")

    def test_agent_rejects_cross_project_issue_and_unretrieved_source(self):
        value = self.payload([issue(self.schedules[0].version_id, "shared-id", "10")])
        value["projects"][0]["issues"][0]["references"].append({
            "version_id": self.schedules[1].version_id, "item_id": None, "code": None,
        })
        result = self.invoke(iter([response(text=json.dumps(value))]))
        self.assertEqual(result["status"], "failed")
        value["projects"][0]["issues"][0]["references"].pop()
        value["projects"][0]["issues"][0]["normative_sources"] = [{"source": "Unknown.docx", "clause": None}]
        result = self.invoke(iter([response(text=json.dumps(value))]))
        self.assertEqual(result["status"], "failed")
