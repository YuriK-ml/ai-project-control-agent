import importlib.util
import os
import unittest
from contextlib import ExitStack
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.agent.model import ProjectAnalysis
from src.canonical.model import ProjectSchedule, ScheduleItem
from src.workflows.schedule_actuality import check_schedule_actuality


class AnalysisRequestInterfaceTest(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.st = MagicMock()
        self.st.session_state = {}
        spec = importlib.util.spec_from_file_location(
            "request_ui_test", Path(__file__).resolve().parents[1] / "streamlit_app.py"
        )
        self.ui = importlib.util.module_from_spec(spec)
        with patch.dict("sys.modules", {"streamlit": self.st}):
            spec.loader.exec_module(self.ui)
        self.schedules = [
            ProjectSchedule(
                f"v{n}", f"Project {n}", [ScheduleItem(
                    id="same", code="10", name="Synthetic work", type="work",
                    parent_id=None, level=0, start=None,
                    finish=datetime(2026, 11, 12, tzinfo=timezone.utc),
                    progress=50, status="in_progress", predecessors=None, successors=None,
                )], [],
            )
            for n in (1, 2, 3)
        ]
        self.keys = ["schedule_01", "schedule_02", "schedule_03"]
        self.day = date(2026, 11, 14)
        self.request = ""
        self.rag = False
        self.terminal = True
        self.st.columns.return_value = [MagicMock(), MagicMock()]
        self.stack.enter_context(patch.dict(os.environ, {"OPENAI_API_KEY": "test"}))
        self.stack.enter_context(patch.object(self.ui, "load_dotenv"))
        self.stack.enter_context(patch.object(self.ui, "render_knowledge_base"))
        self.stack.enter_context(patch.object(Path, "is_dir", return_value=True))
        self.stack.enter_context(patch.object(self.ui, "load_schedule_names", return_value={
            f"schedule_0{n}": f"Project {n}" for n in (1, 2, 3)
        }))
        self.load = self.stack.enter_context(patch.object(
            self.ui, "load_project_schedule", side_effect=lambda p: self.schedules[int(p.name[-1]) - 1]
        ))
        self.check = self.stack.enter_context(patch.object(
            self.ui, "check_schedule_actuality", wraps=check_schedule_actuality
        ))
        self.analyze = self.stack.enter_context(patch.object(
            self.ui, "analyze_project", return_value=ProjectAnalysis([], [{
                "references": [{"version_id": "v1", "item_id": "same", "code": "10"}],
                "conclusion": "MANUAL REPORT",
            }], [], [])
        ))
        self.agent_result = {
            "run_id": "test-run", "schedule_count": 3, "finding_count": 3, "llm_calls": 1,
            "technical_events": [], "semantic_events": [
                {"step": 0, "event": "task_started", "description": "Начат контроль."},
                {"step": 1, "event": "management_conclusion", "description": "DUPLICATE REPORT"},
            ],
            "management_result": {"projects": [{"version_id": "v1", "name": "Project 1"}],
                                  "summary": "AGENT REPORT", "issues": []},
            "final_answer": "AGENT REPORT", "status": "completed",
        }
        self.runner = self.stack.enter_context(patch.object(
            self.ui, "run_agent", return_value=self.agent_result
        ))
        self.letters = self.stack.enter_context(patch.object(self.ui, "generate_letters", return_value=[{
            "version_id": "v1", "subject": "Test", "body": "Добрый день!",
        }]))
        self.retrieve = self.stack.enter_context(patch("src.rag.search.search", return_value=[{
            "source": "Synthetic.docx", "text": "Synthetic regulation",
        }]))
        self.stack.enter_context(patch("src.rag.index.VectorIndex"))
        self.api = self.stack.enter_context(patch("openai.OpenAI"))

    def render(self, action=None):
        self.st.reset_mock()
        self.st.multiselect.return_value = self.keys
        self.st.date_input.return_value = self.day
        self.st.text_area.return_value = self.request
        self.st.checkbox.side_effect = (
            lambda label, **kwargs: self.rag if label.startswith("Использовать") else self.terminal
        )
        self.st.button.side_effect = lambda label, **kwargs: label == action
        self.ui.main()
        self.api.assert_not_called()

    def test_shared_request_keeps_all_checks_and_displays_only_active_result(self):
        self.request = "Проанализируй только Project 1"
        self.render("Провести анализ")
        self.assertEqual(self.load.call_count, 3)
        self.assertEqual(self.check.call_count, 3)
        args = self.analyze.call_args
        self.assertEqual(len(args.args[0]), 3)
        self.assertEqual(args.kwargs["analysis_request"], self.request)
        self.assertNotIn("terminal_output", args.kwargs)
        self.retrieve.assert_not_called()
        manual = self.st.session_state["project_analysis"]
        self.render("Подготовить письма")
        drafts = self.st.session_state["project_letters"]
        self.render("Агентный контроль (экспериментальный)")
        self.assertEqual(self.load.call_count, 6)
        self.assertEqual(self.check.call_count, 6)
        self.runner.assert_called_once()
        self.assertEqual(self.runner.call_args.kwargs, {
            "terminal_output": True, "analysis_request": self.request,
        })
        self.assertIs(self.st.session_state["project_analysis"], manual)
        self.assertIs(self.st.session_state["project_letters"], drafts)
        self.assertEqual(self.st.session_state["active_mode"], "agent")
        self.st.markdown.assert_called_once_with(self.agent_result["management_result"]["summary"])
        self.st.expander.assert_called_once_with("Ход работы агента", expanded=False)
        texts = [c.args[0] for c in self.st.text.call_args_list]
        self.assertNotIn("DUPLICATE REPORT", texts)
        self.assertNotIn("MANUAL REPORT", texts)
        self.assertNotIn("Подготовить письма", [c.args[0] for c in self.st.button.call_args_list])
        self.st.code.assert_not_called()
        agent = self.st.session_state["agent_run"]
        self.render("Провести анализ")
        self.assertIs(self.st.session_state["agent_run"], agent)
        self.assertEqual(self.st.session_state["active_mode"], "manual")
        self.st.markdown.assert_not_called()
        self.assertIn("MANUAL REPORT", [c.args[0] for c in self.st.text.call_args_list])

    def test_manual_rag_query_includes_request_only_when_given(self):
        self.rag = True
        self.render("Провести анализ")
        base_query = self.retrieve.call_args.args[1]
        self.request = "Требования к согласованию изменений сроков"
        self.render()
        self.assertEqual(self.analyze.call_count, 1)
        self.assertNotIn("project_analysis", self.st.session_state)
        self.render("Провести анализ")
        query = self.retrieve.call_args.args[1]
        self.assertEqual(query, base_query + " Задача пользователя: " + self.request)
        self.assertEqual(self.retrieve.call_args.kwargs, {"top_k": 3})
        self.assertIn("Synthetic regulation", self.analyze.call_args.kwargs["normative_context"])
        self.render("Агентный контроль (экспериментальный)")
        self.assertEqual(self.retrieve.call_count, 2)

    def test_input_changes_invalidate_results_without_running_models(self):
        for changed in ("request", "day", "keys"):
            with self.subTest(changed=changed):
                self.st.session_state.clear()
                self.request = ""
                self.day = date(2026, 11, 14)
                self.keys = ["schedule_01", "schedule_02", "schedule_03"]
                self.render("Провести анализ")
                self.render("Подготовить письма")
                self.render("Агентный контроль (экспериментальный)")
                counts = (self.analyze.call_count, self.runner.call_count, self.load.call_count)
                setattr(self, changed, {
                    "request": "Новый фокус",
                    "day": date(2026, 11, 15),
                    "keys": ["schedule_01"],
                }[changed])
                self.render()
                for key in ("project_analysis", "project_letters", "agent_run"):
                    self.assertNotIn(key, self.st.session_state)
                self.assertEqual(counts, (
                    self.analyze.call_count, self.runner.call_count, self.load.call_count
                ))
                self.st.markdown.assert_not_called()
                self.st.code.assert_not_called()

    def test_mode_specific_options_and_two_columns_do_not_invalidate_other_result(self):
        self.render()
        self.st.columns.assert_called_once_with(2)
        self.st.text_area.assert_called_once()
        self.assertEqual(self.st.text_area.call_args.kwargs["max_chars"], 2000)
        self.st.checkbox.assert_any_call("Использовать RAG (корпоративные регламенты)", value=False)
        self.st.checkbox.assert_any_call("Выводить трассу в терминал", value=True)
        self.render("Провести анализ")
        manual = self.st.session_state["project_analysis"]
        self.terminal = False
        self.render()
        self.assertIs(self.st.session_state["project_analysis"], manual)
        self.assertEqual(self.analyze.call_count, 1)
        self.render("Агентный контроль (экспериментальный)")
        agent = self.st.session_state["agent_run"]
        self.rag = True
        self.render()
        self.assertIs(self.st.session_state["agent_run"], agent)
        self.assertNotIn("project_analysis", self.st.session_state)
        self.runner.assert_called_once()
        self.retrieve.assert_not_called()

    def test_agent_structured_display_sorts_priorities_and_preserves_all_model_text(self):
        management = self.agent_result["management_result"]
        management["projects"] = [{"version_id": s.version_id, "name": s.name} for s in self.schedules]
        management["issues"] = [{
            "title": f"Issue {priority}",
            "references": [{"version_id": "v1", "item_id": "same", "code": "10"},
                           {"version_id": "v2", "item_id": None, "code": None}],
            "facts": [f"Fact {priority}"], "management_assessment": f"Assessment {priority}",
            "priority": priority, "priority_reason": f"Reason {priority}",
            "uncertainty": f"Uncertainty {priority}", "recommended_action": f"Action {priority}",
            "normative_sources": [{"source": "Synthetic.docx", "clause": "7"}],
        } for priority in ("low", "high", "medium")]
        self.agent_result.update(rag_calls=2, token_usage={"total_tokens": 123})
        self.agent_result["final_answer"] = "COMPATIBILITY REPORT MUST NOT BE SHOWN"
        self.agent_result["semantic_events"].append({
            "step": 1, "event": "issue_identified", "title": "Issue high", "priority": "high",
            "references": management["issues"][1]["references"], "recommended_action": "Action high",
        })
        self.render("Агентный контроль (экспериментальный)")
        headings = [c.args[0] for c in self.st.subheader.call_args_list if c.args[0].startswith("Issue")]
        self.assertEqual(headings, ["Issue high", "Issue medium", "Issue low"])
        texts = [c.args[0] for c in self.st.markdown.call_args_list]
        self.assertEqual(texts[0], management["summary"])
        self.assertNotIn(self.agent_result["final_answer"], texts)
        for issue in management["issues"]:
            for field in ("management_assessment", "priority_reason", "uncertainty", "recommended_action"):
                self.assertEqual(texts.count(issue[field]), 1)
            self.assertEqual(texts.count(issue["facts"][0]), 1)
        self.assertEqual([i["priority"] for i in management["issues"]], ["low", "high", "medium"])
        self.st.caption.assert_any_call("Project 1 — работы 10")
        self.st.caption.assert_any_call("Project 2")
        self.st.caption.assert_any_call("Synthetic.docx — пункт 7")
        self.st.expander.assert_called_once_with("Ход работы агента", expanded=False)
        stats = next(c.args[0] for c in self.st.text.call_args_list if "Обращений к LLM" in c.args[0])
        self.assertIn("Обращений к RAG: 2", stats)
        self.assertIn("Токенов: 123", stats)
        self.analyze.assert_not_called()
        self.letters.assert_not_called()
        self.retrieve.assert_not_called()

    def test_agent_summary_uses_names_and_journal_headings_are_inside_existing_expander(self):
        management = self.agent_result["management_result"]
        management["summary"] = "Проверить v1; unknown-version без изменений."
        in_expander = False
        headings = []

        def enter():
            nonlocal in_expander
            in_expander = True

        def leave(*args):
            nonlocal in_expander
            in_expander = False

        def heading(text):
            if text in ("Технический журнал", "Смысловой журнал"):
                self.assertTrue(in_expander)
                headings.append(text)

        block = self.st.expander.return_value
        block.__enter__.side_effect = enter
        block.__exit__.side_effect = leave
        self.st.subheader.side_effect = heading
        self.render("Агентный контроль (экспериментальный)")
        self.st.markdown.assert_called_once_with("Проверить Project 1; unknown-version без изменений.")
        self.assertEqual(management["summary"], "Проверить v1; unknown-version без изменений.")
        self.assertEqual(headings, ["Технический журнал", "Смысловой журнал"])
        self.st.expander.assert_called_once_with("Ход работы агента", expanded=False)
        self.analyze.assert_not_called()
        self.letters.assert_not_called()
