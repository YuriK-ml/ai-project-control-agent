import json
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from src.intelligence.history import load_history, remember_search
import streamlit_app as ui
import ui_rag_history as history
import test_agent_settings as fixtures

REAL_KNOWLEDGE_BASE = ui.render_knowledge_base

class RagHistoryTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.identity = self.stack.enter_context(patch("ui_access.authenticated_user", return_value="expert"))
        self.role = self.stack.enter_context(patch("ui_access.current_role", return_value="full"))
        self.factory = self.stack.enter_context(patch("src.rag.index.VectorIndex"))
        self.factory.return_value.stats.return_value = {"available": True, "chunks": 785, "documents": 2}
        self.search = self.stack.enter_context(patch("src.rag.search.search", return_value=[{"source":"Policy.txt", "text":"Original normative text"}]))
        self.api = self.stack.enter_context(patch("openai.OpenAI", side_effect=AssertionError("No API")))

    def app(self):
        return AppTest.from_string(f"from pathlib import Path\nimport streamlit_app as ui\nui.render_knowledge_base(Path({str(self.root)!r}))").run(timeout=20)

    def test_persistent_last_twenty_isolated_from_intelligence_and_other_logins(self):
        directory = self.root / "data/intelligence_history/rag"
        for i in range(23):
            remember_search(directory, "expert", f"Query {i}", "regulations", (3,5,10)[i%3], limit=20)
        data, errors = load_history(directory, "expert")
        self.assertEqual(len(data["searches"]), 20)
        self.assertEqual(data["searches"][0]["query"], "Query 22")
        self.assertEqual(errors, 0)
        self.assertEqual(data["consultations"], [])
        self.assertEqual(set(data["searches"][0]), {"query","scope","top_k","used_at"})
        self.assertFalse(load_history(directory, "demo")[0]["searches"])
        self.assertFalse(load_history(self.root / "data/intelligence_history", "expert")[0]["searches"])
        remember_search(directory, "expert", "Query 22", "regulations", 5, limit=20)
        self.assertEqual(len(load_history(directory, "expert")[0]["searches"]), 20)

    def test_successful_search_reopens_without_search_or_writing_results(self):
        app = self.app()
        self.assertEqual(app.selectbox(key="rag_top_k").value, 5)
        query = "Long search\n" + "Normative question " * 20
        app.text_area(key="rag_query").set_value(query).run()
        app.selectbox(key="rag_top_k").set_value(10).run()
        self.search.assert_not_called()
        app.button(key="rag_search").click().run()
        self.search.assert_called_once_with(self.factory.return_value, query, top_k=10)
        directory = self.root / "data/intelligence_history/rag"
        path = next(directory.glob("*.json"))
        original = path.read_bytes()
        self.assertNotIn(b"Original normative text", original)
        self.assertNotIn(b"Policy.txt", original)
        fresh = self.app()
        self.assertEqual(fresh.text_area(key="rag_query").value, "")
        fresh.button(key="rag_history_open_0").click().run()
        self.assertEqual(fresh.text_area(key="rag_query").value, query)
        self.assertEqual(fresh.selectbox(key="rag_top_k").value, 10)
        self.assertEqual(self.search.call_count, 1)
        self.assertEqual(path.read_bytes(), original)
        self.api.assert_not_called()

    def test_identity_change_clears_private_draft_and_history(self):
        app = self.app()
        app.text_area(key="rag_query").set_value("Private query").run()
        app.button(key="rag_search").click().run()
        self.identity.return_value = "demo"
        app.run()
        self.assertFalse(app.text_area(key="rag_query").value)
        self.assertFalse(app.session_state["rag_history_records"])
        self.assertFalse(app.exception)

    def test_corrupt_history_is_not_overwritten_and_failed_search_not_saved(self):
        app = self.app()
        app.text_area(key="rag_query").set_value("Query").run()
        self.search.side_effect = RuntimeError("synthetic failure")
        app.button(key="rag_search").click().run()
        directory = self.root / "data/intelligence_history/rag"
        self.assertFalse(list(directory.glob("*.json")))
        self.search.side_effect = None
        app.button(key="rag_search").click().run()
        path = next(directory.glob("*.json"));path.write_text("corrupt", encoding="utf-8")
        app.button(key="rag_search").click().run()
        self.assertEqual(path.read_text(encoding="utf-8"), "corrupt")
        self.assertTrue(app.warning)
        self.assertFalse(app.exception)

    def test_read_only_never_opens_index_or_runs_search(self):
        self.role.return_value = "read_only"
        app = self.app()
        self.assertTrue(app.text_area(key="rag_query").disabled)
        self.assertTrue(app.button(key="rag_search").disabled)
        self.factory.assert_not_called()
        self.search.assert_not_called()
        self.api.assert_not_called()


class RagNavigationTest(unittest.TestCase):
    setUp = fixtures.AgentSettingsInterfaceTest.setUp

    def test_draft_and_count_survive_navigation_and_stay_independent(self):
        with patch.object(ui, "render_knowledge_base", REAL_KNOWLEDGE_BASE), patch("src.rag.index.VectorIndex") as factory, patch("src.rag.search.search") as search:
            factory.return_value.stats.return_value = {"available": True, "chunks": 785, "documents": 2}
            app = AppTest.from_string("import streamlit_app as ui\nui.main()").run(timeout=20)
            app.radio(key="main_section").set_value("Дополнительно").run()
            app.text_area(key="rag_query").set_value("Unsent RAG draft\nSecond line").run()
            app.selectbox(key="rag_top_k").set_value(10).run()
            for section in ("Агент", "Project Intelligence", "Дополнительно"):
                app.radio(key="main_section").set_value(section).run()
                if section == "Project Intelligence":
                    self.assertEqual(app.text_area(key="intelligence_question").value, "")
            self.assertEqual(app.text_area(key="rag_query").value, "Unsent RAG draft\nSecond line")
            self.assertEqual(app.selectbox(key="rag_top_k").value, 10)
            app.selectbox(key="ui_language").set_value("EN").run()
            self.assertEqual(app.text_area(key="rag_query").value, "Unsent RAG draft\nSecond line")
            self.assertFalse(app.exception)
            search.assert_not_called()
            self.api.assert_not_called()


if __name__ == "__main__":
    unittest.main()
