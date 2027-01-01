import ast
import json
import re
import unittest
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

import streamlit_app as ui
import ui_localization as locale
import test_agent_settings as settings_fixture
import test_mail_ui as mail_fixture
from src.agent.scheduler import save_job
from src.mail.recipients import save_recipient


class AgentLocalizationTest(unittest.TestCase):
    setUp = settings_fixture.AgentSettingsInterfaceTest.setUp

    def test_banner_follows_ui_language_without_actions(self):
        with patch.object(ui.st, "image") as image:
            app = self.app()
            for value, filename in (("RU", "project_control_hero.png"),
                                    ("EN", "project_control_hero_en.png"),
                                    ("RU", "project_control_hero.png")):
                app.selectbox(key="ui_language").set_value(value).run(timeout=20)
                image.assert_called_with(str(self.root.resolve() / "assets" / filename), width="stretch")
                self.assertFalse(app.exception, app.exception)
                self.assertEqual(len([h for h in app.title if h.value == "AI Project Control Agent"]), 1)
        self.api.assert_not_called()
        self.rag.assert_not_called()
        self.generate.assert_not_called()

    def app(self):
        app = AppTest.from_string("import streamlit_app as ui\nui.main()").run(timeout=20)
        self.assertFalse(app.exception, app.exception)
        return app

    def test_roundtrip_keeps_selected_job_form_and_saved_settings_without_actions(self):
        save_job(self.root, name="Первое задание", schedules=self.keys, interval_hours=3,
                         analysis_request="Сохранённая задача", enabled=False)
        second = save_job(self.root, name="Второе задание", schedules=self.keys[:1], interval_hours=12,
                          analysis_request="Другая задача", enabled=False)
        files = {path: path.read_bytes() for path in self.root.rglob("*.json")}
        app = self.app()
        self.assertEqual(app.selectbox(key="ui_language").value, "RU")
        app.selectbox(key="agent_job_select").set_value(second).run(timeout=20)
        app.text_area(key="agent_job_request_" + second).set_value("Несохранённый текст")
        app.text_input(key="agent_job_name_" + second).set_value("Изменённое название")
        app.selectbox(key="agent_job_interval_" + second).set_value(1)
        app.checkbox(key="agent_job_enabled_" + second).set_value(True)
        app.selectbox(key="ui_language").set_value("EN").run(timeout=20)
        self.assertFalse(app.exception, app.exception)
        self.assertEqual(app.radio[0].options, ["Agent", "Additional", "Project Intelligence"])
        self.assertEqual(app.selectbox(key="agent_job_select").value, second)
        self.assertIn("Первое задание · Every 3 hours · Disabled", app.selectbox(key="agent_job_select").options)
        self.assertEqual(app.text_area(key="agent_job_request_" + second).value, "Несохранённый текст")
        self.assertEqual(app.text_input(key="agent_job_name_" + second).value, "Изменённое название")
        self.assertEqual(app.selectbox(key="agent_job_interval_" + second).value, 1)
        self.assertTrue(app.selectbox(key="agent_job_select").proto.set_value)
        self.assertTrue(app.selectbox(key="agent_job_interval_" + second).proto.set_value)
        self.assertEqual(app.selectbox(key="agent_job_select").proto.raw_value, "Второе задание · Every 12 hours · Disabled")
        self.assertEqual(app.selectbox(key="agent_job_interval_" + second).proto.raw_value, "Every hour")
        self.assertTrue(app.checkbox(key="agent_job_enabled_" + second).value)
        self.assertEqual(app.button(key="agent_job_run").label, "Run now")
        self.assertTrue(app.button(key="agent_job_run").help.isascii())
        for collection in (app.button, app.selectbox, app.multiselect, app.text_input, app.text_area, app.checkbox, app.radio):
            for widget in collection:
                self.assertFalse(re.search("[А-Яа-яЁё]", widget.label), widget.label)
        app.run(timeout=20)
        self.assertEqual(app.selectbox(key="ui_language").value, "EN")
        app.selectbox(key="ui_language").set_value("RU").run(timeout=20)
        self.assertEqual(app.button(key="agent_job_run").label, "Запустить сейчас")
        self.assertEqual(app.selectbox(key="agent_job_select").value, second)
        self.assertEqual(app.text_area(key="agent_job_request_" + second).value, "Несохранённый текст")
        self.assertEqual(app.text_input(key="agent_job_name_" + second).value, "Изменённое название")
        self.assertEqual(app.selectbox(key="agent_job_interval_" + second).value, 1)
        self.assertTrue(app.selectbox(key="agent_job_select").proto.set_value)
        self.assertTrue(app.selectbox(key="agent_job_interval_" + second).proto.set_value)
        for path, before in files.items():
            self.assertEqual(path.read_bytes(), before)
        self.api.assert_not_called()
        self.rag.assert_not_called()
        self.generate.assert_not_called()

    def test_english_navigation_viewer_and_job_actions_use_existing_ids(self):
        app = self.app()
        app.selectbox(key="ui_language").set_value("EN").run(timeout=20)
        app.text_input(key="agent_job_name_new").set_value("Test job")
        app.multiselect(key="agent_job_schedules_new").set_value(self.keys).run(timeout=20)
        app.button(key="agent_job_save").click().run(timeout=20)
        job_id = app.selectbox(key="agent_job_select").value
        self.assertTrue(job_id)
        app.radio(key="main_section").set_value("Дополнительно").run(timeout=20)
        self.assertFalse(app.exception, app.exception)
        self.assertEqual([tab.label for tab in app.tabs], ["Reports", "Project schedules", "Knowledge base (RAG)"])
        self.assertEqual(app.selectbox(key="ui_language").value, "EN")
        self.assertEqual(app.selectbox(key="schedule_viewer_project").options, ["Project 1", "Project 2"])
        config = json.loads(app.dataframe[0].proto.columns)
        self.assertEqual(config["Наименование"]["label"], "Name")
        self.assertEqual(config["Прогресс, %"]["type_config"]["format"], "%.0f")
        app.selectbox(key="schedule_viewer_project").set_value(self.keys[1]).run(timeout=20)
        self.assertEqual(app.dataframe[0].value.iloc[0]["Наименование"], "Work 2")
        app.radio(key="main_section").set_value("Агент").run(timeout=20)
        app.selectbox(key="agent_job_select").set_value(job_id).run(timeout=20)
        with patch.object(ui, "run_due") as run:
            app.button(key="agent_job_run").click().run(timeout=20)
            run.assert_called_once_with(self.root, job_id=job_id)
        app.button(key="agent_job_save").click().run(timeout=20)
        app.button(key="agent_job_delete").click().run(timeout=20)
        app.button(key="agent_job_delete_confirm").click().run(timeout=20)
        self.assertFalse(app.exception, app.exception)
        self.assertIsNone(app.selectbox(key="agent_job_select").value)
        self.api.assert_not_called()

    def test_radio_selection_is_resent_in_both_sections_on_language_roundtrip(self):
        for section in ("Агент", "Дополнительно", "Project Intelligence"):
            with self.subTest(section=section):
                app = self.app()
                app.radio(key="main_section").set_value(section).run(timeout=20)
                expected_index = ("Агент", "Дополнительно", "Project Intelligence").index(section)
                for lang in ("EN", "RU"):
                    app.selectbox(key="ui_language").set_value(lang).run(timeout=20)
                    radio = app.radio(key="main_section")
                    self.assertEqual(radio.value, section)
                    self.assertEqual(radio.index, expected_index)
                    # State alone passes even with the browser bug. Require a
                    # server update carrying the selected label after relabeling.
                    self.assertTrue(radio.proto.set_value)
                    self.assertEqual(radio.proto.raw_value, radio.options[expected_index])
                    self.assertEqual(radio.options, ["Agent", "Additional", "Project Intelligence"] if lang == "EN" else ["Агент", "Дополнительно", "Проектная аналитика"])
                    if section == "Project Intelligence":
                        self.assertIn("Project Intelligence" if lang == "EN" else "Проектная аналитика",
                                      [header.value for header in app.header])
                    self.assertFalse(app.exception, app.exception)
        self.api.assert_not_called()
        self.generate.assert_not_called()

    def test_open_job_report_in_english_selects_additional_and_reports(self):
        job_id = save_job(self.root, name="Job", schedules=self.keys, interval_hours=12)
        run_id = "00000000-0000-4000-8000-000000000002"
        with patch.object(ui, "load_state", return_value={"jobs": {job_id: {"status": "completed", "run_id": run_id}}}), patch.object(ui, "render_archive"):
            app = self.app()
            app.selectbox(key="ui_language").set_value("EN").run(timeout=20)
            app.button(key="agent_job_report").click().run(timeout=20)
            self.assertEqual(app.radio(key="main_section").value, "Дополнительно")
            self.assertTrue(app.radio(key="main_section").proto.set_value)
            self.assertEqual(app.radio(key="main_section").proto.raw_value, "Additional")
            self.assertEqual(app.tabs[0].label, "Reports")
            self.assertEqual(app.session_state["report_run_id"], run_id)
            self.assertFalse(app.exception, app.exception)
        self.api.assert_not_called()


