import json
import os
import tempfile
import unittest
from dataclasses import replace
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src.agent.analyzer import analyze_project
from src.agent.result import validate_result
from report_helpers import schedules, report, issue


class AnalysisDiagnosticsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.schedules = schedules(2)
        self.schedules[0].items.append(replace(self.schedules[0].items[0], id="PRIVATE-external",
                                               code="PRIVATE-code", is_external=True))
        self.findings = {s.version_id: [] for s in self.schedules}
        self.normative = "Источник: PRIVATE-source.docx\nПункт 7. PRIVATE-fragment."

    def invoke(self, payload, status="completed", error=None):
        response = SimpleNamespace(status=status, output_text=payload if isinstance(payload, str) else json.dumps(payload),
                                   usage=SimpleNamespace(input_tokens=16934, output_tokens=4498, total_tokens=21432))
        with patch.dict(os.environ, {"OPENAI_API_KEY": "PRIVATE-secret"}), patch("openai.OpenAI") as api:
            create = api.return_value.__enter__.return_value.responses.create
            create.return_value = response
            create.side_effect = error
            try:
                analyze_project(self.schedules, self.findings, date(2026, 12, 7),
                                normative_context=self.normative, trace_directory=self.directory)
            except RuntimeError:
                pass
        saved = json.loads(next(self.directory.glob("*.json")).read_text(encoding="utf-8"))
        for path in self.directory.glob("*.json"):
            path.unlink()
        return saved

    def test_reference_errors_have_distinct_codes_and_original_response_indexes(self):
        cases = [
            ({"version_id": "v2", "item_id": "same", "code": "10"}, "reference_schedule_mismatch"),
            ({"version_id": "v1", "item_id": None, "code": "10"}, "schedule_reference_code"),
            ({"version_id": "v1", "item_id": "PRIVATE-unknown", "code": "10"}, "unknown_work"),
            ({"version_id": "v1", "item_id": "PRIVATE-external", "code": "PRIVATE-code"}, "external_work"),
            ({"version_id": "v1", "item_id": "same", "code": "PRIVATE-wrong"}, "reference_code_mismatch"),
        ]
        for ref, reason in cases:
            with self.subTest(reason=reason):
                bad = issue()
                bad["references"] = [issue()["references"][0], ref]
                payload = report(["v2", "v1"], [issue(), bad])
                with self.assertRaises(ValueError):
                    validate_result(json.dumps(payload), self.schedules, [])
                saved = self.invoke(payload)
                event = saved["technical_events"][0]
                self.assertEqual(event["reason_code"], reason)
                self.assertEqual(event["stage"], "result_validation")
                self.assertEqual(event["path"], "projects[1].issues[1].references[1]")
                self.assertEqual(event["error_type"], "ValueError")
                self.assertNotIn("PRIVATE", json.dumps(event))
                self.assertEqual(saved["status"], "failed")
                self.assertIsNone(saved["management_result"])

    def test_normative_source_and_clause_errors_do_not_record_source_or_excerpt(self):
        for source, clause, reason in (("PRIVATE-other.docx", None, "normative_source_not_retrieved"),
                                       ("PRIVATE-source.docx", "PRIVATE-clause", "normative_clause_absent")):
            bad = issue()
            bad["normative_sources"] = [{"source": source, "clause": clause}]
            saved = self.invoke(report(["v1", "v2"], [bad]))
            event = saved["technical_events"][0]
            self.assertEqual(event["reason_code"], reason)
            self.assertEqual(event["path"], "projects[0].issues[0].normative_sources[0]")
            self.assertNotIn("PRIVATE", json.dumps(event))

    def test_incomplete_empty_json_schema_and_coverage_errors(self):
        bad_type = report(["v1", "v2"])
        bad_type["projects"][0]["issues"] = "PRIVATE-response"
        cases = [
            (report(["v1", "v2"]), "incomplete", "model_response_incomplete", "model_response"),
            ("", "completed", "model_response_empty", "model_response"),
            ('{"PRIVATE-response":', "completed", "invalid_json", "json_parse"),
            ('{"summary":"PRIVATE","summary":"PRIVATE"}', "completed", "duplicate_json_field", "json_parse"),
            (bad_type, "completed", "invalid_field_type", "schema_validation"),
            (report(["v1"]), "completed", "schedule_coverage", "result_validation"),
        ]
        for payload, status, reason, stage in cases:
            with self.subTest(reason=reason):
                event = self.invoke(payload, status)["technical_events"][0]
                self.assertEqual(event["reason_code"], reason)
                self.assertEqual(event["stage"], stage)
                self.assertEqual(event["response_status"], status)
                self.assertNotIn("PRIVATE", json.dumps(event))

    def test_unknown_api_errors_never_log_arbitrary_error_text(self):
        event = self.invoke({}, error=ValueError("PRIVATE-response PRIVATE-secret"))["technical_events"][0]
        self.assertEqual(event["stage"], "model_request")
        self.assertEqual(event["reason_code"], "model_request_error")
        self.assertNotIn("PRIVATE", json.dumps(event))
        self.assertNotIn("path", event)

    def test_valid_report_still_completes_without_diagnostics(self):
        good = issue()
        good["normative_sources"] = [{"source": "PRIVATE-source.docx", "clause": "7"}]
        saved = self.invoke(report(["v1", "v2"], [good]))
        self.assertEqual(saved["status"], "completed")
        self.assertEqual(saved["technical_events"], [{"event": "analysis_completed"}])
        self.assertEqual(saved["metrics"]["llm_calls"], 1)


if __name__ == "__main__":
    unittest.main()
