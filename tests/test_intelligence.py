import json
import ast
import tempfile
import os
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from streamlit.testing.v1 import AppTest

from src.agent.result import validate_result
from src.agent.trace import new_run, save_run
from src.intelligence.archive import (archive_rows, select_rows, summarize, search_archive,
                                      archive_page, group_archive_matches)
from src.intelligence.assistant import (answer, bounded_evidence, retrieve_regulations, MAX_CONTEXT,
                                        ConsultationError, selected_evidence)
from report_helpers import schedules, report, issue
import ui_intelligence as ui


def material_boxes(app):
    return [c for c in app.checkbox if (c.key or "").startswith("intelligence_material_")]


class IntelligenceTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.directory = self.root / "data/analysis_runs"
        self.schedules = schedules(2)

    def saved(self, day, status="completed"):
        value = new_run("agent", self.schedules, {s.version_id: [] for s in self.schedules}, day, "mock")
        value["status"] = status
        if status == "completed":
            value["management_result"] = validate_result(
                json.dumps(report(("v1", "v2"), [issue(), issue("v2", priority="high")])), self.schedules, [])
        return save_run(value, self.directory)

    def test_validated_archive_period_priorities_and_exact_repetitions(self):
        self.saved(date(2026, 1, 1))
        self.saved(date(2026, 1, 2))
        self.saved(date(2026, 1, 3), "failed")
        (self.directory / "broken.json").write_text("{}")
        rows, errors = archive_rows(self.directory)
        self.assertEqual(errors, 1)
        keys = {r["project_key"] for r in rows}
        chosen = select_rows(rows, keys, date(2026, 1, 1), date(2026, 1, 2))
        summary = summarize(chosen)
        self.assertEqual((summary["projects"], summary["runs"], summary["issue_occurrences"], summary["distinct_formulations"]), (2, 2, 4, 2))
        self.assertEqual(summary["priorities"], {"medium": 2, "high": 2})
        self.assertEqual(len(summary["repeated"]), 2)
        self.assertEqual(len(search_archive(rows, "исполнение")), 4)
        self.assertEqual(search_archive(rows, "unrelated"), [])
        self.assertEqual(len(select_rows(rows, [next(iter(keys))], date(2026, 1, 2), date(2026, 1, 2))), 1)
        with self.assertRaises(ValueError):
            select_rows(rows, keys, date(2026, 2, 1), date(2026, 1, 1))

    def test_equal_names_do_not_merge_identity(self):
        self.saved(date(2026, 1, 1))
        rows, _ = archive_rows(self.directory)
        for row in rows:
            row["name"] = "Same name"
        self.assertEqual(summarize(rows)["projects"], 2)
        rows[1]["project_key"] = ("project_server", rows[0]["project_key"][1])
        self.assertEqual(summarize(rows)["projects"], 2)

    def test_one_model_call_sources_language_and_no_archive_write(self):
        evidence = [{"kind": "regulation", "source": "Policy.docx", "text": "7. Create a baseline."}]
        for language in ("ru", "en"):
            result = {"answer": "Supported answer", "citations": [{"id": "1"}]}
            client = MagicMock()
            client.responses.create.return_value = SimpleNamespace(status="completed", output_text=json.dumps(result))
            with patch("openai.OpenAI") as constructor:
                constructor.return_value.__enter__.return_value = client
                actual, sources = answer("Baseline requirements?", evidence, language)
            self.assertEqual(actual["citations"], [{"id": "1", "quote": evidence[0]["text"], "clause": None}])
            self.assertEqual(sources[0]["source"], "Policy.docx")
            client.responses.create.assert_called_once()
            self.assertIn("English." if language == "en" else "Russian.", client.responses.create.call_args.kwargs["instructions"])
            schema = client.responses.create.call_args.kwargs["text"]["format"]["schema"]
            self.assertEqual(set(schema["properties"]["citations"]["items"]["properties"]), {"id"})
            self.assertFalse(self.directory.exists())

    def test_no_answer_and_unverified_citations(self):
        evidence = [{"kind": "regulation", "source": "Policy.docx", "text": "7. Baseline"}]
        client = MagicMock()
        with patch("openai.OpenAI") as constructor:
            constructor.return_value.__enter__.return_value = client
            client.responses.create.return_value = SimpleNamespace(status="completed", output_text=json.dumps({"answer": "No evidence", "citations": []}))
            self.assertEqual(answer("unrelated", evidence)[0]["citations"], [])
            for citation in ({"id": "2"},
                             {"id": "1", "quote": "invented", "clause": None},
                             {"id": "1", "quote": "Baseline", "clause": "9"}):
                client.responses.create.return_value.output_text = json.dumps({"answer": "x", "citations": [citation]})
                with self.assertRaises(ValueError):
                    answer("q", evidence)
            client.responses.create.return_value.status = "incomplete"
            with self.assertRaises(ValueError):
                answer("q", evidence)

    def test_limits_missing_index_and_existing_search_reuse(self):
        entries = bounded_evidence([{"kind": "regulation", "source": "s", "text": "x" * 4000}] * 5)
        self.assertTrue(all(len(e["text"]) == 4000 for e in entries))
        with self.assertRaises(ConsultationError):
            bounded_evidence([{"kind": "regulation", "source": "s", "text": "x" * 5000}] * 30)
        self.assertLessEqual(len(json.dumps(entries, ensure_ascii=False)), MAX_CONTEXT)
        with patch("src.rag.index.VectorIndex") as index:
            with self.assertRaises(ValueError):
                retrieve_regulations(self.root, "q")
            index.assert_not_called()
            path = self.root / "data/chroma_db"
            path.mkdir(parents=True)
            (path / "active.json").write_text("{}")
            with patch("src.rag.search.search", return_value=[{"source": "Policy.docx", "text": "Evidence"}]) as search:
                for count in (3, 5, 10):
                    self.assertEqual(retrieve_regulations(self.root, "q", count)[0]["source"], "Policy.docx")
                    self.assertEqual(search.call_args.kwargs["top_k"], count)

    def test_original_excerpts_are_quoted_without_model_transcription(self):
        evidence = [{"kind": "regulation", "source": "Policy.docx", "text": '7. Создаёт\u00a0«базовый» план.\nСверяет выполнение.'},
                    {"kind": "archive", "source": "Project", "text": 'Historical assessment:\n  Check schedule.'}]
        client = MagicMock()
        client.responses.create.return_value = SimpleNamespace(status="completed", output_text=json.dumps(
            {"answer": "A paraphrased assessment", "citations": [{"id": "1"}, {"id": "2"}]}))
        with patch("openai.OpenAI") as constructor:
            constructor.return_value.__enter__.return_value = client
            result, supplied = answer("Question", evidence)
        self.assertEqual([c["quote"] for c in result["citations"]], [e["text"] for e in evidence])
        self.assertTrue(all(c["clause"] is None for c in result["citations"]))
        self.assertEqual(result["answer"], "A paraphrased assessment")
        self.assertEqual([s["id"] for s in supplied], ["1", "2"])
        client.responses.create.assert_called_once()

    def test_selected_sources_spinner_and_independent_report_search(self):
        archive = {"kind": "archive", "source": "Project", "run_id": "synthetic", "analysis_date": "2026-01-01", "title": "Issue", "text": "Archive evidence", "project_key": ("planr", "v1"), "issue_index": 0, "score": 1,
                   "facts": ["Archive evidence"], "management_assessment": "Assessment", "recommended_action": "Action"}
        for scope in ("both", "regulations", "archive"):
            with self.subTest(scope=scope), patch("ui_access.current_role", return_value="full"), patch.object(ui, "retrieve_regulations", return_value=[{"kind": "regulation", "source": "Policy", "text": "Rule"}]) as rag, patch.object(ui, "search_archive", return_value=[archive]) as search, patch.object(ui, "answer", return_value=({"answer": "AI answer", "citations": []}, [])) as model, patch.object(ui.st, "spinner") as spinner:
                app = AppTest.from_string(f"from pathlib import Path\nimport ui_intelligence as ui\nui.render_intelligence(Path({str(self.root)!r}))").run()
                app.selectbox(key="intelligence_scope").set_value(scope).run()
                app.text_area(key="intelligence_question").set_value("Question").run()
                self.assertTrue(app.button(key="intelligence_answer").disabled)
                app.button(key="intelligence_local_search").click().run()
                self.assertFalse(app.exception, app.exception)
                app.checkbox(key="intelligence_material_0").check().run()
                app.text_area(key="intelligence_ai_question").set_value(app.text_area(key="intelligence_question").value).run()
                app.button(key="intelligence_answer").click().run()
                self.assertFalse(app.exception, app.exception)
                self.assertEqual(rag.call_count, int(scope != "archive"))
                self.assertEqual(search.call_count, int(scope != "regulations"))
                model.assert_called_once()
                self.assertIn(unittest.mock.call("Ищу информацию и формирую ответ…"), spinner.call_args_list)
                app.button(key="intelligence_local_search").click().run()
                self.assertFalse(app.exception)
                self.assertEqual(app.button(key="intelligence_local_search").label, "Найти в источниках")
                self.assertIn("Найденные фрагменты", [c.value for c in app.caption])
                self.assertEqual(rag.call_count, int(scope != "archive"))
                self.assertEqual(search.call_count, int(scope != "regulations"))
                self.assertTrue(app.expander)
                model.assert_called_once()

    def test_permission_and_session_limits_rechecked(self):
        state = {}
        with patch.object(ui.st, "session_state", state), patch("ui_access.current_role", return_value="read_only"):
            with self.assertRaises(PermissionError):
                ui._reserve()
        self.assertEqual(state, {})
        with patch.object(ui.st, "session_state", state), patch("ui_access.current_role", return_value="full"):
            for _ in range(10):
                ui._reserve()
            with self.assertRaises(ValueError):
                ui._reserve()

    def test_apptest_both_languages_readonly_no_paid_calls_and_empty_archive(self):
        with patch("ui_access.current_role", return_value="read_only"), patch.object(ui, "answer") as model, patch.object(ui, "retrieve_regulations") as rag:
            app = AppTest.from_string(
                "from pathlib import Path\nimport streamlit as st\n"
                "st.selectbox('Language', ['RU', 'EN'], key='ui_language')\n"
                f"import ui_intelligence as ui\nui.render_intelligence(Path({str(self.root)!r}))"
            ).run()
            self.assertTrue(app.button(key="intelligence_local_search").disabled)
            app.selectbox(key="intelligence_scope").set_value("archive").run()
            app.text_area(key="intelligence_question").set_value("Question").run()
            for language in ("RU", "EN", "RU"):
                app.selectbox(key="ui_language").set_value(language).run()
                self.assertFalse(app.exception)
                self.assertTrue(app.button(key="intelligence_answer").disabled)
                app.button(key="intelligence_local_search").click().run()
                self.assertFalse(app.exception)
            model.assert_not_called()
            rag.assert_not_called()

    def test_apptest_full_consultation_and_portfolio_placeholder(self):
        self.saved(date(2026, 1, 1))
        response = ({"answer": "Historical assessments only", "citations": []}, [])
        with patch("ui_access.current_role", return_value="full"), patch.object(ui, "answer", return_value=response) as model, patch.object(ui, "retrieve_regulations", return_value=[]), patch.object(ui, "summarize") as aggregate, patch.object(ui, "_portfolio") as portfolio:
            app = AppTest.from_string(f"from pathlib import Path\nimport ui_intelligence as ui\nui.render_intelligence(Path({str(self.root)!r}))").run()
            self.assertFalse(app.exception, app.exception)
            app.text_area(key="intelligence_question").set_value("исполнение").run()
            app.button(key="intelligence_local_search").click().run()
            app.checkbox(key="intelligence_material_0").check().run()
            app.text_area(key="intelligence_ai_question").set_value(app.text_area(key="intelligence_question").value).run()
            app.button(key="intelligence_answer").click().run()
            self.assertFalse(app.exception, app.exception)
            model.assert_called_once()
            self.assertFalse([b for b in app.button if b.key == "intelligence_summary"])
            self.assertEqual(len(app.tabs), 2)
            self.assertEqual(len(app.tabs[1].info), 1)
            self.assertFalse(app.tabs[1].button)
            self.assertFalse(app.tabs[1].dataframe)
            aggregate.assert_not_called()
            portfolio.assert_not_called()

    def test_all_new_ui_labels_are_translated(self):
        from ui_localization import EN
        tree = ast.parse(Path(ui.__file__).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "tr":
                if node.args and isinstance(node.args[0], ast.Constant):
                    self.assertIn(node.args[0].value, EN)

    def test_readonly_forged_submit_does_not_call_retrieval_or_model(self):
        st = MagicMock()
        st.session_state = {}
        st.selectbox.return_value = "both"
        st.text_area.return_value = "Question"
        st.button.side_effect = lambda label, **kwargs: kwargs.get("key") == "intelligence_answer"
        with patch.object(ui, "st", st), patch("ui_access.current_role", return_value="read_only"), patch.object(ui, "answer") as model, patch.object(ui, "retrieve_regulations") as retrieval:
            ui._knowledge(self.root, [])
            retrieval.assert_not_called()
            model.assert_not_called()
            st.error.assert_called_once()

    def test_reserve_only_at_model_call_and_failed_request_is_counted(self):
        state = {}
        client = MagicMock()
        client.responses.create.side_effect = RuntimeError("PRIVATE provider message")
        with patch.object(ui.st, "session_state", state), patch("ui_access.current_role", return_value="full"), patch.dict(os.environ, {"OPENAI_API_KEY": "synthetic-test"}), patch("openai.OpenAI") as constructor:
            constructor.return_value.__enter__.return_value = client
            with self.assertRaises(ConsultationError):
                answer("q", [], before_llm=ui._reserve)
            self.assertEqual(state.get("intelligence_requests", 0), 0)
            with self.assertRaises(RuntimeError):
                answer("q", [{"source": "s", "kind": "regulation", "text": "t"}], before_llm=ui._reserve)
            self.assertEqual(state["intelligence_requests"], 1)

    def test_diagnostics_do_not_expose_exception_or_evidence(self):
        with patch.object(ui.st, "error") as display, self.assertLogs("ui_intelligence", level="WARNING") as logs:
            ui._diagnose(RuntimeError("PRIVATE query secret /server/path"), "rag")
            ui._diagnose(ConsultationError("validation", "unknown_source"), "llm")
        self.assertIn("stage=rag reason_code=stage_error", logs.output[0])
        self.assertIn("stage=validation reason_code=unknown_source", logs.output[1])
        self.assertNotIn("PRIVATE", str(display.call_args_list) + str(logs.output))

    def test_api_and_validation_reason_codes(self):
        from openai import AuthenticationError
        import httpx
        evidence = [{"source": "s", "kind": "regulation", "text": "1. Fact"}]
        client = MagicMock()
        with patch.dict(os.environ, {"OPENAI_API_KEY": "synthetic-test"}), patch("openai.OpenAI") as constructor:
            constructor.return_value.__enter__.return_value = client
            client.responses.create.side_effect = AuthenticationError("PRIVATE", response=httpx.Response(401, request=httpx.Request("POST", "https://example.test")), body=None)
            with self.assertRaises(ConsultationError) as caught:
                answer("q", evidence)
            self.assertEqual((caught.exception.stage, caught.exception.reason_code), ("llm", "api_authentication"))
            client.responses.create.side_effect = None
            client.responses.create.return_value = SimpleNamespace(status="incomplete", incomplete_details=SimpleNamespace(reason="max_output_tokens"))
            with self.assertRaises(ConsultationError) as caught:
                answer("q", evidence)
            self.assertEqual(caught.exception.reason_code, "output_limit")
            client.responses.create.return_value = SimpleNamespace(status="completed", output_text=json.dumps({"answer": "x", "citations": [{"id": "2"}]}))
            with self.assertRaises(ConsultationError) as caught:
                answer("q", evidence)
            self.assertEqual(caught.exception.reason_code, "unknown_source")

    def test_rag_failure_does_not_consume_consultation(self):
        with patch("ui_access.current_role", return_value="full"), patch.object(ui, "retrieve_regulations", side_effect=ValueError("PRIVATE")), patch.object(ui, "answer") as model:
            app = AppTest.from_string(f"from pathlib import Path\nimport ui_intelligence as ui\nui.render_intelligence(Path({str(self.root)!r}))").run()
            app.text_area(key="intelligence_question").set_value("Question").run()
            app.button(key="intelligence_local_search").click().run()
            self.assertFalse(app.exception)
            self.assertNotIn("intelligence_requests", app.session_state)
            self.assertIn("search_failed", app.error[0].value)
            self.assertNotIn("PRIVATE", app.error[0].value)
            model.assert_not_called()

    def test_source_search_cache_freshness_and_embedding_budget(self):
        state = {}
        rule = {"kind": "regulation", "source": "Policy", "text": "Exact original\nfragment"}
        with patch.object(ui.st, "session_state", state), patch("ui_access.current_role", return_value="full"), patch.object(ui, "retrieve_regulations", return_value=[rule]) as rag, patch.object(ui, "search_archive", return_value=[]) as archive:
            self.assertEqual(ui._find_sources(self.root, [], "Question", "both"), [rule])
            self.assertEqual(ui._find_sources(self.root, [], "Question", "both"), [rule])
            self.assertEqual(rag.call_count, 1)
            self.assertEqual(archive.call_count, 1)
            self.assertNotIn("intelligence_requests", state)
            ui._find_sources(self.root, [], "Changed", "both")
            self.assertEqual(rag.call_count, 2)
            manifest = self.root / "data/chroma_db/active.json"
            manifest.parent.mkdir(parents=True)
            manifest.write_text('{"collection":"rebuilt"}')
            ui._find_sources(self.root, [], "Changed", "both")
            self.assertEqual(rag.call_count, 3)
            self.directory.mkdir(parents=True)
            (self.directory / "new.json").write_text("{}")
            ui._find_sources(self.root, [], "Changed", "both")
            self.assertEqual(rag.call_count, 4)
            ui._find_sources(self.root, [], "Changed", "archive")
            self.assertEqual(rag.call_count, 4)
            state["intelligence_embedding_searches"] = 10
            with self.assertRaises(ConsultationError) as caught:
                ui._find_sources(self.root, [], "Another", "regulations")
            self.assertEqual(caught.exception.reason_code, "embedding_session_limit")
            self.assertEqual(rag.call_count, 4)

    def test_readonly_source_search_checks_permission_before_embedding(self):
        with patch.object(ui.st, "session_state", {}), patch("ui_access.current_role", return_value="read_only"), patch.object(ui, "retrieve_regulations") as rag, patch.object(ui, "search_archive", return_value=[]) as archive:
            for scope in ("both", "regulations"):
                with self.assertRaises(PermissionError):
                    ui._find_sources(self.root, [], "Question", scope)
            self.assertEqual(ui._find_sources(self.root, [], "Question", "archive"), [])
            rag.assert_not_called()
            archive.assert_called_once()

    def test_search_then_ai_reuses_fragments_without_embedding_or_regeneration(self):
        rule = {"kind": "regulation", "source": "Policy", "text": "Exact original\nfragment"}
        with patch("ui_access.current_role", return_value="full"), patch.object(ui, "retrieve_regulations", return_value=[rule]) as rag, patch.object(ui, "search_archive", return_value=[]) as archive, patch.object(ui, "answer", return_value=({"answer": "Answer", "citations": []}, [])) as model:
            app = AppTest.from_string(f"from pathlib import Path\nimport ui_intelligence as ui\nui.render_intelligence(Path({str(self.root)!r}))").run()
            app.text_area(key="intelligence_question").set_value("Question").run()
            app.button(key="intelligence_local_search").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.expander[0].label, "№ 1 — Policy")
            self.assertIn(rule["text"], [e.value for e in app.text])
            model.assert_not_called()
            self.assertTrue(app.button(key="intelligence_answer").disabled)
            app.checkbox(key="intelligence_material_0").check().run()
            app.text_area(key="intelligence_ai_question").set_value(app.text_area(key="intelligence_question").value).run()
            app.button(key="intelligence_answer").click().run()
            self.assertFalse(app.exception)
            rag.assert_called_once()
            archive.assert_called_once()
            model.assert_called_once()
            self.assertEqual(model.call_args.args[1], [rule])

    def test_archive_all_matches_grouping_sorting_and_pages(self):
        older = [issue() for _ in range(25)]
        for index, value in enumerate(older):
            value["title"] = "matched important" if index == 0 else f"matched {index}"
        older[0]["facts"] = ["Full fact " + "x" * 3000]
        rows = [dict(project_key=("project_server", "ru"), name="Same name", run_id="run1", analysis_date="2026-01-01", issues=older),
                dict(project_key=("project_server", "en"), name="Same name", run_id="run2", analysis_date="2026-01-02", issues=[{**issue(), "title": "matched"}] * 2),
                dict(project_key=("project_server", "ru"), name="Same name", run_id="run3", analysis_date="2026-01-03", issues=[{**issue(), "title": "matched"}, {**issue(), "title": "unrelated"}])]
        matches = search_archive(rows, "matched important")
        self.assertEqual(len(matches), 28)
        self.assertEqual(matches[0]["run_id"], "run3")
        self.assertGreater(len(next(m for m in matches if m["score"] == 2)["text"]), 3000)
        indexed = [(str(i), m) for i, m in enumerate(matches)]
        first, second = archive_page(indexed), archive_page(indexed, page=2)
        self.assertEqual((len(first), len(second)), (20, 8))
        self.assertEqual(len({position for position, _ in first + second}), 28)
        self.assertEqual(archive_page(indexed, "relevance")[0][1]["score"], 2)
        grouped = group_archive_matches(indexed)
        self.assertEqual(len(grouped), 2)
        self.assertEqual(len(grouped[("project_server", "ru")]), 2)
        self.assertFalse(any(m["title"] == "unrelated" for m in matches))

    def test_context_limit_refuses_without_truncation_or_api(self):
        for evidence in ([{"kind": "regulation", "source": "s", "text": "x"}] * 11,
                         [{"kind": "regulation", "source": "s", "text": "x" * 4001}],
                         [{"kind": "regulation", "source": "s" * 1000, "text": "x" * 2300}] * 10):
            with patch("openai.OpenAI") as api:
                callback = MagicMock()
                with self.assertRaises(ConsultationError) as caught:
                    answer("Question", evidence, before_llm=callback)
                self.assertEqual(caught.exception.reason_code, "context_limit")
                callback.assert_not_called()
                api.assert_not_called()

    def test_multiple_selected_materials_pagination_and_no_hidden_search(self):
        rows = [dict(project_key=("planr", "v1"), name="Project", run_id="run1", analysis_date="2026-01-01",
                     issues=[{**issue(), "title": f"matched {n}"} for n in range(25)])]
        rules = [{"kind": "regulation", "source": f"Policy{n}", "text": f"Original {n}"} for n in range(3)]
        def fake_answer(question, evidence, language, *, before_llm):
            before_llm()
            return {"answer": "Saved", "citations": []}, []
        with patch("ui_access.current_role", return_value="full"), patch.object(ui, "archive_rows", return_value=(rows, 0)), patch.object(ui, "retrieve_regulations", return_value=rules) as rag, patch.object(ui, "answer", side_effect=fake_answer) as model:
            app = AppTest.from_string(f"from pathlib import Path\nimport ui_intelligence as ui\nui.render_intelligence(Path({str(self.root)!r}))").run()
            self.assertTrue(app.button(key="intelligence_answer").disabled)
            app.text_area(key="intelligence_question").set_value("matched").run()
            app.button(key="intelligence_local_search").click().run()
            self.assertEqual(len(material_boxes(app)), 23)
            self.assertTrue(app.button(key="intelligence_answer").disabled)
            app.checkbox(key="intelligence_material_0").check().run()
            app.checkbox(key="intelligence_material_1").check().run()
            app.checkbox(key="intelligence_material_3").check().run()
            app.number_input(key="intelligence_archive_page").set_value(2).run()
            self.assertEqual(len(material_boxes(app)), 8)
            app.checkbox(key="intelligence_material_23").check().run()
            app.text_area(key="intelligence_ai_question").set_value(app.text_area(key="intelligence_question").value).run()
            app.button(key="intelligence_answer").click().run()
            self.assertFalse(app.exception, app.exception)
            model.assert_called_once()
            sent = model.call_args.args[1]
            self.assertEqual(len(sent), 4)
            self.assertEqual(sent[:2], rules[:2])
            self.assertEqual([m["issue_index"] for m in sent[2:]], [0, 20])
            rag.assert_called_once_with(self.root, "matched", top_k=10, hybrid=True)
            self.assertEqual(app.session_state["intelligence_requests"], 1)
            app.text_area(key="intelligence_question").set_value("Changed").run()
            self.assertTrue(app.button(key="intelligence_answer").disabled)
            self.assertNotIn("intelligence_search_results", app.session_state)
            self.assertNotIn("intelligence_selected_materials", app.session_state)
            rag.assert_called_once()

    def test_ui_long_issue_is_complete_but_not_silently_truncated_for_ai(self):
        fact = "matched " + "x" * 4000
        rows = [dict(project_key=("planr", "v1"), name="Project", run_id="run1", analysis_date="2026-01-01",
                     issues=[{**issue(), "facts": [fact]}])]
        with patch("ui_access.current_role", return_value="full"), patch.object(ui, "archive_rows", return_value=(rows, 0)), patch.object(ui, "answer") as model:
            app = AppTest.from_string(f"from pathlib import Path\nimport ui_intelligence as ui\nui.render_intelligence(Path({str(self.root)!r}))").run()
            app.selectbox(key="intelligence_scope").set_value("archive").run()
            app.text_area(key="intelligence_question").set_value("matched").run()
            app.button(key="intelligence_local_search").click().run()
            self.assertIn(fact, [text.value for text in app.text])
            app.checkbox(key="intelligence_material_0").check().run()
            app.text_area(key="intelligence_ai_question").set_value(app.text_area(key="intelligence_question").value).run()
            app.button(key="intelligence_answer").click().run()
            self.assertFalse(app.exception)
            self.assertTrue(app.warning)
            self.assertNotIn("intelligence_requests", app.session_state)
            model.assert_not_called()

    def test_checkboxes_outside_details_and_report_uuid_only_in_tooltip(self):
        run_id = "00000000-0000-4000-8000-000000000001"
        rows = [dict(project_key=("planr", "v1"), name="Project", run_id=run_id,
                     analysis_date="2026-01-02", issues=[{**issue(), "title": "matched issue"}])]
        with patch("ui_access.current_role", return_value="full"), patch.object(ui, "archive_rows", return_value=(rows, 0)), patch.object(ui, "retrieve_regulations", return_value=[{"kind": "regulation", "source": "Policy", "text": "Original"}]):
            app = AppTest.from_string(f"from pathlib import Path\nimport ui_intelligence as ui\nui.render_intelligence(Path({str(self.root)!r}))").run()
            self.assertFalse(app.tabs[0].info)
            app.text_area(key="intelligence_question").set_value("matched").run()
            app.button(key="intelligence_local_search").click().run()
            self.assertEqual(len(material_boxes(app)), 2)
            self.assertTrue(all(not expander.checkbox for expander in app.expander))
            captions = [caption.value for caption in app.caption]
            self.assertIn("Анализ от 02.01.2026", captions)
            self.assertFalse(any(run_id in caption for caption in captions))
            caption = next(c for c in app.caption if c.value == "Анализ от 02.01.2026")
            self.assertIn(run_id, caption.proto.help)
            app.checkbox(key="intelligence_material_1").check().run()
            self.assertFalse(app.exception)
            self.assertTrue(app.checkbox(key="intelligence_material_1").value)

    def test_source_expandables_follow_real_citation_ids(self):
        evidence = [{"id": "1", "kind": "regulation", "source": "Policy", "text": "Original policy"},
                    {"id": "2", "kind": "archive", "source": "Project", "title": "Issue",
                     "analysis_date": "2026-01-02", "run_id": "synthetic-run", "text": "Original issue"}]
        result = {"answer": "Assessment [2], policy [1]", "citations": [{"id": "2"}, {"id": "1"}]}
        app = AppTest.from_string(f"import ui_intelligence as ui\nui._show_answer({result!r}, {evidence!r})").run()
        self.assertFalse(app.exception, app.exception)
        self.assertEqual(app.markdown[0].value, result["answer"])
        self.assertEqual([e.label for e in app.expander], ["[2] Project · Issue · 02.01.2026", "[1] Policy"])
        self.assertTrue(all(not e.proto.expanded for e in app.expander))
        self.assertEqual(app.expander[0].text[0].value, "Original issue")
        self.assertEqual(app.expander[1].text[0].value, "Original policy")

    def test_recent_questions_hide_old_answer_and_history_is_manual(self):
        rule = {"kind": "regulation", "source": "Policy", "text": "Original policy"}
        def fake_answer(question, evidence, language, *, before_llm):
            before_llm()
            return {"answer": "Saved answer [1]", "citations": [{"id": "1"}]}, [{**rule, "id": "1"}]
        with patch("ui_access.current_role", return_value="full"), patch.object(ui, "retrieve_regulations", return_value=[rule]) as rag, patch.object(ui, "answer", side_effect=fake_answer) as model:
            app = AppTest.from_string(f"from pathlib import Path\nimport ui_intelligence as ui\nui.render_intelligence(Path({str(self.root)!r}))").run()
            app.text_area(key="intelligence_question").set_value("First question").run()
            app.button(key="intelligence_local_search").click().run()
            app.checkbox(key="intelligence_material_0").check().run()
            app.text_area(key="intelligence_ai_question").set_value(app.text_area(key="intelligence_question").value).run()
            app.button(key="intelligence_answer").click().run()
            self.assertFalse(app.exception)
            self.assertIn("answered_at", app.session_state["intelligence_chat"][0])
            self.assertFalse([e for e in app.expander if e.label == "История консультаций"])
            app.button(key="intelligence_recent_0").click().run()
            self.assertFalse(app.exception, app.exception)
            self.assertNotIn("intelligence_active_answer", app.session_state)
            history = next(e for e in app.expander if e.label == "История")
            self.assertFalse(history.proto.expanded)
            self.assertFalse(history.markdown)
            record = app.session_state["intelligence_history_data"]["consultations"][0]
            app.button(key="intelligence_consultation_" + record["id"]).click().run()
            self.assertFalse(app.exception, app.exception)
            history = next(e for e in app.expander if e.label == "История")
            self.assertEqual(history.markdown[0].value, "Saved answer [1]")
            self.assertIn("First question", [text.value for text in history.text])
            self.assertTrue(any("МСК" in caption.value for caption in history.caption))
            model.assert_called_once()
            rag.assert_called_once()
            app.checkbox(key="intelligence_material_0").uncheck().run()
            self.assertNotIn("intelligence_active_answer", app.session_state)
            self.assertEqual(len(app.session_state["intelligence_chat"]), 1)

    def test_queued_material_callback_after_invalidation_cannot_read_deleted_or_reused_key(self):
        state = {"intelligence_search_results": {"evidence": [{}, {}]},
                 "intelligence_selection_generation": 4, "intelligence_material_0": True,
                 "intelligence_selected_materials": {"1"}}
        with patch.object(ui.st, "session_state", state):
            ui._invalidate_sources()
            # The invalidation callback leaves widget keys alive for the batch.
            self.assertTrue(state["intelligence_material_0"])
            ui._select_material("0", "intelligence_material_0", 4)
            self.assertNotIn("intelligence_selected_materials", state)
            state["intelligence_search_results"] = {"evidence": [{}, {}]}
            ui._reset_material_widgets()
            self.assertFalse(state["intelligence_material_0"])
            ui._select_material("0", "intelligence_material_0", 4)
            self.assertNotIn("intelligence_selected_materials", state)
            # A widget unmounted by Streamlit is not a valid selection event.
            del state["intelligence_material_0"]
            ui._select_material("0", "intelligence_material_0", 5)
            self.assertNotIn("intelligence_selected_materials", state)

    def test_search_and_checkbox_in_same_batch_and_top_k_change(self):
        rules = [{"kind": "regulation", "source": f"Policy{n}", "text": f"Original {n}"} for n in range(2)]
        with patch("ui_access.current_role", return_value="full"), patch.object(ui, "retrieve_regulations", return_value=rules), patch.object(ui, "answer") as model:
            app = AppTest.from_string(f"from pathlib import Path\nimport ui_intelligence as ui\nui.render_intelligence(Path({str(self.root)!r}))").run()
            app.text_area(key="intelligence_question").set_value("Search").run()
            app.button(key="intelligence_local_search").click().run()
            app.checkbox(key="intelligence_material_0").check().run()
            app.checkbox(key="intelligence_material_0").uncheck().run()
            app.text_area(key="intelligence_question").set_value("New search")
            app.checkbox(key="intelligence_material_1").check()
            app.run()
            self.assertFalse(app.exception, app.exception)
            self.assertNotIn("intelligence_search_results", app.session_state)
            app.button(key="intelligence_local_search").click().run()
            self.assertFalse(app.checkbox(key="intelligence_material_0").value)
            self.assertFalse(app.checkbox(key="intelligence_material_1").value)
            app.checkbox(key="intelligence_material_0").check()
            app.checkbox(key="intelligence_material_1").check().run()
            self.assertEqual(app.session_state["intelligence_selected_materials"], {"0", "1"})
            app.selectbox(key="intelligence_top_k").set_value(3)
            app.checkbox(key="intelligence_material_0").uncheck().run()
            self.assertFalse(app.exception, app.exception)
            app.button(key="intelligence_local_search").click().run()
            self.assertTrue(all(not checkbox.value for checkbox in material_boxes(app)))
            model.assert_not_called()

    def test_ai_question_edit_preserves_selection_and_only_ai_field_is_submitted(self):
        rules = [{"kind": "regulation", "source": f"Policy{n}", "text": f"Original {n}"} for n in range(2)]
        def fake_answer(question, evidence, language, *, before_llm):
            before_llm()
            return {"answer": "Synthetic answer", "citations": []}, []
        with patch("ui_access.current_role", return_value="full"), patch.object(ui, "retrieve_regulations", return_value=rules) as rag, patch.object(ui, "answer", side_effect=fake_answer) as model:
            app = AppTest.from_string(f"from pathlib import Path\nimport ui_intelligence as ui\nui.render_intelligence(Path({str(self.root)!r}))").run()
            app.text_area(key="intelligence_question").set_value("Find schedule rules").run()
            app.button(key="intelligence_local_search").click().run()
            self.assertEqual(app.text_area(key="intelligence_ai_question").value, "")
            app.checkbox(key="intelligence_material_0").check()
            app.checkbox(key="intelligence_material_1").check().run()
            cached = app.session_state["intelligence_search_results"]
            app.text_area(key="intelligence_ai_question").set_value("Who must approve the schedule?").run()
            self.assertEqual(app.session_state["intelligence_search_results"], cached)
            self.assertEqual(app.session_state["intelligence_selected_materials"], {"0", "1"})
            self.assertTrue(all(checkbox.value for checkbox in material_boxes(app)))
            app.button(key="intelligence_answer").click().run()
            self.assertFalse(app.exception, app.exception)
            self.assertEqual(model.call_args.args[0], "Who must approve the schedule?")
            self.assertEqual(model.call_args.args[1], rules)
            self.assertEqual(app.session_state["intelligence_chat"][0]["question"], "Who must approve the schedule?")
            app.text_area(key="intelligence_ai_question").set_value("Another AI question").run()
            self.assertNotIn("intelligence_active_answer", app.session_state)
            self.assertEqual(app.session_state["intelligence_search_results"], cached)
            app.button(key="intelligence_local_search").click().run()
            self.assertFalse(app.exception)
            rag.assert_called_once()
            model.assert_called_once()


