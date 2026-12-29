import json
import os
import tempfile
import unittest
from contextlib import ExitStack
from datetime import date
from pathlib import Path
from unittest.mock import patch
from copy import deepcopy
from dataclasses import replace

from streamlit.testing.v1 import AppTest

import streamlit_app as ui
from src.agent.settings import load_settings
from src.agent.scheduler import save_job, delete_job, load_state
from src.agent.trace import list_runs
from report_helpers import schedules, report
from test_agent_runner import response


SERVER_ID = "00000000-0000-4000-8000-000000000001"


class AgentSettingsInterfaceTest(unittest.TestCase):
    def setUp(self):
        role = patch("ui_access.current_role", return_value="full")
        role.start()
        self.addCleanup(role.stop)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / "data/fixtures/planr/schedule_01").mkdir(parents=True)
        self.keys = ["schedule_01", "project_server:" + SERVER_ID]
        self.request = ""
        self.sources = schedules(2)
        self.sources[1].version_id = SERVER_ID
        self.sources[1].source_system = "project_server"
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(ui, "__file__", str(self.root / "streamlit_app.py")))
        self.stack.enter_context(patch.object(ui, "load_dotenv"))
        self.stack.enter_context(patch.object(ui.st, "image"))
        self.stack.enter_context(patch.object(ui, "render_knowledge_base"))
        self.stack.enter_context(patch.object(ui, "load_schedule_names", return_value={"schedule_01": "Project 1"}))
        self.stack.enter_context(patch.object(ui, "load_project_server_names", return_value={SERVER_ID: "Project 2"}))
        self.viewer_planr = self.stack.enter_context(patch.object(ui, "load_project_schedule", return_value=self.sources[0]))
        self.viewer_server = self.stack.enter_context(patch.object(ui, "load_project_server_schedule", return_value=self.sources[1]))
        self.stack.enter_context(patch("src.agent.preparation.load_project_schedule", return_value=self.sources[0]))
        self.stack.enter_context(patch("src.agent.preparation.load_project_server_schedule", return_value=self.sources[1]))
        self.stack.enter_context(patch.dict(os.environ, {"OPENAI_API_KEY": "synthetic-test"}))
        self.api = self.stack.enter_context(patch("openai.OpenAI"))
        self.create = self.api.return_value.__enter__.return_value.responses.create
        self.create.return_value = response(text=json.dumps(report(["v1", SERVER_ID])))
        self.rag = self.stack.enter_context(patch("src.agent.tools.search_regulations", side_effect=AssertionError("No RAG")))
        self.generate = self.stack.enter_context(patch.object(ui, "generate_letters", side_effect=AssertionError("No letters")))
        self.stack.enter_context(patch.object(ui, "load_letters", return_value=None))

    def app(self):
        app = AppTest.from_string("import streamlit_app as ui\nui.main()").run(timeout=20)
        self.assertFalse(app.exception, app.exception)
        self.assertNotIn("Агентный контроль (экспериментальный)", [b.label for b in app.button])
        self.assertNotIn("Выводить трассу в терминал", [c.label for c in app.checkbox])
        self.assertEqual(app.radio[0].value, "Агент")
        self.assertNotIn("Провести анализ", [b.label for b in app.button])
        self.assertTrue(any("Параметры задания" in text.value for text in app.markdown))
        self.assertTrue(app.checkbox[0].help)
        for label in ("Создать задание", "Сохранить задание", "Запустить сейчас", "Удалить задание"):
            for button in app.button:
                if button.label == label:
                    self.assertTrue(button.help)
        self.assertFalse(app.exception, app.exception)
        return app

    @staticmethod
    def button(app, label):
        return next(b for b in app.button if b.label == label)

    def select_and_save(self, app):
        suffix = app.selectbox(key="agent_job_select").value or "new"
        app.text_input(key="agent_job_name_" + suffix).set_value("Контроль сроков")
        app.multiselect(key="agent_job_schedules_" + suffix).set_value(self.keys)
        app.text_area(key="agent_job_request_" + suffix).set_value(self.request)
        app.selectbox(key="agent_job_interval_" + suffix).set_value(12).run(timeout=20)
        self.button(app, "Создать задание" if suffix == "new" else "Сохранить задание").click().run(timeout=20)
        self.assertFalse(app.exception, app.exception)

    def test_settings_restore_after_fresh_session_without_calls(self):
        self.request = "  Особое внимание срокам\nи зависимостям.  "
        app = self.app()
        self.assertFalse(app.checkbox[0].value)
        self.select_and_save(app)
        job = load_settings(self.root / "data/agent_settings.json")["jobs"][0]
        self.assertFalse(job["enabled"])
        self.assertIn("Контроль сроков · Каждые 12 часов · Выключено",
                      app.selectbox(key="agent_job_select").options)
        restored = self.app()
        restored.selectbox(key="agent_job_select").set_value(job["id"]).run(timeout=20)
        self.assertEqual(restored.multiselect[0].value, self.keys)
        self.assertEqual(restored.text_area[0].value, self.request)
        self.api.assert_not_called()
        self.assertFalse((self.root / "data/analysis_runs").exists())

    def test_job_choice_survives_navigation_but_unsaved_edits_are_not_saved(self):
        first = save_job(self.root, name="First", schedules=self.keys[:1], interval_hours=3)
        second = save_job(self.root, name="Second", schedules=self.keys, interval_hours=12,
                          analysis_request="Saved request", output_language="en")
        path = self.root / "data/agent_settings.json"
        before = path.read_bytes()
        app = self.app()
        app.selectbox(key="agent_job_select").set_value(second).run(timeout=20)
        app.text_area(key="agent_job_request_" + second).set_value("Unsaved request").run(timeout=20)
        app.radio(key="main_section").set_value("Дополнительно").run(timeout=20)
        self.assertEqual(app.session_state["selected_agent_job_id"], second)
        app.radio(key="main_section").set_value("Агент").run(timeout=20)
        self.assertEqual(app.selectbox(key="agent_job_select").value, second)
        self.assertEqual(app.text_area(key="agent_job_request_" + second).value, "Unsaved request")
        self.assertTrue(app.button(key="agent_job_run").disabled)
        self.assertEqual(app.selectbox(key="agent_job_interval_" + second).value, 12)
        self.assertEqual(app.selectbox(key="agent_job_output_language_" + second).value, "en")
        self.assertEqual(path.read_bytes(), before)
        app.radio(key="main_section").set_value("Дополнительно").run(timeout=20)
        app.selectbox(key="ui_language").set_value("EN").run(timeout=20)
        app.radio(key="main_section").set_value("Агент").run(timeout=20)
        self.assertEqual(app.selectbox(key="agent_job_select").value, second)
        self.button(app, "Delete job").click().run(timeout=20)
        app.button(key="agent_job_delete_confirm").click().run(timeout=20)
        self.assertIsNone(app.selectbox(key="agent_job_select").value)
        self.assertIsNone(app.session_state["selected_agent_job_id"])
        app.selectbox(key="agent_job_select").set_value(first).run(timeout=20)
        app.radio(key="main_section").set_value("Дополнительно").run(timeout=20)
        delete_job(self.root, first)
        app.radio(key="main_section").set_value("Агент").run(timeout=20)
        self.assertIsNone(app.selectbox(key="agent_job_select").value)
        self.assertFalse(app.exception, app.exception)
        self.api.assert_not_called()

    def test_legacy_settings_only_prefill_a_paused_new_job(self):
        path = self.root / "data/agent_settings.json"
        path.write_text(json.dumps({"schedules": self.keys, "interval_hours": 12,
                                    "analysis_request": "Прежняя задача", "enabled": True}), encoding="utf-8")
        original = path.read_bytes()
        app = self.app()
        self.assertEqual(app.text_area[0].value, "Прежняя задача")
        self.assertFalse(app.checkbox[0].value)
        self.assertTrue(any("не запускаются автоматически" in w.value for w in app.warning))
        self.assertEqual(path.read_bytes(), original)
        self.api.assert_not_called()

    def test_one_run_persists_json_opens_report_and_archive_and_blocks_double_click(self):
        self.request = "  Точная задача\nбез сокращений.  "
        app = self.app()
        self.select_and_save(app)
        self.button(app, "Запустить сейчас").click().run(timeout=20)
        self.assertFalse(app.exception, app.exception)
        self.create.assert_called_once()
        runs, errors = list_runs(self.root / "data/analysis_runs")
        self.assertEqual(errors, [])
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["job_name"], "Контроль сроков")
        self.assertEqual(runs[0]["analysis_request"], self.request)
        self.assertEqual(set(runs[0]["control_findings"]), {"v1", SERVER_ID})
        self.assertEqual(runs[0]["analysis_date"], date.today().isoformat())
        self.button(app, "Запустить сейчас").click().run(timeout=20)
        self.create.assert_called_once()
        self.button(app, "Открыть отчёт задания").click().run(timeout=20)
        self.assertTrue(any(h.value == "Управленческий отчёт" for h in app.header))
        self.assertEqual(app.radio[0].value, "Дополнительно")
        self.assertEqual([tab.label for tab in app.tabs], ["Отчёты", "Графики проектов", "База знаний (RAG)"])
        self.assertEqual([e.label for e in app.expander], ["Управление отчётами"])
        reopened = self.app()
        reopened.radio[0].set_value("Дополнительно").run(timeout=20)
        self.assertFalse(reopened.exception, reopened.exception)
        self.assertTrue(any(h.value == "Управленческий отчёт" for h in reopened.header))
        self.create.assert_called_once()
        self.rag.assert_not_called()
        self.generate.assert_not_called()

    def test_edit_enable_delete_and_navigation_preserves_job(self):
        app = self.app()
        self.request = "Контроль агента"
        self.select_and_save(app)
        job_id = app.selectbox(key="agent_job_select").value
        app.checkbox(key="agent_job_enabled_" + job_id).set_value(True)
        app.selectbox(key="agent_job_interval_" + job_id).set_value(3).run(timeout=20)
        self.button(app, "Сохранить задание").click().run(timeout=20)
        job = load_settings(self.root / "data/agent_settings.json")["jobs"][0]
        self.assertTrue(job["enabled"])
        self.assertIn("Контроль сроков · Каждые 3 часа · Включено",
                      app.selectbox(key="agent_job_select").options)
        self.assertEqual(job["interval_hours"], 3)
        self.assertIsNotNone(load_state(self.root)["jobs"][job_id]["next_run_at"])
        app.radio[0].set_value("Дополнительно").run(timeout=20)
        app.radio[0].set_value("Агент").run(timeout=20)
        app.selectbox(key="agent_job_select").set_value(job_id).run(timeout=20)
        self.assertEqual(app.text_area[0].value, self.request)
        self.button(app, "Удалить задание").click().run(timeout=20)
        app.button(key="agent_job_delete_confirm").click().run(timeout=20)
        self.assertEqual(load_settings(self.root / "data/agent_settings.json"), {"jobs": []})
        self.assertFalse(load_state(self.root)["jobs"])
        self.api.assert_not_called()

    def test_failed_or_incomplete_agent_run_is_not_presented_as_success(self):
        for status in ("failed", "incomplete"):
            with self.subTest(status=status):
                self.create.return_value = response(status=status)
                app = self.app()
                self.select_and_save(app)
                self.button(app, "Запустить сейчас").click().run(timeout=20)
                self.assertFalse(app.exception, app.exception)
                self.assertTrue(any("не завершена успешно" in w.value for w in app.warning))
                self.assertFalse(app.success)

    def test_preparation_failure_never_calls_llm_and_survives_refresh(self):
        app = self.app()
        self.select_and_save(app)
        with patch("src.agent.scheduler.prepare_schedule_data", side_effect=ValueError("PRIVATE")):
            self.button(app, "Запустить сейчас").click().run(timeout=20)
        self.assertFalse(app.exception, app.exception)
        self.assertTrue(any("Результат: Ошибка" == t.value for t in app.text))
        self.assertNotIn("PRIVATE", str(app))
        app.run(timeout=20)
        self.api.assert_not_called()
        self.assertFalse((self.root / "data/analysis_runs").exists())

    def test_viewer_both_sources_are_read_only_and_independent_of_reports(self):
        self.sources[0].items[0].progress = 62.7
        original = deepcopy(self.sources)
        app = self.app()
        with patch.object(ui, "run_due") as run, patch("src.workflows.schedule_actuality.check_schedule_actuality") as checks:
            app.radio[0].set_value("Дополнительно").run(timeout=20)
            self.assertFalse(app.exception, app.exception)
            self.assertEqual(len(app.dataframe), 1)
            self.assertEqual(app.dataframe[0].value.iloc[0]["Наименование"], "Work 1")
            self.assertEqual(app.dataframe[0].value.iloc[0]["Прогресс, %"], 62.7)
            columns = json.loads(app.dataframe[0].proto.columns)
            self.assertEqual(columns["Прогресс, %"]["type_config"]["format"], "%.0f")
            self.assertEqual(app.dataframe[0].value.iloc[0]["Начало"], "—")
            self.assertEqual(app.dataframe[0].value.iloc[0]["Окончание"], "2026-11-12")
            self.assertFalse(app.tabs[1].button)
            app.selectbox(key="schedule_viewer_project").set_value("project_server:" + SERVER_ID).run(timeout=20)
            self.assertFalse(app.exception, app.exception)
            self.assertEqual(app.dataframe[0].value.iloc[0]["Наименование"], "Work 2")
            self.viewer_server.assert_called_once_with(self.root / "data/fixtures/project_server" / SERVER_ID)
            self.assertTrue(any("Данные последней загруженной выгрузки" in c.value for c in app.caption))
            run.assert_not_called()
            checks.assert_not_called()
        self.assertEqual(self.sources, original)
        self.assertEqual(list(self.root.rglob("*.json")), [])
        self.api.assert_not_called()
        self.rag.assert_not_called()
        self.generate.assert_not_called()

    def test_viewer_handles_missing_or_broken_data_and_rag_is_separate(self):
        app = self.app()
        app.radio[0].set_value("Дополнительно").run(timeout=20)
        with patch.object(ui, "schedule_options", return_value={}):
            app.run(timeout=20)
            self.assertTrue(any("Нет доступных графиков" in i.value for i in app.info))
            self.assertFalse(app.dataframe)
        self.viewer_planr.side_effect = ValueError("bad export")
        app.run(timeout=20)
        self.assertFalse(app.exception, app.exception)
        self.assertTrue(app.error)
        ui.render_knowledge_base.assert_called_with(self.root)
        self.api.assert_not_called()

    def test_viewer_choice_survives_section_navigation_and_unavailable_selection(self):
        app = self.app()
        app.radio(key="main_section").set_value("Дополнительно").run(timeout=20)
        selected = "project_server:" + SERVER_ID
        app.selectbox(key="schedule_viewer_project").set_value(selected).run(timeout=20)
        self.assertEqual(app.session_state["selected_schedule_viewer_id"], selected)
        app.run(timeout=20)
        self.assertEqual(app.selectbox(key="schedule_viewer_project").value, selected)
        app.radio(key="main_section").set_value("Агент").run(timeout=20)
        self.assertEqual(app.session_state["selected_schedule_viewer_id"], selected)
        app.radio(key="main_section").set_value("Дополнительно").run(timeout=20)
        self.assertEqual(app.selectbox(key="schedule_viewer_project").value, selected)
        self.assertEqual(app.dataframe[0].value.iloc[0]["Наименование"], "Work 2")
        with patch.object(ui, "schedule_options", return_value={"schedule_01": "Project 1"}):
            app.run(timeout=20)
            self.assertEqual(app.selectbox(key="schedule_viewer_project").value, "schedule_01")
            self.assertEqual(app.session_state["selected_schedule_viewer_id"], "schedule_01")
            self.assertEqual(app.dataframe[0].value.iloc[0]["Наименование"], "Work 1")
        self.assertFalse(app.exception, app.exception)
        self.api.assert_not_called()
        self.rag.assert_not_called()


