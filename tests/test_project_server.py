import importlib.util
import json
import os
import tempfile
import unittest
from copy import deepcopy
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import NAMESPACE_URL, uuid5

from src.adapters.project_server.adapter import load_project_schedule, load_schedule_names
from src.agent.analyzer import analyze_project
from src.agent.runner import run_agent
from src.agent.result import validate_result
from src.agent.context import build_context
from src.agent.trace import load_run
from src.agent.letters import generate_letters
from src.workflows.schedule_actuality import check_schedule_actuality
from report_helpers import schedules, report, issue


def uid(label):
    return str(uuid5(NAMESPACE_URL, "synthetic-test/" + label))


def task(number, position, external=False):
    return {"ProjectUid": uid("project"), "Id": uid("task" + str(number)), "Name": "Synthetic work " + str(number),
            "WorkBreakdownStructure": position, "OutlinePosition": position, "OutlineLevel": len(position.split(".")),
            "Start": "2026-01-02T09:00:00", "Finish": "2026-01-03T18:00:00",
            "BaselineStart": "0001-01-01T00:00:00", "BaselineFinish": "2026-01-01T18:00:00", "PercentComplete": 50,
            "IsSummary": number == 0, "IsMilestone": False, "IsExternalTask": external,
            "ExternalProjectUid": uid("other-project") if external else "00000000-0000-0000-0000-000000000000",
            "ExternalTaskUid": uid("other-task") if external else "00000000-0000-0000-0000-000000000000",
            "ActualStart": "DO-NOT-READ-ACTUAL", "ActualFinish": "DO-NOT-READ-ACTUAL",
            "Custom_x005f_synthetic": "DO-NOT-READ-CUSTOM", "CustomFields": {"Nested": "DO-NOT-READ-CUSTOM"}}


class ProjectServerTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(); self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name); self.fixtures = self.root / "project_server"
        self.folder = self.fixtures / uid("project"); self.folder.mkdir(parents=True)
        self.tasks = [task(0, "1"), task(1, "1.1"), task(2, "1.2", True)]
        self.links = [{"Id": uid("link"), "ProjUid": uid("project"), "TaskStartId": uid("task0"),
                       "TaskEndId": uid("task1"), "DependencyType": 1, "LinkLag": 2.5}]
        self.write()

    def write(self):
        (self.fixtures / "projects.json").write_text(json.dumps([
            {"Id": uid("project"), "Name": "Synthetic Project Server"}, {"Id": uid("not-exported"), "Name": "Not exported"}
        ]), encoding="utf-8")
        for name, value in (("tasks.json", self.tasks), ("task_links.json", self.links),
            ("export_manifest.json", {"source_system": "project_server", "project_uid": uid("project"),
             "task_count": len(self.tasks), "link_count": len(self.links), "tasks_complete": None, "links_complete": False})):
            (self.folder / name).write_text(json.dumps(value), encoding="utf-8")

    def test_identity_hierarchy_dates_derived_status_and_exclusion_of_actual_and_custom_fields(self):
        schedule = load_project_schedule(self.folder)
        self.assertEqual(schedule.version_id, uid("project")); self.assertEqual(schedule.source_system, "project_server")
        self.assertEqual(load_schedule_names(self.fixtures), {uid("project"): "Synthetic Project Server"})
        self.assertEqual(schedule.items[1].parent_id, schedule.items[0].id)
        self.assertEqual(schedule.items[0].type, "summary")
        self.assertIsNone(schedule.items[0].target_start)
        self.assertEqual(schedule.items[0].target_finish.isoformat(), "2026-01-01T18:00:00")
        self.assertIsNone(schedule.items[0].start.tzinfo)
        self.assertEqual(schedule.items[0].status, "in_progress")
        self.assertFalse(schedule.metadata["links_complete"])
        self.assertEqual(schedule.metadata["status_origin"], "computed_from_progress")
        findings = check_schedule_actuality(schedule.items, date(2026, 12, 5))
        self.assertEqual(len(findings), 2)
        context = json.loads(build_context([schedule], {schedule.version_id: findings}, date(2026, 12, 5)))
        self.assertEqual(len(context["schedules"][0]["schedule"]), 2)
        self.assertNotIn("external_tasks", context["schedules"][0])
        self.assertNotIn("external_dependencies", context["schedules"][0])
        self.assertNotIn("DO-NOT-READ", json.dumps(context))
        self.assertNotIn("ActualFinish", json.dumps(context))
        self.assertEqual(context["schedules"][0]["schedule"][0]["finish"], "2026-01-03T18:00:00")

    def test_sixty_one_tasks_include_external_without_counting_it_as_owned(self):
        self.tasks = [task(0, "1")] + [task(n, "1." + str(n), external=n == 60) for n in range(1, 61)]
        self.write(); schedule = load_project_schedule(self.folder)
        self.assertEqual(len(schedule.items), 61); self.assertEqual(len(schedule.own_items), 60)
        self.assertEqual(len(check_schedule_actuality(schedule.items, date(2026, 12, 5))), 60)
        external = schedule.items[-1]
        self.assertTrue(external.is_external)
        self.assertEqual(external.source_version_id, uid("other-project"))
        self.assertEqual(external.external_item_id, uid("other-task"))
        for is_external in (False, True):
            external.is_external = is_external
            self.assertEqual(len(check_schedule_actuality([external], date(2026, 12, 5))), 0 if is_external else 1)

    def test_all_four_link_types_lag_and_external_link_evidence(self):
        self.links = [dict(self.links[0], Id=uid("link" + str(n)), DependencyType=n, LinkLag=n-2) for n in range(4)]
        external = dict(self.links[0], Id=uid("external-link"), TaskEndId=uid("task2"), LinkLagFmt=7, LinkLagDuration="2d")
        self.links.append(external); self.write(); schedule = load_project_schedule(self.folder)
        self.assertEqual([d.type.value for d in schedule.dependencies[:4]], ["ff", "fs", "sf", "ss"])
        self.assertEqual([d.lag for d in schedule.dependencies[:4]], [-2, -1, 0, 1])
        self.assertTrue(all(d.direction_confirmed for d in schedule.dependencies))
        self.assertEqual(len(schedule.dependencies), 5)
        self.assertEqual(schedule.dependencies[-1].second_schedule_id, uid("other-project"))
        self.assertEqual(schedule.dependencies[-1].second_item_id, uid("other-task"))
        self.assertEqual(schedule.dependencies[-1].first_schedule_id, uid("project"))
        self.assertEqual(schedule.metadata["external_link_count"], 1)
        self.assertEqual(schedule.dependencies[0].first_item_id, uid("task0"))

    def test_fractional_progress_and_invalid_progress_do_not_invent_statuses(self):
        for value, expected in ((0,"not_started"),(.25,"in_progress"),(99.9,"in_progress"),(100,"completed"),
                                (None,None),(-1,None),(101,None),("50",None),(True,None)):
            with self.subTest(value=value):
                self.tasks[1]["PercentComplete"] = value; self.write()
                schedule = load_project_schedule(self.folder); item = schedule.items[1]
                self.assertEqual(item.status, expected)
                self.assertEqual(item.progress, value if expected else None)
                self.assertEqual(schedule.metadata["invalid_progress_count"], int(expected is None))

    def test_missing_or_inconsistent_data_fails_without_fabrication(self):
        initial_tasks, initial_links = deepcopy(self.tasks), deepcopy(self.links)
        for field, value in (("Id", uid("task0")), ("ProjectUid",uid("wrong")), ("OutlinePosition","1.9.1"),
                             ("OutlineLevel", 5), ("Start","not-a-date"), ("IsExternalTask","true")):
            self.tasks = deepcopy(initial_tasks); self.tasks[1][field] = value; self.write()
            with self.subTest(field=field), self.assertRaises((ValueError, KeyError)): load_project_schedule(self.folder)
        self.tasks = initial_tasks
        for field, value in (("TaskEndId",uid("absent")),("DependencyType",4),("DependencyType",True),("ProjUid",uid("wrong"))):
            self.links = deepcopy(initial_links); self.links[0][field] = value; self.write()
            with self.subTest(field=field), self.assertRaises(ValueError): load_project_schedule(self.folder)
        self.links = initial_links; self.write()
        (self.folder / "task_links.json").unlink()
        with self.assertRaises(OSError): load_project_schedule(self.folder)

    def test_input_order_does_not_change_parent_resolution_and_explicit_offsets_are_not_shifted(self):
        self.tasks[1]["Finish"] = "2026-01-03T00:30:00+05:00"
        self.tasks = list(reversed(self.tasks)); self.write(); schedule = load_project_schedule(self.folder)
        child = next(i for i in schedule.items if i.id == uid("task1"))
        self.assertEqual(child.parent_id, uid("task0"))
        self.assertEqual(child.finish.date(), date(2026,1,3))
        self.assertEqual(child.finish.isoformat(), "2026-01-03T00:30:00+05:00")

    def test_mixed_sources_use_same_manual_and_agent_schema_archive_and_letters(self):
        server = load_project_schedule(self.folder); chosen = [schedules(1)[0], server]
        findings = {s.version_id: check_schedule_actuality(s.items, date(2026,12,5)) for s in chosen}
        payload = report([s.version_id for s in chosen], [issue(server.version_id, uid("task1"), "1.1")])
        response = SimpleNamespace(status="completed", output=[], output_text=json.dumps(payload),
                                   usage=SimpleNamespace(input_tokens=20, output_tokens=10, total_tokens=30))
        with patch.dict(os.environ,{"OPENAI_API_KEY":"test"}), patch("openai.OpenAI") as factory:
            create = factory.return_value.__enter__.return_value.responses.create; create.return_value = response
            manual = analyze_project(chosen, findings, date(2026,12,5), trace_directory=self.root / "runs")
            manual_schema = create.call_args.kwargs["text"]["format"]["schema"]
            create.reset_mock()
            agent = run_agent(chosen, findings, date(2026,12,5), trace_directory=self.root / "runs", terminal_output=False)
            create.assert_called_once()
            self.assertEqual(create.call_args.kwargs["text"]["format"]["schema"], manual_schema)
            for run in (manual, agent):
                self.assertEqual(load_run(self.root / "runs" / (run["run_id"] + ".json")), run)
                self.assertEqual([p["source_system"] for p in run["projects"]], ["planr","project_server"])
                self.assertFalse(run["projects"][1]["metadata"]["links_complete"])
            create.return_value = SimpleNamespace(status="completed", output_text=json.dumps({"letters":[
                {"version_id":s.version_id, "subject":s.name, "body":"Добрый день! Уточните состояние работ."} for s in chosen
            ]}), usage=None)
            result = generate_letters(agent, directory=self.root / "letters")
            self.assertEqual(len(result["letters"]), 2)
        forbidden = report([server.version_id], [issue(server.version_id, uid("task2"), "1.2")])
        with self.assertRaises(ValueError): validate_result(json.dumps(forbidden), [server], [])

    def test_streamlit_can_discover_project_server_and_prepare_mixed_sources(self):
        st = MagicMock(); st.session_state = {}
        spec = importlib.util.spec_from_file_location("ps_ui", Path(__file__).resolve().parents[1] / "streamlit_app.py")
        ui = importlib.util.module_from_spec(spec)
        with patch.dict("sys.modules", {"streamlit":st}): spec.loader.exec_module(ui)
        st.columns.return_value = [MagicMock(),MagicMock()]; st.button.return_value = False
        st.radio.return_value = "Новый анализ"; st.text_area.return_value = ""
        st.multiselect.return_value = []; st.date_input.return_value = date(2026,12,5)
        with patch.object(ui,"load_dotenv"), patch.object(ui,"render_knowledge_base"), patch.object(
            ui,"load_schedule_names",return_value={"schedule_01":"PLAN-R"}), patch.object(
            ui,"load_project_server_names",return_value={uid("project"):"Synthetic Project Server"}), patch.object(
            Path,"is_dir",return_value=True):
            names = ui.schedule_options(self.root / "planr")
        self.assertIn("project_server:" + uid("project"), names)
        server = load_project_schedule(self.folder)
        with patch("src.agent.preparation.load_project_schedule",return_value=schedules(1)[0]), patch(
            "src.agent.preparation.load_project_server_schedule",return_value=server) as loader:
            from src.agent.preparation import prepare_schedule_data
            loaded, findings = prepare_schedule_data(self.root / "planr", ["schedule_01","project_server:"+server.version_id],date(2026,12,5))
        loader.assert_called_once_with(self.root / "project_server" / server.version_id)
        self.assertEqual([s.source_system for s in loaded],["planr","project_server"])
        self.assertEqual(len(findings[server.version_id]),2)