class IntelligenceNavigationTest(unittest.TestCase):
    def setUp(self):
        from test_agent_settings import AgentSettingsInterfaceTest
        AgentSettingsInterfaceTest.setUp(self)

    def test_separate_fields_and_localized_titles_survive_navigation(self):
        rules = [{"kind": "regulation", "source": f"Policy{n}", "text": f"Original {n}"} for n in range(2)]
        with patch.object(ui, "retrieve_regulations", return_value=rules) as rag:
            app = AppTest.from_string("import streamlit_app as ui\nui.main()").run(timeout=20)
            app.radio(key="main_section").set_value("Project Intelligence").run()
            self.assertEqual(app.radio(key="main_section").options[2], "Проектная аналитика")
            self.assertIn("Проектная аналитика", [h.value for h in app.header])
            app.text_area(key="intelligence_question").set_value("Search rules").run()
            app.button(key="intelligence_local_search").click().run()
            app.checkbox(key="intelligence_material_0").check()
            app.checkbox(key="intelligence_material_1").check().run()
            app.text_area(key="intelligence_ai_question").set_value("Discuss selected rules").run()
            for locale in ("EN", "RU"):
                app.selectbox(key="ui_language").set_value(locale).run()
                title = "Project Intelligence" if locale == "EN" else "Проектная аналитика"
                self.assertEqual(app.radio(key="main_section").value, "Project Intelligence")
                self.assertEqual(app.radio(key="main_section").options[2], title)
                self.assertIn(title, [h.value for h in app.header])
                for section in ("Агент", "Дополнительно", "Project Intelligence"):
                    app.radio(key="main_section").set_value(section).run(timeout=20)
                self.assertFalse(app.exception, app.exception)
                self.assertEqual(app.text_area(key="intelligence_question").value, "Search rules")
                self.assertEqual(app.text_area(key="intelligence_ai_question").value, "Discuss selected rules")
                self.assertTrue(all(c.value for c in material_boxes(app)))
            rag.assert_called_once()
            self.api.assert_not_called()

    def test_navigation_preserves_sources_draft_history_answers_and_counter(self):
        def fake_answer(question, evidence, language, *, before_llm):
            before_llm()
            return {"answer": "Saved AI answer", "citations": []}, []
        with patch.object(ui, "retrieve_regulations", return_value=[{"source": "s", "text": "t", "kind": "regulation"}]), patch.object(ui, "answer", side_effect=fake_answer) as model:
            app = AppTest.from_string("import streamlit_app as ui\nui.main()").run(timeout=20)
            app.radio(key="main_section").set_value("Project Intelligence").run()
            app.text_area(key="intelligence_question").set_value("First question").run()
            app.button(key="intelligence_local_search").click().run()
            app.checkbox(key="intelligence_material_0").check().run()
            for section in ("Агент", "Дополнительно", "Project Intelligence"):
                app.radio(key="main_section").set_value(section).run(timeout=20)
            self.assertFalse(app.exception)
            self.assertTrue(app.checkbox(key="intelligence_material_0").value)
            app.text_area(key="intelligence_ai_question").set_value(app.text_area(key="intelligence_question").value).run()
            app.button(key="intelligence_answer").click().run()
            app.selectbox(key="intelligence_scope").set_value("archive").run()
            app.text_area(key="intelligence_question").set_value("Unsent draft").run()
            for section in ("Агент", "Дополнительно", "Project Intelligence"):
                app.radio(key="main_section").set_value(section).run(timeout=20)
                self.assertFalse(app.exception, app.exception)
            self.assertEqual(app.selectbox(key="intelligence_scope").value, "archive")
            self.assertEqual(app.text_area(key="intelligence_question").value, "Unsent draft")
            self.assertEqual(app.session_state["intelligence_requests"], 1)
            self.assertEqual(app.session_state["intelligence_chat"][0]["result"]["answer"], "Saved AI answer")
            self.assertEqual(app.button(key="intelligence_recent_0").help, "First question")
            app.button(key="intelligence_recent_0").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.text_area(key="intelligence_question").value, "First question")
            app.selectbox(key="ui_language").set_value("EN").run()
            self.assertFalse(app.exception)
            self.assertEqual(app.text_area(key="intelligence_question").value, "First question")
            app.button(key="intelligence_local_search").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state["intelligence_requests"], 1)
            cached = app.session_state["intelligence_search_results"]
            for section in ("Агент", "Дополнительно", "Project Intelligence"):
                app.radio(key="main_section").set_value(section).run(timeout=20)
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state["intelligence_search_results"], cached)
            model.assert_called_once()
            self.api.assert_not_called()
