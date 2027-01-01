"""Release checks: explicit search resets only the current AI question, not history."""
from pathlib import Path
import unittest
from unittest.mock import patch

from pypdf import PdfReader
from streamlit.testing.v1 import AppTest

import ui_intelligence as intelligence
import ui_navigation as navigation
from src.intelligence.assistant import ConsultationError
import test_intelligence_hybrid as intelligence_fixture
import test_agent_settings as agent_fixture


class SearchQuestionResetTest(unittest.TestCase):
    setUp = intelligence_fixture.IntelligenceHybridUITest.setUp
    fake_answer = staticmethod(intelligence_fixture.IntelligenceHybridUITest.fake_answer)
    app = intelligence_fixture.IntelligenceHybridUITest.app
    searched = intelligence_fixture.IntelligenceHybridUITest.searched

    def test_every_search_click_clears_current_question_and_proposal_in_ru_en_both_modes(self):
        for language in ("RU", "EN"):
            for hybrid in (True, False):
                with self.subTest(language=language, hybrid=hybrid):
                    app = self.searched()
                    app.session_state["ui_language"] = language
                    app.run()
                    app.checkbox(key="intelligence_hybrid").set_value(hybrid).run()
                    app.button(key="intelligence_local_search").click().run()
                    app.checkbox(key="intelligence_material_0").check().run()
                    app.text_area(key="intelligence_ai_question").set_value("Manual draft").run()
                    app.button(key="intelligence_suggest_question").click().run()
                    self.assertIn("intelligence_question_suggestion", app.session_state)
                    query = app.text_area(key="intelligence_question").value
                    calls = self.rag.call_count
                    app.button(key="intelligence_local_search").click().run()
                    self.assertEqual(app.text_area(key="intelligence_ai_question").value, "")
                    self.assertEqual(app.session_state["intelligence_saved_ai_question"], "")
                    self.assertNotIn("intelligence_question_suggestion", app.session_state)
                    self.assertEqual(app.text_area(key="intelligence_question").value, query)
                    self.assertEqual(app.checkbox(key="intelligence_hybrid").value, hybrid)
                    self.assertEqual(app.selectbox(key="intelligence_top_k").value, 10)
                    self.assertEqual(self.rag.call_count, calls, "Valid search caching must remain unchanged")
                    app.text_area(key="intelligence_ai_question").set_value("Another draft").run()
                    app.button(key="intelligence_local_search").click().run()
                    self.assertEqual(app.text_area(key="intelligence_ai_question").value, "")
                    self.assertFalse(app.exception, app.exception)
        self.model.assert_not_called()
        self.constructor.assert_not_called()

    def test_selection_rerender_history_open_close_and_manual_edits_keep_question(self):
        app = self.searched()
        app.text_area(key="intelligence_ai_question").set_value("Saved question").run()
        app.button(key="intelligence_answer").click().run()
        saved = app.session_state["intelligence_history_data"]["consultations"]
        app.text_area(key="intelligence_ai_question").set_value("Current manual question").run()
        app.checkbox(key="intelligence_material_1").uncheck().run()
        app.checkbox(key="intelligence_material_1").check().run()
        app.run()  # A passive rerender, like viewing expanded details, is not a search.
        app.button(key="intelligence_consultation_" + saved[0]["id"]).click().run()
        self.assertEqual(app.text_area(key="intelligence_ai_question").value, "Current manual question")
        app.button(key="intelligence_close_consultation").click().run()
        self.assertEqual(app.text_area(key="intelligence_ai_question").value, "Current manual question")
        app.button(key="intelligence_local_search").click().run()
        self.assertEqual(app.text_area(key="intelligence_ai_question").value, "")
        self.assertEqual(app.session_state["intelligence_history_data"]["consultations"], saved)
        app.button(key="intelligence_consultation_" + saved[0]["id"]).click().run()
        self.assertEqual(app.session_state["intelligence_opened_consultation"]["id"], saved[0]["id"])
        self.assertEqual(app.text_area(key="intelligence_ai_question").value, "")
        self.assertFalse(app.exception, app.exception)
        self.model.assert_called_once()
        self.constructor.assert_not_called()

    def test_parameter_changes_preserve_question_until_explicit_search(self):
        app = self.searched()
        app.text_area(key="intelligence_ai_question").set_value("Keep until search").run()
        app.checkbox(key="intelligence_hybrid").uncheck().run()
        self.assertEqual(app.text_area(key="intelligence_ai_question").value, "Keep until search")
        app.selectbox(key="intelligence_top_k").set_value(15).run()
        app.text_area(key="intelligence_question").set_value("New search topic").run()
        self.assertEqual(app.text_area(key="intelligence_ai_question").value, "Keep until search")
        app.button(key="intelligence_local_search").click().run()
        self.assertEqual(app.text_area(key="intelligence_ai_question").value, "")
        self.assertEqual(app.text_area(key="intelligence_question").value, "New search topic")
        self.rag.assert_called_with(self.root, "New search topic", top_k=15, hybrid=False)
        self.constructor.assert_not_called()

    def test_failed_search_also_clears_question_without_deleting_consultations(self):
        app = self.searched()
        app.text_area(key="intelligence_ai_question").set_value("Old draft").run()
        app.button(key="intelligence_suggest_question").click().run()
        with patch.object(intelligence, "_find_sources", side_effect=ConsultationError("rag", "search_failed")):
            app.button(key="intelligence_local_search").click().run()
        self.assertEqual(app.text_area(key="intelligence_ai_question").value, "")
        self.assertNotIn("intelligence_question_suggestion", app.session_state)
        self.assertTrue(app.error)
        self.assertFalse(app.exception, app.exception)
        self.model.assert_not_called()
        self.constructor.assert_not_called()

    def test_proposal_after_search_requires_explicit_acceptance_and_remains_editable(self):
        app = self.searched()
        app.text_area(key="intelligence_ai_question").set_value("Previous draft").run()
        app.button(key="intelligence_local_search").click().run()
        app.button(key="intelligence_suggest_question").click().run()
        self.assertEqual(app.text_area(key="intelligence_ai_question").value, "")
        draft = app.session_state["intelligence_question_suggestion"]["text"]
        app.button(key="intelligence_apply_question").click().run()
        self.assertEqual(app.text_area(key="intelligence_ai_question").value, draft)
        app.text_area(key="intelligence_ai_question").set_value("Edited proposal").run()
        self.assertEqual(app.session_state["intelligence_saved_ai_question"], "Edited proposal")
        self.assertFalse(app.exception, app.exception)
        self.model.assert_not_called()
        self.constructor.assert_not_called()