class ScheduleRowsTest(unittest.TestCase):
    def test_interval_labels(self):
        self.assertEqual([ui.interval_label(hours) for hours in (1, 3, 12, 24)],
                         ["Каждый час", "Каждые 3 часа", "Каждые 12 часов", "Каждые 24 часа"])

    def test_hierarchy_order_indents_and_original_values(self):
        source = schedules(1)[0]
        parent = replace(source.items[0], id="parent", code="1", name="Parent", level=1)
        child = replace(parent, id="child", parent_id="parent", code="1.1", name="Child", level=2, is_external=True)
        source.items = [child, parent]
        original = deepcopy(source)
        rows = ui.schedule_rows(source)
        self.assertEqual([r["WBS"] for r in rows], ["1", "1.1"])
        self.assertEqual(rows[1]["Наименование"], "\u00a0" * 4 + "Child")
        self.assertEqual(rows[1]["Уровень"], 2)
        self.assertTrue(rows[1]["Внешняя работа"])
        self.assertEqual(rows[1]["Окончание"], child.finish.date().isoformat())
        self.assertEqual(rows[1]["Начало"], "—")
        self.assertEqual(rows[1]["Статус"], "В работе")
        self.assertEqual(source, original)

    def test_summary_bold_uses_structure_or_explicit_type_not_names_or_wbs(self):
        source = schedules(1)[0]
        parent = replace(source.items[0], id="parent", name="Same name", code="9.9")
        child = replace(parent, id="child", parent_id="parent", level=1, code="9.9.1")
        explicit = replace(parent, id="summary", type="summary", code="leaf-looking")
        leaf = replace(parent, id="leaf", code="1")
        source.items = [parent, child, explicit, leaf]
        styled = ui.schedule_table(source)
        styled._compute()
        self.assertIn(("font-weight", "bold"), styled.ctx[(0, 2)])
        self.assertIn(("font-weight", "bold"), styled.ctx[(2, 2)])
        self.assertFalse(styled.ctx[(1, 2)])
        self.assertFalse(styled.ctx[(3, 2)])


if __name__ == "__main__":
    unittest.main()
