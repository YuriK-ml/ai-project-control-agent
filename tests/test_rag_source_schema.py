import json
import os
import tempfile
import unittest
from copy import deepcopy
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src.agent.analyzer import analyze_project
from src.agent.context import build_context
from src.agent.result import RESULT_SCHEMA, _validate
from report_helpers import schedules, report, issue


def source_field(schema):
    return schema["properties"]["projects"]["items"]["properties"]["issues"]["items"]["properties"][
        "normative_sources"]["items"]["properties"]["source"]


class RagSourceSchemaTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.schedules = schedules(2)
        self.findings = {s.version_id: [] for s in self.schedules}
        self.day = date(2026, 12, 7)
        self.base = deepcopy(RESULT_SCHEMA)
        self.fragments = [
            {"source": "01. Порядок Ё.docx", "text": "Пункт 7. Проверить сроки. Упомянут Other.docx."},
            {"source": "02. РЕГЛАМЕНТ.docx", "text": "Пункт 8. Уточнить состояние."},
            {"source": "01. Порядок Ё.docx", "text": "Другой фрагмент того же источника."},
        ]

    def invoke(self, payload, fragments=None, use_rag=True):
        response = SimpleNamespace(status="completed", output_text=json.dumps(payload), usage=None)
        with patch.dict(os.environ, {"OPENAI_API_KEY": "synthetic-test"}), patch("openai.OpenAI") as api, patch(
            "src.rag.index.VectorIndex"), patch("src.rag.search.search", return_value=self.fragments if fragments is None else fragments) as search:
            create = api.return_value.__enter__.return_value.responses.create
            create.return_value = response
            try:
                result = analyze_project(self.schedules, self.findings, self.day, use_rag=use_rag,
                                         trace_directory=self.directory)
            finally:
                self.options = create.call_args.kwargs if create.called else None
                self.calls = create.call_count
                self.search_calls = search.call_count
        return result

    def test_exact_names_only_and_correct_citations_preserved(self):
        entry = issue()
        entry["normative_sources"] = [{"source": "01. Порядок Ё.docx", "clause": "7"},
                                      {"source": "02. РЕГЛАМЕНТ.docx", "clause": "8"}]
        payload = report(["v1", "v2"], [entry])
        result = self.invoke(payload)
        schema = self.options["text"]["format"]["schema"]
        self.assertEqual(source_field(schema)["enum"], ["01. Порядок Ё.docx", "02. РЕГЛАМЕНТ.docx"])
        self.assertEqual(json.loads(self.options["input"])["allowed_normative_sources"], source_field(schema)["enum"])
        _validate(payload, schema)
        self.assertEqual(result["management_result"]["projects"][0]["issues"][0]["normative_sources"], entry["normative_sources"])
        self.assertEqual((self.calls, self.search_calls), (1, 1))
        self.assertEqual(RESULT_SCHEMA, self.base)
        self.assertNotIn("enum", schema["properties"]["summary"])
        self.assertIn("copy an allowed name exactly", self.options["instructions"])
        restored = deepcopy(schema)
        source_field(restored).pop("enum")
        self.assertEqual(restored, self.base)

    def test_unretrieved_or_reformatted_names_are_still_rejected(self):
        for name in ("Other.docx", "01. Порядок Ё", "01. порядок Ё.docx", "01. Порядок Е.docx"):
            with self.subTest(name=name):
                entry = issue()
                entry["normative_sources"] = [{"source": name, "clause": None}]
                payload = report(["v1", "v2"], [entry])
                # The mock deliberately ignores the enum: Python must still refuse it.
                with self.assertRaises(RuntimeError):
                    self.invoke(payload)
                with self.assertRaises(ValueError):
                    _validate(payload, self.options["text"]["format"]["schema"])
        events = [json.loads(p.read_text(encoding="utf-8"))["technical_events"][0] for p in self.directory.glob("*.json")]
        self.assertTrue(all(e["reason_code"] == "normative_source_not_retrieved" for e in events))

    def test_empty_citations_valid_and_missing_clause_still_rejected(self):
        self.assertEqual(self.invoke(report(["v1", "v2"], [issue()]))["status"], "completed")
        entry = issue()
        entry["normative_sources"] = [{"source": "01. Порядок Ё.docx", "clause": "999"}]
        with self.assertRaises(RuntimeError):
            self.invoke(report(["v1", "v2"], [entry]))
        events = [json.loads(p.read_text(encoding="utf-8"))["technical_events"][0] for p in self.directory.glob("*.json")]
        self.assertTrue(any(e.get("reason_code") == "normative_clause_absent" for e in events))

    def test_requests_are_isolated_and_rag_off_retains_previous_context_and_schema(self):
        payload = report(["v1", "v2"])
        self.invoke(payload)
        first_schema = self.options["text"]["format"]["schema"]
        self.invoke(payload, fragments=[{"source": "Another.docx", "text": "Требование."}])
        self.assertEqual(source_field(self.options["text"]["format"]["schema"])["enum"], ["Another.docx"])
        self.assertEqual(source_field(first_schema)["enum"], ["01. Порядок Ё.docx", "02. РЕГЛАМЕНТ.docx"])
        self.invoke(payload, use_rag=False)
        self.assertEqual(self.options["text"]["format"]["schema"], self.base)
        self.assertEqual(json.loads(self.options["input"]), json.loads(build_context(self.schedules, self.findings, self.day)))
        self.assertNotIn("allowed_normative_sources", self.options["instructions"])
        self.assertEqual(self.search_calls, 0)
        self.assertEqual(RESULT_SCHEMA, self.base)

    def test_no_retrieved_fragments_blocks_model_call(self):
        with self.assertRaises(RuntimeError):
            self.invoke(report(["v1", "v2"]), fragments=[])
        self.assertEqual(self.calls, 0)
        self.assertEqual(RESULT_SCHEMA, self.base)


if __name__ == "__main__":
    unittest.main()