class MailLocalizationTest(unittest.TestCase):
    setUp = mail_fixture.MailInterfaceTest.setUp

    def test_report_and_letter_content_is_untouched_and_decisions_work_in_english(self):
        recipient = save_recipient("Адресат", "recipient@example.test", path=self.book)
        code = 'import streamlit as st\nst.selectbox("RU / EN", ("RU", "EN"), key="ui_language")\n' + self.code
        app = AppTest.from_string(code).run(timeout=20)
        app.selectbox(key="ui_language").set_value("EN").run(timeout=20)
        self.assertFalse(app.exception, app.exception)
        self.assertIn("Management report", [h.value for h in app.header])
        self.assertTrue(any(m.value == self.run["management_result"]["summary"] for m in app.markdown))
        subject_key = next(w.key for w in app.text_input if w.key.startswith("mail_subject_") and w.key.endswith("v1"))
        body_key = next(w.key for w in app.text_area if w.key.endswith("v1"))
        recipient_key = next(w.key for w in app.selectbox if w.key.startswith("mail_recipient_") and w.key.endswith("v1"))
        defer_key = next(w.key for w in app.button if w.key.startswith("mail_defer_") and w.key.endswith("v1"))
        self.assertEqual(app.text_input(key=subject_key).value, "Исходная тема")
        self.assertEqual(app.text_area(key=body_key).label, "Letter body")
        app.text_input(key=subject_key).set_value("Правка пользователя")
        app.selectbox(key=recipient_key).set_value(recipient["id"])
        app.selectbox(key="ui_language").set_value("RU").run(timeout=20)
        self.assertEqual(app.text_input(key=subject_key).value, "Правка пользователя")
        self.assertEqual(app.selectbox(key=recipient_key).value, recipient["id"])
        app.selectbox(key="ui_language").set_value("EN").run(timeout=20)
        app.button(key=defer_key).click().run(timeout=20)
        self.assertFalse(app.exception, app.exception)
        self.assertTrue(any(t.value == "State: Deferred" for t in app.text))
        for path, before in self.source_bytes.items():
            self.assertEqual(path.read_bytes(), before)
        self.smtp.assert_not_called()
        self.openai.assert_not_called()
        self.generate.assert_not_called()


