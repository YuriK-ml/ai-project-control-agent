import importlib.util
import json
import os
import tempfile
import unittest
from copy import deepcopy
from dataclasses import asdict
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
from types import SimpleNamespace

from src.agent.result import validate_result
from src.agent.trace import new_run, save_run, load_run, list_runs
from src.agent.analyzer import analyze_project
from src.agent.runner import run_agent
from src.workflows.schedule_actuality import check_schedule_actuality
from report_helpers import schedules, report, issue


class AnalysisArchiveTest(unittest.TestCase):
    def setUp(self):
        role = patch("ui_access.current_role", return_value="full")
        role.start()
        self.addCleanup(role.stop)
        temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup)
        self.directory=Path(temporary.name);self.schedules=schedules();self.day=date(2026,11,14)
        self.findings={s.version_id:check_schedule_actuality(s.items,self.day) for s in self.schedules}

    def run_record(self,mode="manual"):
        run=new_run(mode,self.schedules,self.findings,self.day,"test-model")
        run["management_result"]=validate_result(json.dumps(report(issues=[issue()])),self.schedules,[])
        run["status"]="completed"
        return run

    def test_roundtrip_exact_findings_timestamps_and_no_duplicate_answer(self):
        for mode in ("manual","agent"):
            value=save_run(self.run_record(mode),self.directory)
            path=self.directory/(value["run_id"]+".json")
            self.assertEqual(load_run(path),value)
            expected=json.loads(json.dumps({v:[asdict(f) for f in fs] for v,fs in self.findings.items()},default=lambda v:v.isoformat()))
            self.assertEqual(value["control_findings"],expected)
            self.assertNotIn("final_answer",value)
            self.assertNotIn('"schedule":',path.read_text(encoding="utf-8"))
            for k in ("started_at","finished_at"):
                self.assertEqual(datetime.fromisoformat(value[k]).utcoffset().total_seconds(),0)
            self.assertEqual(value["analysis_date"],"2026-11-14")
            self.assertGreaterEqual(value["metrics"]["duration_seconds"],0)
            self.assertIn("embedding tokens are not included",value["metrics"]["token_scope"])
        self.assertEqual(len(list(self.directory.glob("*.json"))),2)

    def test_atomic_failure_does_not_leave_partial_json(self):
        with patch.object(Path,"replace",side_effect=OSError("Cannot replace")):
            with self.assertRaises(OSError):save_run(self.run_record(),self.directory)
        self.assertEqual(list(self.directory.glob("*.json")),[])
        self.assertEqual(list(self.directory.glob("*.tmp")),[])

    def test_corrupt_files_are_isolated_and_valid_runs_newest_first(self):
        older=self.run_record();older["started_at"]="2026-11-14T00:00:00+00:00"
        older=save_run(older,self.directory)
        newer=save_run(self.run_record("agent"),self.directory)
        (self.directory/"broken.json").write_text("{broken",encoding="utf-8")
        (self.directory/"old-format.json").write_text(json.dumps({"summary":"old","issues":[]}),encoding="utf-8")
        runs,errors=list_runs(self.directory)
        self.assertEqual([r["run_id"] for r in runs],[newer["run_id"],older["run_id"]])
        self.assertEqual(set(errors),{"broken.json","old-format.json"})

    def test_invalid_archive_shapes_references_metrics_and_timestamps_are_rejected(self):
        valid=save_run(self.run_record(),self.directory)
        path=self.directory/(valid["run_id"]+".json")
        invalid=[]
        for field,value in (("mode","other"),("finished_at","2026-01-01T10:00:00+03:00"),
                            ("management_result",None),("control_findings",{}),("metrics",{})):
            bad=deepcopy(valid);bad[field]=value;invalid.append(bad)
        bad=deepcopy(valid);bad["management_result"]["projects"][0]["issues"][0]["references"][0]["version_id"]="v2";invalid.append(bad)
        bad=deepcopy(valid);bad["management_result"]["projects"][0].pop("assessed_at");invalid.append(bad)
        bad=deepcopy(valid);bad["management_result"]["projects"][0]["issues"][0]["priority"]="urgent";invalid.append(bad)
        for value in invalid:
            with self.subTest(value=value):
                path.write_text(json.dumps(value),encoding="utf-8")
                with self.assertRaises(ValueError):load_run(path)

    def test_failed_run_is_listed_without_manufactured_result(self):
        value=self.run_record();value.update(status="failed",management_result=None)
        value=save_run(value,self.directory)
        self.assertEqual(load_run(self.directory/(value["run_id"]+".json"))["status"],"failed")

    def test_archive_works_without_source_files_key_or_calls_and_offers_explicit_letters(self):
        value=save_run(self.run_record(),self.directory)
        st=MagicMock();st.session_state={}
        spec=importlib.util.spec_from_file_location("archive_ui",Path(__file__).resolve().parents[1]/"streamlit_app.py")
        ui=importlib.util.module_from_spec(spec)
        with patch.dict("sys.modules",{"streamlit":st}):spec.loader.exec_module(ui)
        st.radio.return_value="Дополнительно";st.tabs.return_value=[MagicMock(),MagicMock(),MagicMock()];st.selectbox.return_value=value["run_id"];st.button.return_value=False
        st.columns.return_value=[MagicMock(),MagicMock()]
        with patch.dict(os.environ,{},clear=True),patch.object(ui,"load_dotenv"),patch.object(
            ui,"load_schedule_names") as names,patch("src.agent.preparation.load_project_schedule") as load,patch.object(
            ui,"render_knowledge_base") as kb,patch.object(ui,"render_project_schedules"),patch("src.agent.analyzer.analyze_project") as analyze,patch(
            "src.agent.scheduler.run_agent") as agent,patch.object(ui,"load_letters",return_value=None),patch.object(ui,"generate_letters") as letters,patch(
            "openai.OpenAI") as api,patch("src.rag.search.search") as search,patch.object(
            ui,"list_runs",side_effect=lambda p:list_runs(self.directory)) as listing,patch.object(
            ui,"__file__",str(self.directory/"streamlit_app.py")):
            ui.main()
        for unused in (names,load,analyze,agent,letters,api,search):unused.assert_not_called()
        st.markdown.assert_any_call(value["management_result"]["summary"])
        st.button.assert_any_call("Подготовить письма",key="letters_"+value["run_id"],disabled=False);st.dataframe.assert_not_called()
        self.assertEqual(listing.call_args.args[0].name,"analysis_runs")
        label=st.selectbox.call_args.kwargs["format_func"](value["run_id"])
        self.assertIn("Архивный анализ",label)
        self.assertNotIn("Project 1",label)

    def test_empty_archive_and_bad_file_warning_do_not_crash_ui(self):
        st=MagicMock();st.session_state={}
        spec=importlib.util.spec_from_file_location("empty_archive_ui",Path(__file__).resolve().parents[1]/"streamlit_app.py")
        ui=importlib.util.module_from_spec(spec)
        with patch.dict("sys.modules",{"streamlit":st}):spec.loader.exec_module(ui)
        (self.directory/"bad.json").write_text("bad",encoding="utf-8")
        ui.render_archive(self.directory)
        st.warning.assert_called_once();st.info.assert_called_once();st.selectbox.assert_not_called()

    def test_default_directory_is_shared_and_legacy_files_are_untouched(self):
        root = self.directory / "project"
        prompts = root / "src/agent/prompts"
        prompts.mkdir(parents=True)
        for name in ("agent_control.txt", "project_analysis.txt"):
            prompts.joinpath(name).write_text("Synthetic test instructions", encoding="utf-8")
        legacy = root / "data/agent_runs/old.json"
        legacy.parent.mkdir(parents=True)
        legacy.write_text("Legacy file must remain untouched", encoding="utf-8")
        response = SimpleNamespace(status="completed", output=[], output_text=json.dumps(report()), usage=None)
        with patch.dict(os.environ, {"OPENAI_API_KEY": "synthetic-test"}), patch("openai.OpenAI") as factory:
            factory.return_value.__enter__.return_value.responses.create.return_value = response
            with patch("src.agent.analyzer.__file__", str(root / "src/agent/analyzer.py")):
                manual = analyze_project(self.schedules, self.findings, self.day)
            with patch("src.agent.runner.__file__", str(root / "src/agent/runner.py")):
                agent = run_agent(self.schedules, self.findings, self.day, terminal_output=False)
        runs, errors = list_runs(root / "data/analysis_runs")
        self.assertEqual(errors, [])
        self.assertEqual({r["run_id"] for r in runs}, {manual["run_id"], agent["run_id"]})
        self.assertEqual(legacy.read_text(encoding="utf-8"), "Legacy file must remain untouched")
        self.assertIsNone(manual["metrics"]["total_tokens"])

    def test_missing_manual_key_saves_failed_run_without_api(self):
        with patch.dict(os.environ, {}, clear=True), patch("openai.OpenAI") as api:
            with self.assertRaises(RuntimeError):
                analyze_project(self.schedules, self.findings, self.day, trace_directory=self.directory)
        api.assert_not_called()
        runs, errors = list_runs(self.directory)
        self.assertEqual(errors, [])
        self.assertEqual(runs[0]["status"], "failed")
        self.assertEqual(runs[0]["metrics"]["llm_calls"], 0)
        self.assertIsNone(runs[0]["management_result"])

    def test_older_reports_without_parameters_remain_readable_and_unchanged(self):
        value=self.run_record()
        value.pop("analysis_request");value.pop("rag_mode")
        for project in value["projects"]:
            project.pop("source_system", None); project.pop("metadata", None)
        value=save_run(value,self.directory)
        path=self.directory/(value["run_id"]+".json");before=path.read_bytes()
        loaded=load_run(path)
        self.assertNotIn("analysis_request",loaded)
        self.assertNotIn("rag_mode",loaded)
        self.assertEqual(path.read_bytes(),before)

    def test_invalid_new_parameters_are_rejected_without_affecting_other_reports(self):
        value=save_run(self.run_record(),self.directory)
        path=self.directory/(value["run_id"]+".json")
        for key,bad in (("analysis_request",None),("rag_mode","auto"),("rag_mode","unknown")):
            invalid=deepcopy(value);invalid[key]=bad
            path.write_text(json.dumps(invalid),encoding="utf-8")
            with self.assertRaises(ValueError):load_run(path)
