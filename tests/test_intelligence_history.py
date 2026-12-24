import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from src.intelligence.history import load_history, remember_search, remember_consultation
import ui_intelligence as ui


def consultation(question="Who owns the schedule?"):
    return {"answered_at": datetime.now(timezone.utc).isoformat(), "search_query": "schedule",
            "question": question, "result": {"answer": "The project manager [1].", "citations": [{"id": "1", "quote": "The manager owns the schedule.", "clause": None}]},
            "evidence": [{"id": "1", "kind": "regulation", "source": "Policy.txt", "text": "The manager owns the schedule."}],
            "context_key": "MUST_NOT_STORE", "system_prompt": "MUST_NOT_STORE"}


class HistoryTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.directory = self.root / "data/intelligence_history"

    def test_missing_history_has_no_side_effects(self):
        data, errors = load_history(self.directory, "expert")
        self.assertEqual((data["searches"], data["consultations"], errors), ([], [], 0))
        self.assertFalse(self.directory.exists())

    def test_unique_search_parameters_latest_thirty_and_per_login_scope(self):
        for n in range(35):
            remember_search(self.directory, "expert", f"Query {n}", "archive", 5)
        remember_search(self.directory, "expert", "Query 10", "archive", 5)
        data, errors = load_history(self.directory, "expert")
        self.assertEqual(len(data["searches"]), 30)
        self.assertEqual(data["searches"][0]["query"], "Query 10")
        self.assertEqual(sum(r["query"] == "Query 10" for r in data["searches"]), 1)
        remember_search(self.directory, "expert", "Query 10", "regulations", 10)
        self.assertEqual(load_history(self.directory, "expert")[0]["searches"][0]["top_k"], 10)
        self.assertFalse(load_history(self.directory, "demo")[0]["searches"])
        self.assertEqual(errors, 0)

    def test_successful_consultations_keep_exact_snapshot_latest_thirty(self):
        for n in range(32):
            remember_consultation(self.directory, "expert", consultation(f"Question {n}"))
        data, errors = load_history(self.directory, "expert")
        self.assertEqual(len(data["consultations"]), 30)
        latest = data["consultations"][0]
        self.assertEqual(latest["question"], "Question 31")
        self.assertEqual(latest["evidence"], consultation()["evidence"])
        self.assertNotIn("context_key", latest)
        self.assertNotIn("system_prompt", latest)
        self.assertEqual(errors, 0)
        remember_search(self.directory, "expert", "schedule", "regulations", 5)
        self.assertEqual(load_history(self.directory, "expert")[0]["consultations"][0], latest)

    def test_corrupt_records_isolated_and_original_not_overwritten(self):
        remember_search(self.directory, "expert", "Good", "both", 5)
        path = next(self.directory.glob("*.json"))
        data = json.loads(path.read_text())
        data["searches"].append({"query": "Broken"})
        path.write_text(json.dumps(data))
        original = path.read_bytes()
        loaded, errors = load_history(self.directory, "expert")
        self.assertEqual(len(loaded["searches"]), 1)
        self.assertEqual(errors, 1)
        with self.assertRaises(ValueError):
            remember_search(self.directory, "expert", "New", "archive", 3)
        self.assertEqual(path.read_bytes(), original)
        path.write_text("broken JSON")
        self.assertEqual(load_history(self.directory, "expert")[1], 1)

    def test_atomic_failure_preserves_history_and_redacts_credentials(self):
        secret = "sk-" + "a" * 40
        with patch.dict(os.environ, {"OPENAI_API_KEY": secret}):
            remember_search(self.directory, "expert", "Check " + secret, "archive", 5)
        path = next(self.directory.glob("*.json"))
        original = path.read_bytes()
        self.assertNotIn(secret.encode(), original)
        with patch.object(Path, "replace", side_effect=OSError("synthetic failure")):
            with self.assertRaises(OSError):
                remember_search(self.directory, "expert", "New", "both", 5)
        self.assertEqual(path.read_bytes(), original)
        self.assertFalse(list(self.directory.glob("*.tmp")))

    def test_new_session_opens_saved_query_and_consultation_without_calls(self):
        remember_search(self.directory, "expert", "schedule", "archive", 10)
        saved = remember_consultation(self.directory, "expert", consultation())
        with patch("ui_access.authenticated_user", return_value="expert"), patch("ui_access.current_role", return_value="read_only"), patch.object(ui, "answer") as model, patch.object(ui, "retrieve_regulations") as rag:
            code = f"from pathlib import Path\nimport ui_intelligence as ui\nui.render_intelligence(Path({str(self.root)!r}))"
            app = AppTest.from_string(code).run()
            app.button(key="intelligence_recent_0").click().run()
            self.assertEqual(app.text_area(key="intelligence_question").value, "schedule")
            self.assertEqual(app.selectbox(key="intelligence_scope").value, "archive")
            self.assertEqual(app.session_state["intelligence_saved_top_k"], 10)
            app.button(key="intelligence_consultation_" + saved["id"]).click().run()
            self.assertFalse(app.exception, app.exception)
            self.assertIn(saved["result"]["answer"], [m.value for m in app.markdown])
            fresh = AppTest.from_string(code).run()
            self.assertTrue(fresh.button(key="intelligence_consultation_" + saved["id"]))
            model.assert_not_called()
            rag.assert_not_called()

    def test_actual_search_and_answer_are_saved_and_another_login_sees_none(self):
        rule = {"kind": "regulation", "source": "Policy.txt", "text": "The manager owns the schedule."}
        def answer(question, evidence, language, *, before_llm):
            before_llm()
            return consultation()["result"], [{**rule, "id": "1"}]
        with patch("ui_access.authenticated_user", return_value="expert") as identity, patch("ui_access.current_role", return_value="full"), patch.object(ui, "answer", side_effect=answer) as model, patch.object(ui, "retrieve_regulations", return_value=[rule]):
            app = AppTest.from_string(f"from pathlib import Path\nimport ui_intelligence as ui\nui.render_intelligence(Path({str(self.root)!r}))").run()
            app.text_area(key="intelligence_question").set_value("schedule").run()
            app.button(key="intelligence_local_search").click().run()
            app.checkbox(key="intelligence_material_0").check().run()
            app.text_area(key="intelligence_ai_question").set_value("Who owns it?").run()
            app.button(key="intelligence_answer").click().run()
            self.assertFalse(app.exception)
            data, _ = load_history(self.directory, "expert")
            self.assertEqual(data["consultations"][0]["question"], "Who owns it?")
            self.assertEqual(data["searches"][0]["query"], "schedule")
            identity.return_value = "demo"
            app.run()
            self.assertFalse(app.exception)
            self.assertFalse(app.session_state["intelligence_history_data"]["consultations"])
            self.assertFalse(app.text_area(key="intelligence_question").value)
            model.assert_called_once()
