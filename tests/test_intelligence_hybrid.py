"""Hybrid integration and explicit question/history actions, with no paid calls."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from streamlit.testing.v1 import AppTest

from src.intelligence.assistant import retrieve_regulations
from src.intelligence.history import remember_search, load_history
from src.rag.hybrid import search_hybrid
from src.rag.index import EMBEDDING_MODEL
from src.rag.loader import CHUNK_SCHEMA
import ui_intelligence as ui


def index_fixture():
    metadata = [{"source": "Порядок.txt", "chunk": n, "part": 1, "clause": str(n),
                 "section_number": "5", "section_title": "Действия РП", "scope": "Реализация",
                 "kind": "table"} for n in range(35)]
    texts = [f"График проекта: контроль сроков и корректирующие мероприятия, запись {n}" for n in range(35)]
    collection = Mock()
    collection.metadata = {"embedding_model": EMBEDDING_MODEL, "chunk_schema": CHUNK_SCHEMA}
    collection.count.return_value = 35
    collection.get.return_value = {"ids": [str(n) for n in range(35)], "documents": texts, "metadatas": metadata}
    collection.query.return_value = {"documents": [texts[:20]], "metadatas": [metadata[:20]],
                                    "distances": [[n / 100 for n in range(20)]]}
    return SimpleNamespace(collection=Mock(return_value=collection), embed=Mock(return_value=[[1., 0.]]))


class HybridIntegrationTest(unittest.TestCase):
    def test_selected_count_one_query_embedding_twenty_candidates_and_metadata(self):
        for count in (3, 5, 10, 15):
            with self.subTest(count=count):
                index = index_fixture()
                rows = search_hybrid(index, "Контроль сроков графика проекта", count)
                self.assertEqual(len(rows), count)
                index.embed.assert_called_once_with(["Контроль сроков графика проекта"])
                self.assertEqual(index.collection().query.call_args.kwargs["n_results"], 20)
                self.assertEqual(len({(r["source"], r["chunk"], r["part"]) for r in rows}), count)
                self.assertTrue(all(r["scope"] == "Реализация" and r["clause"] == str(r["chunk"]) for r in rows))
                index.collection().add.assert_not_called()
                index.collection().update.assert_not_called()

    def test_retrieval_switch_preserves_semantic_path_and_validates_fifteen(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            active = root / "data/chroma_db/active.json"
            active.parent.mkdir(parents=True)
            active.write_text('{}')
            hit = {"source": "Policy.txt", "text": "Original", "clause": "6", "scope": "Реализация"}
            with patch("src.rag.index.VectorIndex") as constructor, patch("src.rag.search.search", return_value=[hit]) as semantic, patch("src.rag.hybrid.search_hybrid", return_value=[hit]) as hybrid:
                for count in (3, 5, 10, 15):
                    self.assertEqual(retrieve_regulations(root, "query", count, hybrid=False)[0]["kind"], "regulation")
                    semantic.assert_called_with(constructor.return_value, "query", top_k=count)
                    self.assertEqual(retrieve_regulations(root, "query", count, hybrid=True)[0]["scope"], "Реализация")
                    hybrid.assert_called_with(constructor.return_value, "query", top_k=count)
                self.assertEqual(semantic.call_count, 4)
                self.assertEqual(hybrid.call_count, 4)
                with self.assertRaises(ValueError):
                    retrieve_regulations(root, "query", 20)

    def test_new_history_count_without_format_migration(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            remember_search(path, "tester", "query", "regulations", 15)
            history, errors = load_history(path, "tester")
            self.assertEqual(errors, 0)
            self.assertEqual(history["searches"][0]["top_k"], 15)
            self.assertEqual(set(history["searches"][0]), {"query", "scope", "top_k", "used_at"})


class IntelligenceHybridUITest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.rules = [{"kind": "regulation", "source": f"Policy{n}.txt", "text": f"Original {n}",
                       "clause": str(n), "scope": "Реализация"} for n in range(15)]
        for target, value in (("ui_access.current_role", "full"), ("ui_access.authenticated_user", None)):
            mock = patch(target, return_value=value)
            mock.start()
            self.addCleanup(mock.stop)
        self.rag = patch.object(ui, "retrieve_regulations", side_effect=lambda root, question, top_k, hybrid: self.rules[:top_k]).start()
        self.addCleanup(patch.stopall)
        self.model = patch.object(ui, "answer", side_effect=self.fake_answer).start()
        self.constructor = patch("openai.OpenAI", side_effect=AssertionError("Unexpected API call")).start()

    @staticmethod
    def fake_answer(question, evidence, language, *, before_llm):
        before_llm()
        return {"answer": "Synthetic answer", "citations": []}, [{**e, "id": str(n)} for n, e in enumerate(evidence, 1)]

    def app(self):
        return AppTest.from_string(f"from pathlib import Path\nimport ui_intelligence as ui\nui.render_intelligence(Path({str(self.root)!r}))").run()

    def searched(self):
        app = self.app()
        app.text_area(key="intelligence_question").set_value("Проверить сроки проекта").run()
        app.button(key="intelligence_local_search").click().run()
        app.checkbox(key="intelligence_material_0").check().run()
        app.checkbox(key="intelligence_material_1").check().run()
        return app

    def test_defaults_counts_invalidation_and_explicit_semantic_mode(self):
        app = self.searched()
        self.assertTrue(app.checkbox(key="intelligence_hybrid").value)
        self.assertEqual(app.selectbox(key="intelligence_top_k").value, 10)
        self.assertEqual(len(app.session_state["intelligence_search_results"]["evidence"]), 10)
        self.assertEqual(app.text_area(key="intelligence_ai_question").value, "")
        app.text_area(key="intelligence_ai_question").set_value("Мой ручной вопрос").run()
        for count in (3, 5, 15, 10):
            app.selectbox(key="intelligence_top_k").set_value(count).run()
            self.assertNotIn("intelligence_search_results", app.session_state)
            self.assertNotIn("intelligence_selected_materials", app.session_state)
            self.assertTrue(app.button(key="intelligence_answer").disabled)
            self.assertEqual(app.text_area(key="intelligence_ai_question").value, "Мой ручной вопрос")
            app.button(key="intelligence_local_search").click().run()
            self.assertEqual(app.text_area(key="intelligence_ai_question").value, "")
            self.assertEqual(len(app.session_state["intelligence_search_results"]["evidence"]), count)
            self.assertFalse(any(c.value for c in app.checkbox if (c.key or "").startswith("intelligence_material_")))
            app.checkbox(key="intelligence_material_0").check().run()
            app.text_area(key="intelligence_ai_question").set_value("Мой ручной вопрос").run()
        app.checkbox(key="intelligence_hybrid").uncheck().run()
        self.assertNotIn("intelligence_search_results", app.session_state)
        self.assertEqual(app.text_area(key="intelligence_ai_question").value, "Мой ручной вопрос")
        app.button(key="intelligence_local_search").click().run()
        self.assertEqual(app.text_area(key="intelligence_ai_question").value, "")
        self.rag.assert_called_with(self.root, "Проверить сроки проекта", top_k=10, hybrid=False)
        app.checkbox(key="intelligence_material_0").check().run()
        app.text_area(key="intelligence_ai_question").set_value("Мой ручной вопрос").run()
        app.text_area(key="intelligence_question").set_value("Другой поиск").run()
        self.assertNotIn("intelligence_selected_materials", app.session_state)
        self.assertEqual(app.text_area(key="intelligence_ai_question").value, "Мой ручной вопрос")
        self.assertFalse(app.exception, app.exception)
        self.constructor.assert_not_called()

    def test_draft_requires_explicit_replace_and_only_selected_materials_are_sent(self):
        app = self.searched()
        app.text_area(key="intelligence_ai_question").set_value("Не заменять без кнопки").run()
        app.button(key="intelligence_suggest_question").click().run()
        draft = app.session_state["intelligence_question_suggestion"]["text"]
        self.assertIn("Проверить сроки проекта", draft)
        self.assertIn("требования", draft)
        self.assertEqual(app.text_area(key="intelligence_ai_question").value, "Не заменять без кнопки")
        self.model.assert_not_called()
        app.button(key="intelligence_apply_question").click().run()
        self.assertEqual(app.text_area(key="intelligence_ai_question").value, draft)
        app.text_area(key="intelligence_ai_question").set_value("Отредактированный вопрос").run()
        app.button(key="intelligence_answer").click().run()
        self.model.assert_called_once()
        self.assertEqual(self.model.call_args.args[0], "Отредактированный вопрос")
        self.assertEqual(self.model.call_args.args[1], self.rules[:2])
        app.checkbox(key="intelligence_material_1").uncheck().run()
        self.assertEqual(app.text_area(key="intelligence_ai_question").value, "Отредактированный вопрос")
        self.assertFalse(app.exception, app.exception)
        self.constructor.assert_not_called()

    def test_pending_draft_is_invalidated_with_selection_and_large_draft_cannot_apply(self):
        app = self.searched()
        app.button(key="intelligence_suggest_question").click().run()
        app.checkbox(key="intelligence_material_1").uncheck().run()
        self.assertNotIn("intelligence_question_suggestion", app.session_state)
        app.text_area(key="intelligence_question").set_value("x" * 2000).run()
        app.button(key="intelligence_local_search").click().run()
        app.checkbox(key="intelligence_material_0").check().run()
        app.button(key="intelligence_suggest_question").click().run()
        self.assertTrue(app.button(key="intelligence_apply_question").disabled)
        self.assertTrue(any("2000" in w.value for w in app.warning))
        self.assertEqual(app.text_area(key="intelligence_ai_question").value, "")
        self.constructor.assert_not_called()

    def test_close_only_saved_preview_replace_preview_and_reopen(self):
        app = self.searched()
        app.text_area(key="intelligence_ai_question").set_value("Первый вопрос").run()
        app.button(key="intelligence_answer").click().run()
        app.text_area(key="intelligence_ai_question").set_value("Второй вопрос").run()
        app.button(key="intelligence_answer").click().run()
        records = app.session_state["intelligence_history_data"]["consultations"]
        before = {k: app.session_state[k] for k in ("intelligence_search_results", "intelligence_selected_materials", "intelligence_saved_question", "intelligence_saved_ai_question")}
        for record in records:
            app.button(key="intelligence_consultation_" + record["id"]).click().run()
            self.assertEqual(app.session_state["intelligence_opened_consultation"]["id"], record["id"])
            self.assertEqual(len([b for b in app.button if b.key == "intelligence_close_consultation"]), 1)
        app.button(key="intelligence_close_consultation").click().run()
        self.assertNotIn("intelligence_opened_consultation", app.session_state)
        self.assertEqual(app.session_state["intelligence_history_data"]["consultations"], records)
        for key, value in before.items():
            self.assertEqual(app.session_state[key], value)
        app.button(key="intelligence_consultation_" + records[0]["id"]).click().run()
        self.assertEqual(app.session_state["intelligence_opened_consultation"]["id"], records[0]["id"])
        app.session_state["ui_language"] = "EN"
        app.run()
        self.assertEqual(app.button(key="intelligence_close_consultation").label, "Close preview")
        self.assertEqual(self.model.call_count, 2)
        self.constructor.assert_not_called()

    def test_fifteen_results_do_not_raise_ten_material_context_limit(self):
        app = self.app()
        app.text_area(key="intelligence_question").set_value("schedule").run()
        app.selectbox(key="intelligence_top_k").set_value(15).run()
        app.button(key="intelligence_local_search").click().run()
        for n in range(11):
            app.checkbox(key=f"intelligence_material_{n}").check()
        app.run()
        app.text_area(key="intelligence_ai_question").set_value("Discuss selected materials").run()
        app.button(key="intelligence_answer").click().run()
        self.assertTrue(any("11" in w.value and "10" in w.value for w in app.warning))
        self.assertFalse(app.exception, app.exception)
        self.model.assert_not_called()
        self.constructor.assert_not_called()

    def test_templates_for_all_material_kinds_and_english_labels(self):
        for language in ("ru", "en"):
            with patch.object(ui, "tr", side_effect=lambda text, **kwargs: __import__('ui_localization').EN.get(text, text).format(**kwargs) if language == 'en' else text.format(**kwargs)):
                mixed = ui._suggest_question("Topic", [{"kind": "archive"}, {"kind": "regulation"}])
                archive = ui._suggest_question("Topic", [{"kind": "archive"}])
                rules = ui._suggest_question("Topic", [{"kind": "regulation"}])
                self.assertEqual(len({mixed, archive, rules}), 3)
                self.assertTrue(all("Topic" in q for q in (mixed, archive, rules)))
                self.assertIn("Compare" if language == "en" else "Сопоставь", mixed)
        app = self.app()
        app.session_state["ui_language"] = "EN"
        app.run()
        self.assertEqual(app.checkbox(key="intelligence_hybrid").label, "Hybrid regulatory search")
        self.assertEqual(app.button(key="intelligence_suggest_question").label, "Suggest a question from selected materials")
        self.constructor.assert_not_called()


class HybridNavigationTest(unittest.TestCase):
    def setUp(self):
        from test_agent_settings import AgentSettingsInterfaceTest
        AgentSettingsInterfaceTest.setUp(self)

    def test_off_mode_fifteen_results_drafts_and_selection_survive_navigation_ru_en(self):
        rule = {"kind": "regulation", "source": "Policy.txt", "text": "Rule"}
        with patch.object(ui, "retrieve_regulations", return_value=[rule]) as retrieval:
            app = AppTest.from_string("import streamlit_app as ui\nui.main()").run(timeout=20)
            app.radio(key="main_section").set_value("Project Intelligence").run()
            app.checkbox(key="intelligence_hybrid").uncheck().run()
            app.selectbox(key="intelligence_top_k").set_value(15).run()
            app.text_area(key="intelligence_question").set_value("Find schedule rules").run()
            app.button(key="intelligence_local_search").click().run()
            app.checkbox(key="intelligence_material_0").check().run()
            app.text_area(key="intelligence_ai_question").set_value("My draft").run()
            for language in ("EN", "RU"):
                app.selectbox(key="ui_language").set_value(language).run()
                for section in ("Агент", "Дополнительно", "Project Intelligence"):
                    app.radio(key="main_section").set_value(section).run(timeout=20)
                self.assertFalse(app.checkbox(key="intelligence_hybrid").value)
                self.assertEqual(app.selectbox(key="intelligence_top_k").value, 15)
                self.assertTrue(app.checkbox(key="intelligence_material_0").value)
                self.assertEqual(app.text_area(key="intelligence_ai_question").value, "My draft")
                self.assertFalse(app.exception, app.exception)
            retrieval.assert_called_once_with(self.root, "Find schedule rules", top_k=15, hybrid=False)
            self.api.assert_not_called()


if __name__ == "__main__":
    unittest.main()
