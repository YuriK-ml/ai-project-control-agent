import json
import os
import tempfile
import unittest
from dataclasses import replace
from datetime import date
from pathlib import Path
from unittest.mock import patch

from src.agent.context import build_context
from src.agent.preparation import prepare_schedule_data, resolve_dependencies
from src.agent.analyzer import analyze_project
from src.agent.runner import run_agent
from src.canonical.model import ProjectSchedule, ScheduleDependency, DependencyType
from test_project_server import uid, task
from test_agent_runner import response
from report_helpers import report


class DependencyResolutionTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.fixtures = self.root / "fixtures"
        self.a, self.b, self.c = (uid(key) for key in ("a", "b", "c"))
        self.day = date(2026, 12, 7)
        def row(owner, label, position, external_owner=None, external_item=None):
            value = task(1, str(position))
            value.update(ProjectUid=owner, Id=uid(label), Name=label,
                         IsExternalTask=external_owner is not None,
                         ExternalProjectUid=external_owner or "00000000-0000-0000-0000-000000000000",
                         ExternalTaskUid=uid(external_item) if external_item else "00000000-0000-0000-0000-000000000000")
            if external_owner:
                value.update(Name="Alias name deliberately differs", WorkBreakdownStructure="alias-code")
            return value
        self.tasks = {
            self.a: [row(self.a, "a1", 1), row(self.a, "a2", 2),
                     row(self.a, "alias-b1", 3, self.b, "b1"), row(self.a, "alias-b2", 4, self.b, "b2")],
            self.b: [row(self.b, "b1", 1), row(self.b, "b2", 2),
                     row(self.b, "alias-a1", 3, self.a, "a1"), row(self.b, "alias-a2", 4, self.a, "a2"),
                     row(self.b, "unrelated-b", 5)],
        }
        def link(owner, first, second):
            return {"Id": uid(owner + first + second), "ProjUid": owner,
                    "TaskStartId": uid(first), "TaskEndId": uid(second), "DependencyType": 1, "LinkLag": 0}
        self.links = {self.a: [link(self.a, "a1", "a2"), link(self.a, "alias-b1", "a1"), link(self.a, "alias-b2", "a2")],
                      self.b: [link(self.b, "b1", "b2"), link(self.b, "b1", "alias-a1"), link(self.b, "b2", "alias-a2")]}
        self.write("projects.json", [{"Id": self.a, "Name": "Selected A"}, {"Id": self.b, "Name": "Related B"}])
        for owner in (self.a, self.b):
            self.write(owner + "/tasks.json", self.tasks[owner])
            self.write(owner + "/task_links.json", self.links[owner])
            self.write(owner + "/export_manifest.json", {"source_system": "project_server", "project_uid": owner,
                "task_count": len(self.tasks[owner]), "link_count": len(self.links[owner]),
                "tasks_complete": None, "links_complete": None})

    def write(self, name, value):
        path = self.fixtures / "project_server" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")

    def prepare(self, owners):
        return prepare_schedule_data(self.fixtures / "planr", ["project_server:" + owner for owner in owners], self.day)

    def context(self, owners):
        schedules, findings = self.prepare(owners)
        return schedules, json.loads(build_context(schedules, findings, self.day))

    def test_select_either_or_both_uid_resolution_and_deduplication(self):
        for owners in ([self.a], [self.b], [self.a, self.b], [self.b, self.a]):
            with self.subTest(owners=owners):
                schedules, context = self.context(owners)
                self.assertEqual([s.version_id for s in schedules], owners)
                self.assertEqual([s["version_id"] for s in context["schedules"]], owners)
                cross = [d for d in context["dependencies"] if d["first_schedule_id"] != d["second_schedule_id"]]
                self.assertEqual(len(cross), 2)
                self.assertEqual(len(context["dependencies"]), 2 + len(owners))
                for d in cross:
                    self.assertEqual((d["first_schedule_id"], d["second_schedule_id"], d["type"], d["lag"]),
                                     (self.b, self.a, "fs", 0))
                    self.assertTrue(d["direction_confirmed"])
                    self.assertTrue(d["first_item"]["resolved"] and d["second_item"]["resolved"])
                    self.assertIn(d["first_item"]["name"], ("b1", "b2"))
                    self.assertIn(d["first_item"]["code"], ("1", "2"))
                    self.assertEqual(d["first_item"]["progress"], 50)
                if len(owners) == 1:
                    related = next(iter(schedules[0].related_schedules.values()))
                    self.assertEqual(len(related.items), 2)
                    self.assertEqual(related.dependencies, [])
                    self.assertEqual(related.related_schedules, {})
                self.assertNotIn("TaskStartId", json.dumps(context))
                self.assertNotIn("alias-code", json.dumps(context))

    def test_unavailable_related_schedule_retains_uid_without_alias_dates(self):
        folder = self.fixtures / "project_server" / self.b
        folder.rename(self.root / "unavailable-b")
        schedules, context = self.context([self.a])
        cross = [d for d in context["dependencies"] if d["first_schedule_id"] != d["second_schedule_id"]]
        self.assertEqual(len(cross), 2)
        for dep in cross:
            self.assertEqual(dep["first_schedule_id"], self.b)
            self.assertFalse(dep["first_item"]["resolved"])
            self.assertEqual(dep["first_item"]["resolution"], "schedule_unavailable")
            self.assertIsNone(dep["first_item"]["finish"])
            self.assertTrue(dep["second_item"]["resolved"])

    def test_external_endpoint_without_real_source_identity_is_not_invented(self):
        self.tasks[self.a][2]["ExternalTaskUid"] = "00000000-0000-0000-0000-000000000000"
        self.write(self.a + "/tasks.json", self.tasks[self.a])
        with self.assertRaisesRegex(ValueError, "source identity"):
            self.prepare([self.a])

    def test_one_hop_resolver_is_source_independent_and_missing_item_is_explicit(self):
        sources, _ = self.prepare([self.a, self.b])
        a, b = sources
        b = replace(b, source_system="planr", dependencies=[
            ScheduleDependency(uid("b1"), uid("c1"), DependencyType.FINISH_TO_START, 3, self.b, True, self.b, self.c)])
        loader_calls = []
        def loader(owner):
            loader_calls.append(owner)
            return replace(b, items=[item for item in b.items if item.id != uid("b2")])
        resolve_dependencies([a], loader)
        self.assertEqual(loader_calls, [self.b])
        self.assertEqual(len(a.related_schedules[self.b].items), 1)
        context = json.loads(build_context([a], {self.a: []}, self.day))
        dep = next(d for d in context["dependencies"] if d["first_item_id"] == uid("b2"))
        self.assertEqual(dep["first_item"]["resolution"], "item_unavailable")
        self.assertIsNone(dep["first_item"]["code"])

    def test_legacy_constructor_real_endpoints_and_unconfirmed_direction(self):
        dep = ScheduleDependency("one", "two", DependencyType.START_TO_START, -2, "real-schedule", False)
        self.assertEqual((dep.first_schedule_id, dep.second_schedule_id), ("real-schedule", "real-schedule"))
        with self.assertRaises(ValueError):
            replace(dep, first_schedule_id="")
        explicit = ScheduleDependency(first_schedule_id=self.a, first_item_id="a1", second_schedule_id=self.b,
                                      second_item_id="b1", type=DependencyType.FINISH_TO_START, lag=0,
                                      direction_confirmed=True)
        self.assertEqual(explicit.version_id, self.a)
        sources, _ = self.prepare([self.a])
        sources[0].dependencies = [replace(dep, version_id=self.a, first_schedule_id=self.a, second_schedule_id=self.b)]
        context = json.loads(build_context(sources, {self.a: []}, self.day))
        self.assertFalse(context["dependencies"][0]["direction_confirmed"])
        self.assertEqual(context["dependencies"][0]["lag"], -2)

    def test_manual_and_agent_share_context_and_report_only_selected_project(self):
        sources, findings = self.prepare([self.a])
        expected = json.loads(build_context(sources, findings, self.day))
        with patch.dict(os.environ, {"OPENAI_API_KEY": "synthetic-test"}), patch("openai.OpenAI") as api, patch(
            "src.agent.runner.execute_tool") as tool:
            create = api.return_value.__enter__.return_value.responses.create
            create.return_value = response(text=json.dumps(report([self.a])))
            manual = analyze_project(sources, findings, self.day, trace_directory=self.root / "runs")
            manual_context = json.loads(create.call_args.kwargs["input"])
            agent = run_agent(sources, findings, self.day, terminal_output=False, trace_directory=self.root / "runs")
            agent_context = json.loads(create.call_args.kwargs["input"][0]["content"])
        self.assertEqual(manual_context, expected)
        self.assertEqual(agent_context, expected)
        self.assertEqual(create.call_count, 2)
        tool.assert_not_called()
        for result in (manual, agent):
            self.assertEqual([p["version_id"] for p in result["management_result"]["projects"]], [self.a])


if __name__ == "__main__":
    unittest.main()