class TranslationCoverageTest(unittest.TestCase):
    def test_every_static_translation_key_has_an_english_value(self):
        path = Path(ui.__file__)
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "tr":
                if node.args and isinstance(node.args[0], ast.Constant):
                    key = node.args[0].value
                    self.assertIn(key, locale.EN, (node.lineno, key))
        for key, value in locale.EN.items():
            self.assertFalse(re.search("[А-Яа-яЁё]", value), key)
            self.assertEqual(set(re.findall(r"\{\w+\}", key)), set(re.findall(r"\{\w+\}", value)))

    def test_rag_labels_errors_and_results_are_separate(self):
        code = 'import streamlit as st\nfrom pathlib import Path\nimport streamlit_app as ui\nst.session_state["ui_language"]="EN"\nui.render_knowledge_base(Path("unused"))'
        with patch("ui_access.current_role", return_value="full"), patch("src.rag.index.VectorIndex") as factory, patch("src.rag.search.search") as search:
            factory.return_value.stats.return_value = {"available": True, "chunks": 3, "documents": 1}
            search.return_value = [{"source": "Регламент.docx", "text": "Исходный нормативный фрагмент"}]
            app = AppTest.from_string(code).run(timeout=20)
            search.assert_not_called()
            app.text_area(key="rag_query").set_value("Запрос пользователя")
            app.button(key="rag_search").click().run(timeout=20)
            search.assert_called_once_with(factory.return_value, "Запрос пользователя", top_k=5)
            self.assertIn("Исходный нормативный фрагмент", [t.value for t in app.text])
            self.assertIn("No. 1 — Регламент.docx", [e.label for e in app.expander])
            self.assertEqual(app.button(key="rag_build").label, "Build index")
            search.side_effect = ValueError("Введите запрос для поиска.")
            app.button(key="rag_search").click().run(timeout=20)
            self.assertEqual(app.info[0].value, "Enter a search query.")
            self.assertFalse(app.exception, app.exception)

    def test_rag_result_counts_in_both_languages_and_fewer_available_fragments(self):
        for language in ("RU", "EN"):
            code = ('import streamlit as st\nfrom pathlib import Path\nimport streamlit_app as ui\n'
                    f'st.session_state["ui_language"]="{language}"\nui.render_knowledge_base(Path("unused"))')
            with patch("ui_access.current_role", return_value="full"), patch("src.rag.index.VectorIndex") as factory, patch("src.rag.search.search") as search:
                factory.return_value.stats.return_value = {"available": True, "chunks": 12, "documents": 2}
                search.side_effect = lambda index, query, *, top_k: [
                    {"source": "Policy.txt", "clause": str(n + 1), "text": f"Original context {n + 1}"}
                    for n in range(top_k)]
                app = AppTest.from_string(code).run(timeout=20)
                self.assertEqual(app.selectbox(key="rag_top_k").value, 5)
                self.assertEqual(app.selectbox(key="rag_top_k").label,
                                 "Число нормативных фрагментов" if language == "RU" else "Number of regulatory excerpts")
                search.assert_not_called()
                app.text_area(key="rag_query").set_value("schedule")
                for count in (3, 5, 10):
                    app.selectbox(key="rag_top_k").set_value(count).run()
                    search.reset_mock()
                    app.button(key="rag_search").click().run()
                    search.assert_called_once_with(factory.return_value, "schedule", top_k=count)
                    self.assertEqual(len(app.text), count)
                    self.assertEqual([t.value for t in app.text], [f"Original context {n + 1}" for n in range(count)])
                    blocks = [e for e in app.expander if re.match(r"^(?:№|No\.) \d+ — Policy\.txt", e.label)]
                    prefix = "№" if language == "RU" else "No."
                    clause_label = "Пункт" if language == "RU" else "Provision"
                    self.assertEqual([e.label for e in blocks], [f"{prefix} {n + 1} — Policy.txt · {clause_label} {n + 1}" for n in range(count)])
                    self.assertTrue(all(not e.proto.expanded for e in blocks))
                    self.assertEqual([e.text[0].value for e in blocks], [f"Original context {n + 1}" for n in range(count)])
                    self.assertFalse(app.exception, app.exception)
                search.side_effect = None
                search.return_value = [{"source": "Policy.txt", "text": "Only available fragment"}]
                app.button(key="rag_search").click().run()
                self.assertEqual([t.value for t in app.text], ["Only available fragment"])
                factory.return_value.build.assert_not_called()
