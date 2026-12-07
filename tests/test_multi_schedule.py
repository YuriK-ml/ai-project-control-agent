import json
import os
import sys
import unittest
from copy import deepcopy
from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock, patch

from src.agent.analyzer import analyze_project
from src.agent.context import build_context
from src.agent.result import RESULT_SCHEMA, validate_result
from src.canonical.model import DependencyType, ProjectSchedule, ScheduleDependency, ScheduleItem
from src.workflows.schedule_actuality import check_schedule_actuality
from report_helpers import report, issue


class MultiScheduleTest(unittest.TestCase):
    def setUp(self):
        import tempfile
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.date = date(2026, 11, 14)
        item = ScheduleItem(
            id="same-id", code="10", name="Work", type="work", parent_id=None,
            level=0, start=None, finish=datetime(2026, 11, 12, tzinfo=timezone.utc),
            progress=50, status="in_progress", predecessors=None, successors=None,
        )
        self.schedules = [
            ProjectSchedule("v1", "Север", [item], []),
            ProjectSchedule("v2", "Юг", [
                replace(item, progress=100),
                replace(item, id="other", parent_id="same-id", code="20"),
            ], [ScheduleDependency("same-id", "other", DependencyType.START_TO_START,
                                   -3, "v2", True)]),
        ]
        self.findings = {
            schedule.version_id: check_schedule_actuality(schedule.items, self.date)
            for schedule in self.schedules
        }
        self.sdk = ModuleType("openai")
        self.sdk.APIError = RuntimeError
        self.sdk.OpenAI = MagicMock()
        self.create = self.sdk.OpenAI.return_value.__enter__.return_value.responses.create

    def invoke(self, payload, schedules=None, **options):
        self.create.return_value = SimpleNamespace(status="completed", output_text=json.dumps(payload),
            usage=SimpleNamespace(input_tokens=12, output_tokens=8, total_tokens=20))
        with patch.dict(sys.modules,{"openai":self.sdk}), patch.dict(os.environ,{"OPENAI_API_KEY":"test"}):
            return analyze_project(self.schedules if schedules is None else schedules,self.findings,self.date,
                                   trace_directory=self.directory, **options)

    def test_one_and_three_schedules_single_request_same_schema_and_complete_saved_results(self):
        self.schedules.append(replace(self.schedules[0],version_id="v3",name="West"))
        self.findings["v3"] = []
        for count in (1,3):
            with self.subTest(count=count):
                self.create.reset_mock()
                chosen = self.schedules[:count]
                result = self.invoke(report([s.version_id for s in chosen]),chosen)
                self.create.assert_called_once()
                self.assertEqual(len(result["management_result"]["projects"]),count)
                self.assertEqual(result["metrics"]["llm_calls"],1)
                self.assertEqual(result["metrics"]["total_tokens"],20)
                self.assertEqual(result["metrics"]["rag_calls"],0)
                self.assertEqual(self.create.call_args.kwargs["text"]["format"]["schema"],RESULT_SCHEMA)
                self.assertEqual(json.loads((self.directory/(result["run_id"]+".json")).read_text(encoding="utf-8")),result)
                self.assertNotIn("final_answer",result)
                for p in result["management_result"]["projects"]:
                    self.assertEqual(p["status"],"insufficient_data")
                    self.assertEqual(p["issues"],[])
                    self.assertEqual(datetime.fromisoformat(p["assessed_at"]).utcoffset().total_seconds(),0)
                if count==3:
                    self.assertEqual(result["control_findings"]["v3"],[])

    def test_required_project_coverage_and_project_local_identifiers(self):
        valid = report(["v1","v2"],[issue("v1","same-id")])
        result = self.invoke(valid)
        actual = result["management_result"]["projects"][0]["issues"][0]
        self.assertIn("observed_at",actual)
        self.assertEqual(actual["management_assessment"],valid["projects"][0]["issues"][0]["management_assessment"])
        invalid=[]
        for versions in (["v1"],["v1","v1"],["v1","unknown"],["v1","v2","v3"]):
            invalid.append(report(versions))
        for ref in ({"version_id":"v2","item_id":"same-id","code":"10"},
                    {"version_id":"v1","item_id":"other","code":"20"},
                    {"version_id":"v1","item_id":"same-id","code":"wrong"},
                    {"version_id":"v1","item_id":None,"code":"10"}):
            value=deepcopy(valid); value["projects"][0]["issues"][0]["references"]=[ref]; invalid.append(value)
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(RuntimeError): self.invoke(value)
        whole = report(["v1","v2"],[issue("v1",None,None)])
        self.assertEqual(self.invoke(whole)["status"],"completed")

    def test_schema_fields_priorities_invalid_json_and_model_timestamps_rejected(self):
        valid=report(["v1","v2"],[issue("v1","same-id")])
        for field,value in (("priority","urgent"),("facts",[]),("facts","text"),("uncertainty",None),
                            ("management_assessment",""),("observed_at","2026-01-01")):
            bad=deepcopy(valid); bad["projects"][0]["issues"][0][field]=value
            with self.subTest(field=field), self.assertRaises(RuntimeError): self.invoke(bad)
        for field,value in (("name","invented"),("assessed_at","2026-01-01"),("status","success")):
            bad=deepcopy(valid);bad["projects"][0][field]=value
            with self.subTest(field=field), self.assertRaises(RuntimeError): self.invoke(bad)
        for text in ('[]','not JSON','{"summary":"A","summary":"B"}', '{"summary":"old","issues":[]}'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                validate_result(text,self.schedules,[])

    def test_sources_and_clause_must_come_from_supplied_excerpts(self):
        payload=report(["v1","v2"],[issue("v1","same-id")])
        for source,clause,ok in (("Synthetic.docx",None,True),("Synthetic.docx","7",True),
                                 ("Other.docx",None,False),("Synthetic.docx","8",False),("Synthetic.docx","2",False)):
            payload["projects"][0]["issues"][0]["normative_sources"]=[{"source":source,"clause":clause}]
            with self.subTest(source=source,clause=clause):
                if ok:
                    self.assertEqual(self.invoke(payload,normative_context="Источник: Synthetic.docx\nПункт 7. Проверка 2026 года.")["status"],"completed")
                else:
                    with self.assertRaises(RuntimeError):
                        self.invoke(payload,normative_context="Источник: Synthetic.docx\nПункт 7. Проверка 2026 года.")

    def test_rag_off_does_not_search_and_optional_context_restricts_only_sources(self):
        payload=report(["v1","v2"])
        with patch("src.rag.search.search") as search:
            self.invoke(payload)
            baseline=self.create.call_args.kwargs
            search.assert_not_called()
            self.invoke(payload,normative_context="Источник: Synthetic.docx\nТребование.")
            options=self.create.call_args.kwargs
            schema=deepcopy(options["text"]["format"]["schema"])
            source=schema["properties"]["projects"]["items"]["properties"]["issues"]["items"]["properties"]["normative_sources"]["items"]["properties"]["source"]
            self.assertEqual(source.pop("enum"),["Synthetic.docx"])
            self.assertEqual(schema,baseline["text"]["format"]["schema"])
            self.assertTrue(options["instructions"].startswith(baseline["instructions"]))
            self.assertEqual(json.loads(baseline["input"]),json.loads(build_context(self.schedules,self.findings,self.date)))
            self.assertIn("normative_context",json.loads(options["input"]))

    def test_rag_enabled_one_search_and_failure_blocks_llm_and_is_saved(self):
        payload=report(["v1","v2"])
        with patch("src.rag.index.VectorIndex"), patch("src.rag.search.search",return_value=[
            {"source":"Synthetic.docx","text":"Пункт 7. Требование."}]) as search:
            result=self.invoke(payload,use_rag=True,analysis_request="Проверить изменения")
            self.assertEqual(result["metrics"]["rag_calls"],1)
            self.assertIn("Задача пользователя",search.call_args.args[1])
            self.assertEqual(search.call_args.kwargs,{"top_k":3})
            self.create.reset_mock();search.side_effect=ValueError("No index")
            with self.assertRaisesRegex(RuntimeError,"Анализ с RAG невозможен"):
                self.invoke(payload,use_rag=True)
            self.create.assert_not_called()
            records=[json.loads(p.read_text(encoding="utf-8")) for p in self.directory.glob("*.json")]
            failed=next(r for r in records if r["status"]=="failed")
            self.assertEqual(failed["metrics"]["llm_calls"],0)
            self.assertIsNone(failed["metrics"]["total_tokens"])

    def test_user_focus_is_data_and_every_selected_project_remains_required(self):
        payload=report(["v1","v2"])
        self.invoke(payload);baseline=self.create.call_args.kwargs
        self.invoke(payload,analysis_request="Проверь только Север")
        options=self.create.call_args.kwargs
        self.assertEqual(options["text"],baseline["text"])
        self.assertEqual(options["instructions"],baseline["instructions"])
        self.assertEqual(len(json.loads(options["input"])["schedules"]),2)

    def test_exact_task_and_configured_rag_mode_are_saved_separately_from_search_count(self):
        for enabled in (False, True):
            for request in (None, "", "  Проверить сроки\nбез догадок  "):
                with self.subTest(enabled=enabled, request=request), patch("src.rag.index.VectorIndex"), patch(
                    "src.rag.search.search", return_value=[{"source": "Synthetic.docx", "text": "Evidence"}]
                ):
                    result = self.invoke(report(["v1", "v2"]), use_rag=enabled, analysis_request=request)
                self.assertEqual(result["analysis_request"], request if request is not None else "")
                self.assertEqual(result["rag_mode"], "enabled" if enabled else "disabled")
                self.assertEqual(result["metrics"]["rag_calls"], int(enabled))
                stored = json.loads((self.directory / (result["run_id"] + ".json")).read_text(encoding="utf-8"))
                self.assertEqual(stored["analysis_request"], result["analysis_request"])

    def test_empty_or_duplicate_selection_fails_before_request(self):
        for chosen in ([],[self.schedules[0],self.schedules[0]]):
            with self.assertRaises(ValueError): self.invoke({},chosen)
        self.create.assert_not_called()

    def test_independent_checks_and_context_with_colliding_ids_and_codes(self):
        self.assertEqual(len(self.findings["v1"]), 1)
        self.assertEqual(len(self.findings["v2"]), 1)
        context = json.loads(build_context(self.schedules, self.findings, self.date))
        first, second = context["schedules"]
        self.assertIsNone(first["schedule"][0]["parent_code"])
        self.assertEqual(second["schedule"][1]["parent_code"], "10")
        self.assertEqual(len(context["dependencies"]), 1)
        self.assertEqual(context["dependencies"][0]["lag"], -3)
        self.assertEqual(context["dependencies"][0]["first_item_id"], "same-id")
        self.assertEqual(first["findings"][0]["item_id"], "same-id")
        self.assertEqual(second["findings"][0]["item_id"], "other")

    def test_parent_and_dependency_codes_do_not_resolve_from_another_schedule(self):
        first = replace(self.schedules[0], items=[
            replace(self.schedules[0].items[0], parent_id="other")
        ], dependencies=[
            ScheduleDependency("same-id", "other", DependencyType.FINISH_TO_START, 0,
                               "v1", False)
        ])
        context = json.loads(build_context(
            [first, self.schedules[1]], self.findings, self.date
        ))
        self.assertIsNone(context["schedules"][0]["schedule"][0]["parent_code"])
        self.assertIsNone(context["dependencies"][0]["second_item"]["code"])
        self.assertFalse(context["dependencies"][0]["second_item"]["resolved"])
