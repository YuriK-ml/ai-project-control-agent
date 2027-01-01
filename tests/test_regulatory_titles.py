"""Presentation-only regression checks; source text, metadata and order are data."""
import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

import ui_localization as locale


RESULTS = [
    {"source": "1. Кодекс по реализации ИТ-проектов.txt", "clause": "4.2.1.3.2", "text": "Исходный текст и контекст 1"},
    {"source": "2. Порядок ведения ИТ-проектов.txt", "clause": "6", "text": "Исходный текст и контекст 2"},
    {"source": "3. Очень длинное исходное название нормативного документа для проверки переноса заголовка на узком экране без сокращения имени.txt", "text": "Исходный текст и контекст 3"},
]


def labels(language):
    prefix, clause = ("№", "Пункт") if language == "RU" else ("No.", "Provision")
    return [f"{prefix} {i} — {r['source']}" + (f" · {clause} {r['clause']}" if r.get("clause") else "")
            for i, r in enumerate(RESULTS, 1)]


class RegulatoryTitleTest(unittest.TestCase):
    def test_exact_localized_titles_keep_original_names_and_metadata(self):
        original = copy.deepcopy(RESULTS)
        for language in ("RU", "EN"):
            with patch.object(locale, "language", return_value=language):
                self.assertEqual([locale.regulatory_result_title(i, r["source"], r.get("clause"))
                                  for i, r in enumerate(RESULTS, 1)], labels(language))
        self.assertEqual(RESULTS, original)

    def test_missing_clause_and_literal_braces_do_not_add_or_translate_data(self):
        for language in ("RU", "EN"):
            with patch.object(locale, "language", return_value=language):
                for clause in (None, ""):
                    title = locale.regulatory_result_title(8, "2. Регламент {A}.txt", clause)
                    self.assertEqual(title, ("№" if language == "RU" else "No.") + " 8 — 2. Регламент {A}.txt")


class RegulatoryTitleUITest(unittest.TestCase):
    def test_intelligence_expanders_and_checkbox_selection_unchanged_ru_en(self):
        evidence = [{**r, "kind": "regulation"} for r in RESULTS]
        for language in ("RU", "EN"):
            code = ("import streamlit as st\nimport ui_intelligence as ui\n"
                    f"st.session_state['ui_language']={language!r}\nevidence={evidence!r}\n"
                    "st.session_state.setdefault('intelligence_search_results', {'evidence':evidence})\n"
                    "ui._show_matches(evidence)")
            app = AppTest.from_string(code).run()
            self.assertEqual([e.label for e in app.expander], labels(language))
            self.assertEqual([t.value for t in app.text], [r["text"] for r in RESULTS])
            self.assertTrue(all(not e.proto.expanded for e in app.expander))
            self.assertEqual(len(app.checkbox), 3)
            app.checkbox(key="intelligence_material_1").check().run()
            self.assertEqual(app.session_state["intelligence_selected_materials"], {"1"})
            self.assertEqual(app.session_state["intelligence_search_results"]["evidence"], evidence)
            self.assertFalse(app.exception, app.exception)

    def test_knowledge_base_expanders_keep_order_and_full_text_ru_en(self):
        for language in ("RU", "EN"):
            with tempfile.TemporaryDirectory() as temp, patch("ui_access.current_role", return_value="full"), patch("ui_access.authenticated_user", return_value=None), patch("src.rag.index.VectorIndex") as factory, patch("src.rag.search.search", return_value=copy.deepcopy(RESULTS)) as search, patch("openai.OpenAI") as api:
                factory.return_value.stats.return_value = {"available": True, "chunks": 785, "documents": 2}
                code = ("import streamlit as st\nfrom pathlib import Path\nimport streamlit_app as ui\n"
                        f"st.session_state['ui_language']={language!r}\nui.render_knowledge_base(Path({temp!r}))")
                app = AppTest.from_string(code).run()
                app.text_area(key="rag_query").set_value("schedule").run()
                app.button(key="rag_search").click().run()
                blocks = [e for e in app.expander if e.label in labels(language)]
                self.assertEqual([e.label for e in blocks], labels(language))
                self.assertEqual([e.text[0].value for e in blocks], [r["text"] for r in RESULTS])
                self.assertTrue(all(not e.proto.expanded for e in blocks))
                search.assert_called_once_with(factory.return_value, "schedule", top_k=5)
                factory.return_value.build.assert_not_called()
                api.assert_not_called()
                self.assertFalse(app.exception, app.exception)


if __name__ == "__main__":
    unittest.main()
