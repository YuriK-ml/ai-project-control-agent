import json
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

import streamlit_app as ui
import ui_intelligence as intelligence
from src.agent.settings import load_settings
from src.agent.scheduler import save_job
from src.intelligence.assistant import answer, selected_evidence, bounded_evidence, ConsultationError
from src.intelligence.history import remember_consultation, load_history
import test_agent_settings as fixtures


class JobSafetyTest(unittest.TestCase):
    setUp = fixtures.AgentSettingsInterfaceTest.setUp

    def app(self, job_id=None):
        app = AppTest.from_string("import streamlit_app as ui\nui.main()").run(timeout=20)
        if job_id:
            app.selectbox(key="agent_job_select").set_value(job_id).run(timeout=20)
        return app

    def job(self):
        return save_job(self.root, name="Job", schedules=self.keys, interval_hours=12, analysis_request="Exact request")

    def test_delete_requires_confirmation_cancel_keeps_draft_and_reports(self):
        job_id = self.job()
        archive = self.root / "data/analysis_runs/historical.json"
        archive.parent.mkdir(parents=True, exist_ok=True)
        archive.write_bytes(b"historical report")
        app = self.app(job_id)
        app.text_area(key="agent_job_request_" + job_id).set_value("Unsent draft").run()
        with patch.object(ui, "delete_job", wraps=ui.delete_job) as delete:
            app.button(key="agent_job_delete").click().run()
            delete.assert_not_called()
            self.assertIn('Удалить задание „Job“? Сохранённые отчёты останутся в архиве', [w.value for w in app.warning])
            app.button(key="agent_job_delete_cancel").click().run()
            delete.assert_not_called()
            self.assertEqual(app.text_area(key="agent_job_request_" + job_id).value, "Unsent draft")
            self.assertEqual(len(load_settings(self.root / "data/agent_settings.json")["jobs"]), 1)
            app.button(key="agent_job_delete").click().run()
            app.button(key="agent_job_delete_confirm").click().run()
            delete.assert_called_once_with(self.root, job_id)
        self.assertEqual(load_settings(self.root / "data/agent_settings.json")["jobs"], [])
        self.assertEqual(archive.read_bytes(), b"historical report")
        self.api.assert_not_called()

    def test_all_saved_fields_block_run_until_successful_save(self):
        changes = [("text_input", "name", "Changed name"), ("selectbox", "interval", 3),
                   ("multiselect", "schedules", self.keys[:1]), ("text_area", "request", "Exact request\nNew emphasis"),
                   ("selectbox", "output_language", "en"), ("checkbox", "enabled", True)]
        for kind, field, value in changes:
            with self.subTest(field=field):
                job_id = self.job();app = self.app(job_id)
                self.assertFalse(app.button(key="agent_job_run").disabled)
                getattr(app, kind)(key=f"agent_job_{field}_{job_id}").set_value(value).run()
                app.radio(key="main_section").set_value("Дополнительно").run()
                app.radio(key="main_section").set_value("Агент").run()
                self.assertEqual(getattr(app, kind)(key=f"agent_job_{field}_{job_id}").value, value)
                self.assertTrue(app.button(key="agent_job_run").disabled)
                self.assertIn("Задание изменено. Перед запуском сохраните изменения", [e.value for e in app.info])
                with patch.object(ui, "run_due") as run:
                    app.run()
                    run.assert_not_called()
                    self.assertEqual(getattr(app, kind)(key=f"agent_job_{field}_{job_id}").value, value)
                    app.button(key="agent_job_save").click().run()
                    self.assertFalse(app.button(key="agent_job_run").disabled)
                    app.button(key="agent_job_run").click().run()
                    run.assert_called_once_with(self.root, job_id=job_id)
                self.assertFalse(app.exception, app.exception)

    def test_unchanged_job_runs_again_after_existing_double_click_guard(self):
        job_id=self.job();app=self.app(job_id)
        with patch.object(ui, "run_due") as run:
            app.button(key="agent_job_run").click().run()
            app.session_state["agent_settings_finished"] = float("-inf")
            app.button(key="agent_job_run").click().run()
            self.assertEqual(run.call_count, 2)

    def test_confirmation_disappears_when_role_is_read_only(self):
        job_id=self.job();app=self.app(job_id)
        app.button(key="agent_job_delete").click().run()
        with patch("ui_access.current_role", return_value="read_only"), patch.object(ui, "delete_job") as delete:
            app.run()
            self.assertFalse(any(b.key == "agent_job_delete_confirm" for b in app.button))
            self.assertTrue(app.button(key="agent_job_delete").disabled)
            delete.assert_not_called()

    def test_native_selected_section_explanations_ru_en_without_menu_changes(self):
        app=self.app()
        explanations={"RU":["Создание и сохранение заданий, ручной или автоматический запуск анализа графиков проектов. Формирование управленческих отчётов и рекомендаций.", "Просмотр сохранённых отчётов и графиков проектов, контрольных отклонений и нормативной базы RAG.", "Поиск управленческих проблем в архивных отчётах и положений нормативных документов. AI-консультации по выбранным материалам."],
                      "EN":["Create and save analysis jobs, run project schedule analysis manually or automatically, and generate management reports and recommendations.", "Review saved reports, project schedules, control deviations, and the RAG knowledge base.", "Search management issues in archived reports and regulatory provisions. AI consultations based on selected materials."]}
        for lang in ("RU","EN"):
            app.selectbox(key="ui_language").set_value(lang).run()
            for index,section in enumerate(("Агент","Дополнительно","Project Intelligence")):
                app.radio(key="main_section").set_value(section).run()
                self.assertEqual(app.radio(key="main_section").value, section)
                self.assertIn(explanations[lang][index], [e.value for e in app.caption])
        self.api.assert_not_called()

    def test_material_size_warning_has_actual_length_without_api(self):
        rule={"kind":"regulation", "source":"Policy.txt", "text":"x"*4001}
        with patch.object(intelligence,"retrieve_regulations",return_value=[rule]), patch.object(intelligence,"archive_rows",return_value=([],0)):
            app=AppTest.from_string(f"from pathlib import Path\nimport ui_intelligence as ui\nui.render_intelligence(Path({str(self.root)!r}))").run()
            app.text_area(key="intelligence_question").set_value("Query").run()
            app.button(key="intelligence_local_search").click().run()
            app.checkbox(key="intelligence_material_0").check().run()
            app.text_area(key="intelligence_ai_question").set_value("Discuss selected rules").run()
            app.button(key="intelligence_answer").click().run()
            self.assertTrue(any("4001" in w.value and "4000" in w.value for w in app.warning))
            self.assertFalse(app.exception,app.exception)
            self.api.assert_not_called()

    def test_4000_characters_pass_server_and_history_without_truncation(self):
        text="x"*4000;evidence=[{"kind":"regulation","source":"Policy.txt","text":text}]
        self.create.return_value=SimpleNamespace(status="completed", output_text=json.dumps({"answer":"Answer [1]","citations":[{"id":"1"}]}))
        result,supplied=answer("Question",evidence)
        self.assertEqual(supplied[0]["text"],text)
        self.assertEqual(result["citations"][0]["quote"],text)
        self.create.assert_called_once()
        message={"answered_at":datetime.now(timezone.utc).isoformat(),"search_query":"Query","question":"Question","result":result,"evidence":supplied}
        remember_consultation(self.root/"history","expert",message)
        loaded,errors=load_history(self.root/"history","expert")
        self.assertEqual(errors,0);self.assertEqual(loaded["consultations"][0]["evidence"][0]["text"],text)
        self.api.reset_mock()
        with self.assertRaises(ConsultationError) as error:answer("Question",[{**evidence[0],"text":text+"x"}])
        self.assertEqual(error.exception.material_size,4001)
        self.api.assert_not_called()

    def test_total_and_count_limits_refuse_full_selection(self):
        short={"kind":"regulation","source":"Policy.txt","text":"rule"}
        self.assertEqual(len(selected_evidence([short]*10)),10)
        for selection in ([short]*11,[{**short,"text":"x"*4000}]*6):
            with self.assertRaises(ConsultationError):selected_evidence(selection)
            with self.assertRaises(ConsultationError):bounded_evidence(selection)


if __name__ == "__main__":unittest.main()