class ReleaseVersionTest(unittest.TestCase):
    setUp = agent_fixture.AgentSettingsInterfaceTest.setUp

    def test_single_runtime_version_and_pilot_status_shown_in_both_languages(self):
        self.assertEqual(navigation.APP_VERSION, "1.0.0")
        app = AppTest.from_string("import streamlit_app as ui\nui.main()").run(timeout=20)
        for language, version, status in (("RU", "Версия 1.0.0", "Первая версия для пилотной эксплуатации"),
                                          ("EN", "Version 1.0.0", "First release for pilot operation")):
            app.selectbox(key="ui_language").set_value(language).run()
            caption = next(c for c in app.caption if c.value == version)
            self.assertEqual(caption.proto.help, status)
            self.assertFalse(app.exception, app.exception)
        self.api.assert_not_called()

    def test_current_guides_html_pdf_and_release_documentation_match(self):
        root = Path(__file__).resolve().parents[1]
        for language in ("RU", "EN"):
            markdown = (root / "docs" / f"USER_GUIDE_AI_PROJECT_CONTROL_AGENT_{language}.md").read_text(encoding="utf-8")
            html = (root / "static" / f"user_guide_{language.lower()}.html").read_text(encoding="utf-8")
            pdf = "\n".join(p.extract_text() for p in PdfReader(root / "static" / f"user_guide_{language.lower()}.pdf").pages)
            for text in (markdown, html, pdf):
                self.assertIn("1.0.0", text)
                self.assertIn("Каждое нажатие" if language == "RU" else "Each click", text)
        for name in ("README.md", "docs/ARCHITECTURE_AI_PROJECT_CONTROL_AGENT.md"):
            self.assertIn("Версия 1.0.0", (root / name).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
