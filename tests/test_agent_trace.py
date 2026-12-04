import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr
from datetime import date
from pathlib import Path
from unittest.mock import patch

from src.agent.trace import RunTrace, safe_text


class AgentTraceTest(unittest.TestCase):
    def test_terminal_toggle_does_not_disable_json_and_events_have_same_run(self):
        with tempfile.TemporaryDirectory() as directory:
            for enabled in (False, True):
                output = io.StringIO()
                with self.subTest(enabled=enabled), redirect_stderr(output):
                    trace = RunTrace(date(2026, 11, 29), 2, 3, Path(directory), enabled)
                    trace.data["llm_calls"] = 1
                    trace.record("technical", 1, "tool_result", status="completed",
                                 tool="search_regulations", fragment_count=3)
                    trace.record("semantic", 1, "information_received",
                                 description="Получены три фрагмента.")
                    result = trace.finish("completed", {"projects": [], "summary": "Проверить сроки.", "overall_actions": []})
                self.assertEqual(bool(output.getvalue()), enabled)
                path = Path(directory) / (result["run_id"] + ".json")
                stored = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(stored, result)
                self.assertEqual(stored["management_result"]["summary"], "Проверить сроки.")
                self.assertEqual(stored["status"], "completed")
                self.assertNotEqual(stored["technical_events"], stored["semantic_events"])
                self.assertTrue(all("step" in e for e in stored["technical_events"]))
                if enabled:
                    self.assertIn("[TRACE] Saved:", output.getvalue())
                    self.assertIn("Получены три фрагмента", output.getvalue())
            self.assertEqual(len(list(Path(directory).glob("*.json"))), 2)

    def test_secrets_are_redacted_before_bounding_text_and_logging(self):
        secret = "sk-test-a-long-private-key-1234567890"
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {"OPENAI_API_KEY": secret}
        ):
            text = safe_text(secret + " " + "x" * 1000, 50)
            self.assertTrue(text.startswith("[REDACTED]"))
            self.assertLessEqual(len(text), 51)
            output = io.StringIO()
            with redirect_stderr(output):
                trace = RunTrace(date(2026, 11, 29), 1, 0, Path(directory), True)
                trace.record("technical", 1, "tool_call", arguments=safe_text(secret))
                result = trace.finish("completed", {"projects": [], "summary": "Public conclusion " + secret, "overall_actions": []})
            raw = next(Path(directory).glob("*.json")).read_text(encoding="utf-8")
            self.assertNotIn(secret, raw)
            self.assertNotIn(secret, output.getvalue())
            self.assertIn("[REDACTED]", result["management_result"]["summary"])
