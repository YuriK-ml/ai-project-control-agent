import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

import test_agent_settings as fixtures
import ui_navigation as navigation


class NavigationInterfaceTest(unittest.TestCase):
    setUp = fixtures.AgentSettingsInterfaceTest.setUp

    def app(self, query=None):
        app = AppTest.from_string("import streamlit_app as ui\nui.main()")
        if query:
            app.query_params.update(query)
        return app.run(timeout=20)

    def test_refresh_restores_each_section_subsection_and_language_without_actions(self):
        cases = [("agent", None, None, "Агент"),
                 ("additional", "additional", "reports", "Дополнительно"),
                 ("additional", "additional", "schedules", "Дополнительно"),
                 ("additional", "additional", "knowledge", "Дополнительно"),
                 ("intelligence", "intelligence", "consultations", "Project Intelligence"),
                 ("intelligence", "intelligence", "portfolio", "Project Intelligence")]
        for language in ("RU", "EN"):
            for section, group, tab, value in cases:
                with self.subTest(language=language, section=section, tab=tab):
                    query = {"section": section, "lang": language}
                    if group:
                        query[group] = tab
                    app = self.app(query)
                    refreshed = self.app(dict(app.query_params))
                    for current in (app, refreshed):
                        self.assertFalse(current.exception, current.exception)
                        self.assertEqual(current.radio(key="main_section").value, value)
                        self.assertEqual(current.selectbox(key="ui_language").value, language)
                        if group:
                            self.assertIn("navigation_tabs_" + group, current.session_state)
                        self.assertIn(("Version " if language == "EN" else "Версия ") + navigation.APP_VERSION,
                                      [e.value for e in current.caption])
        self.api.assert_not_called()
        self.rag.assert_not_called()
        self.generate.assert_not_called()

    def test_navigation_keeps_drafts_and_history_groups_are_independent(self):
        app = self.app({"section": "intelligence"})
        app.text_area(key="intelligence_question").set_value("Unsent search").run()
        app.text_area(key="intelligence_ai_question").set_value("Unsent AI question").run()
        for section in ("Агент", "Дополнительно", "Project Intelligence"):
            app.radio(key="main_section").set_value(section).run(timeout=20)
        self.assertEqual(app.text_area(key="intelligence_question").value, "Unsent search")
        self.assertEqual(app.text_area(key="intelligence_ai_question").value, "Unsent AI question")
        self.assertEqual(app.query_params["section"], "intelligence")
        labels = [e.label for e in app.expander]
        self.assertIn("Поисковые запросы", labels)
        self.assertIn("AI-консультации", labels)
        self.assertNotIn("В разработке", [e.value for e in app.caption])
        self.assertTrue(any("Портфельная аналитика находится в разработке" in e.value for e in app.info))
        self.api.assert_not_called()
        self.rag.assert_not_called()

    def test_tab_callbacks_keep_stable_codes_and_report_transition(self):
        state = {"navigation_tabs_additional": "Schedules", "main_section": "Дополнительно", "ui_language": "EN"}
        query = {}
        with patch.object(navigation.st, "session_state", state), patch.object(navigation.st, "query_params", query):
            navigation._remember_tab("additional", "navigation_tabs_additional", {"reports": "Reports", "schedules": "Schedules"})
            self.assertEqual(query["additional"], "schedules")
            navigation.select_reports()
            self.assertEqual(query, {"additional": "reports", "section": "additional", "lang": "EN"})
            self.assertEqual(state["navigation_additional"], "reports")

    def test_invalid_url_values_fall_back_without_actions(self):
        app = self.app({"section": "unknown", "lang": "unknown", "additional": "unknown"})
        self.assertEqual(app.radio(key="main_section").value, "Агент")
        self.assertEqual(app.selectbox(key="ui_language").value, "RU")
        self.assertFalse(app.exception)
        self.api.assert_not_called()


if __name__ == "__main__":
    unittest.main()
