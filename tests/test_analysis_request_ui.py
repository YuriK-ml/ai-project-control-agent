import importlib.util
import json
import os
import unittest
from contextlib import ExitStack
from copy import deepcopy
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.agent.result import validate_result
from src.agent.trace import new_run
from src.workflows.schedule_actuality import check_schedule_actuality
from report_helpers import schedules, report, issue


class AnalysisRequestInterfaceTest(unittest.TestCase):
    def setUp(self):
        self.stack=ExitStack();self.addCleanup(self.stack.close)
        self.st=MagicMock();self.st.session_state={}
        spec=importlib.util.spec_from_file_location("unified_ui",Path(__file__).resolve().parents[1]/"streamlit_app.py")
        self.ui=importlib.util.module_from_spec(spec)
        with patch.dict("sys.modules",{"streamlit":self.st}):spec.loader.exec_module(self.ui)
        self.schedules=schedules();self.day=date(2026,11,14)
        self.keys=["schedule_01","schedule_02","schedule_03"]
        self.request="";self.rag=True;self.terminal=False
        self.st.columns.return_value=[MagicMock(),MagicMock()]
        for name in ("load_dotenv","render_knowledge_base"):
            self.stack.enter_context(patch.object(self.ui,name))
        self.stack.enter_context(patch.object(Path,"is_dir",return_value=True))
        self.stack.enter_context(patch.object(self.ui,"load_schedule_names",return_value={k:s.name for k,s in zip(self.keys,self.schedules)}))
        self.load=self.stack.enter_context(patch("src.agent.preparation.load_project_schedule",side_effect=lambda p:self.schedules[int(p.name[-1])-1]))
        self.check=self.stack.enter_context(patch("src.agent.preparation.check_schedule_actuality",wraps=check_schedule_actuality))
        self.manual_run=self.make_run("manual");self.agent_run=self.make_run("agent")
        self.analyze=self.stack.enter_context(patch.object(self.ui,"analyze_project",return_value=self.manual_run))
        self.agent=self.stack.enter_context(patch.object(self.ui,"run_agent",return_value=self.agent_run))
        self.letter_sets={}
        self.saved_letters=self.stack.enter_context(patch.object(self.ui,"load_letters",side_effect=lambda r:self.letter_sets.get(r["run_id"])))
        def generate(run):
            value={"run_id":run["run_id"],"prepared_at":"2026-12-05T00:00:00+00:00","letters":[
                {"version_id":"v1","name":"Project 1","subject":"Уточнение","body":"Добрый день!"}]}
            self.letter_sets[run["run_id"]]=value
            return value
        self.letters=self.stack.enter_context(patch.object(self.ui,"generate_letters",side_effect=generate))
        self.mail_ui=self.stack.enter_context(patch.object(self.ui,"render_letter_actions"))
        self.api=self.stack.enter_context(patch("openai.OpenAI"))
        self.search=self.stack.enter_context(patch("src.rag.search.search"))

    def make_run(self,mode):
        run=new_run(mode,self.schedules,{},self.day,"test-model")
        run["management_result"]=validate_result(json.dumps(report(issues=[issue()])),self.schedules,[])
        run["status"]="completed"
        return run

    def render(self,action=None):
        self.st.reset_mock()
        self.mail_ui.reset_mock()
        self.st.multiselect.return_value=self.keys
        self.st.date_input.return_value=self.day
        self.st.text_area.return_value=self.request
        self.st.checkbox.side_effect=lambda label,**kw:self.rag if label.startswith("Использовать") else self.terminal
        self.st.button.side_effect=lambda label,**kw:label==action
        self.ui.main()
        self.api.assert_not_called();self.search.assert_not_called()

    def test_one_and_three_selected_schedules_checks_and_request_are_passed(self):
        for count in (1,3):
            self.keys=["schedule_01","schedule_02","schedule_03"][:count]
            self.request="Проверить только Project 1"
            self.render("Провести анализ")
            self.assertEqual(len(self.analyze.call_args.args[0]),count)
            self.assertEqual(self.analyze.call_args.kwargs,{"use_rag":True,"analysis_request":self.request})
            self.st.dataframe.assert_not_called()
            self.st.expander.assert_not_called()
            self.st.checkbox.assert_any_call("Использовать RAG (корпоративные регламенты)",value=True)
        self.assertEqual(self.check.call_count,4)

    def test_both_modes_use_same_renderer_and_have_independent_saved_letters(self):
        with patch.object(self.ui,"render_management_result") as display:
            self.render("Провести анализ")
            display.assert_called_with(self.manual_run["management_result"])
            manual=self.st.session_state["project_analysis"]
            self.render("Подготовить письма")
            self.letters.assert_called_once_with(self.manual_run)
            self.render("Агентный контроль (экспериментальный)")
            display.assert_called_with(self.agent_run["management_result"])
            self.assertIs(self.st.session_state["project_analysis"],manual)
            self.assertIn("Подготовить письма",[c.args[0] for c in self.st.button.call_args_list])
            self.render("Подготовить письма")
            self.letters.assert_called_with(self.agent_run)
            self.assertEqual(len(self.letter_sets),2)
            self.agent.assert_called_once()
            self.assertEqual(self.agent.call_args.kwargs,{"terminal_output":False,"analysis_request":""})

    def test_letter_reruns_reuse_saved_set_without_reanalysis_or_regeneration(self):
        self.render("Провести анализ")
        manual=self.st.session_state["project_analysis"]
        self.render("Подготовить письма")
        for action in (None,"Подготовить письма",None):
            self.render(action)
            self.assertNotIn("Подготовить письма",[c.args[0] for c in self.st.button.call_args_list])
            self.mail_ui.assert_called_once_with(self.manual_run,self.letter_sets[self.manual_run["run_id"]])
        self.analyze.assert_called_once();self.assertEqual(self.load.call_count,3)
        self.letters.assert_called_once_with(self.manual_run)
        self.letter_sets.clear()
        self.letters.side_effect=RuntimeError("offline")
        self.render("Подготовить письма")
        self.assertIs(self.st.session_state["project_analysis"],manual)
        self.assertIn("Результаты анализа сохранены",self.st.error.call_args.args[0])

    def test_input_changes_invalidate_results_and_drafts_without_model_calls(self):
        for field in ("request","day","keys"):
            self.st.session_state.clear();self.keys=["schedule_01","schedule_02","schedule_03"];self.day=date(2026,11,14);self.request=""
            self.render("Провести анализ");self.render("Подготовить письма");self.render("Агентный контроль (экспериментальный)")
            counts=(self.analyze.call_count,self.agent.call_count,self.load.call_count)
            setattr(self,field,{"request":"Новый фокус","day":date(2026,11,15),"keys":["schedule_01"]}[field])
            self.render()
            for key in ("project_analysis","agent_run","project_letters"):self.assertNotIn(key,self.st.session_state)
            self.assertEqual(counts,(self.analyze.call_count,self.agent.call_count,self.load.call_count))

    def test_empty_selection_and_failed_save_do_not_display_report(self):
        self.keys=[];self.render("Провести анализ")
        self.analyze.assert_not_called();self.load.assert_not_called()
        self.keys=["schedule_01"];self.analyze.side_effect=OSError("Cannot save")
        self.render("Провести анализ")
        self.assertNotIn("project_analysis",self.st.session_state)
        self.st.markdown.assert_not_called()
        self.st.error.assert_called_once()

    def test_renderer_preserves_text_groups_projects_sorts_issues_and_hides_diagnostics(self):
        value=self.manual_run["management_result"]
        value["summary"]="Проверить v1 и unknown-version"
        value["overall_actions"]=["Общая проверка полноты данных"]
        p=value["projects"][0]
        low=deepcopy(p["issues"][0]);low.update(title="Low",priority="low")
        high=deepcopy(low);high.update(title="High",priority="high")
        p["issues"]=[low,high]
        self.render("Провести анализ")
        self.st.markdown.assert_any_call("Проверить Project 1 и unknown-version")
        headings=[c.args[0] for c in self.st.subheader.call_args_list]
        self.assertLess(headings.index("High"),headings.index("Low"))
        for project in value["projects"]:self.assertIn(project["name"],headings)
        self.assertEqual([i["priority"] for i in p["issues"]],["low","high"])
        self.st.dataframe.assert_not_called();self.st.expander.assert_not_called()
        self.assertEqual(value["summary"],"Проверить v1 и unknown-version")

    def test_mode_specific_options_do_not_discard_other_mode_result(self):
        self.render("Провести анализ");manual=self.st.session_state["project_analysis"]
        self.terminal=True;self.render();self.assertIs(self.st.session_state["project_analysis"],manual)
        self.render("Агентный контроль (экспериментальный)");agent=self.st.session_state["agent_run"]
        self.rag=False;self.render();self.assertIs(self.st.session_state["agent_run"],agent)
        self.assertNotIn("project_analysis",self.st.session_state)

    def test_header_parameters_are_shared_exact_and_legacy_values_are_not_guessed(self):
        run=self.manual_run
        run.update(analysis_request="  Проверить сроки\nбез догадок  ",rag_mode="enabled")
        self.render("Провести анализ")
        self.st.text.assert_any_call("Задача анализа: " + run["analysis_request"])
        self.st.text.assert_any_call("Режим RAG: Включён")
        self.st.text.assert_any_call("Режим: Ручной")
        self.st.text.assert_any_call("Графики: Project 1; Project 2; Project 3")
        self.st.text.assert_any_call("Дата анализа: " + run["analysis_date"])
        del run["analysis_request"];del run["rag_mode"]
        self.st.reset_mock();self.ui.render_analysis_run(run)
        self.st.text.assert_any_call("Задача анализа не сохранена.")
        self.st.text.assert_any_call("Режим RAG: Не сохранён")
        self.assertNotIn("analysis_request",run)
        run["analysis_request"]=""
        self.st.reset_mock();self.ui.render_analysis_run(run)
        self.st.text.assert_any_call("Стандартный анализ")

    def test_user_text_is_passed_without_trimming_and_corrupt_letters_do_not_start_api(self):
        self.request="  Проверить сроки\n  "
        self.render("Провести анализ")
        self.assertEqual(self.analyze.call_args.kwargs["analysis_request"],self.request)
        self.saved_letters.side_effect=RuntimeError("Invalid draft set")
        self.render("Подготовить письма")
        self.st.error.assert_called_once()
        self.letters.assert_not_called()
