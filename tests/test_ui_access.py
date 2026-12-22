import json
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

import streamlit_app as ui
import ui_access as access
import test_agent_settings as settings_fixture
import test_mail_ui as mail_fixture
from src.agent.scheduler import save_job
from src.mail.recipients import save_recipient


REAL_KNOWLEDGE_BASE = ui.render_knowledge_base


class AccessPolicyTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "user_roles.json"
        self.path.write_text(json.dumps({"manager": "full", "viewer": "read_only"}), encoding="utf-8")
        self.headers = SimpleNamespace(values=["manager"])
        self.headers.get_all = lambda key: self.headers.values if key == access.IDENTITY_HEADER else []
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(access, "get_script_run_ctx", return_value=object()))
        self.stack.enter_context(patch.object(access.st, "context", SimpleNamespace(headers=self.headers)))
        self.stack.enter_context(patch.object(access, "ROLES_PATH", self.path))

    def test_roles_unknown_user_and_connection_identity_are_rechecked(self):
        self.assertEqual(access.current_role(), "full")
        access.require_modify()
        for user, expected in (("viewer", "read_only"), ("unlisted", "read_only"), ("manager", "full")):
            self.headers.values = [user]
            self.assertEqual(access.current_role(), expected)
            self.assertEqual(access.can_modify(), expected == "full")
        self.path.write_text('{"manager":"read_only"}', encoding="utf-8")
        self.assertEqual(access.current_role(), "read_only")
        with self.assertRaises(PermissionError):
            access.require_modify()
        self.headers.values = []
        self.assertIsNone(access.current_role())

    def test_absent_invalid_and_duplicate_identity_denied_even_with_forged_browser_state(self):
        fake = SimpleNamespace(session_state={"role":"full", "username":"manager", "X-Authenticated-User":"manager"},
                               query_params={"role":"full", "username":"manager"},
                               context=SimpleNamespace(headers=self.headers, cookies={"role":"full"}))
        with patch.object(access, "st", fake):
            for values in ([], [""], ["manager", "manager"], ["manager,viewer"], [" manager"], ["manager\n"], [None], None):
                self.headers.values = values
                self.assertIsNone(access.current_role())
                self.assertFalse(access.can_modify())
                with self.assertRaises(PermissionError):
                    access.require_modify()
        self.headers.values = ["manager"]
        with patch.object(access, "get_script_run_ctx", return_value=None):
            self.assertIsNone(access.current_role())

    def test_missing_corrupt_or_unreadable_roles_never_grant_full_or_rewrite_file(self):
        for text in ('broken', '[]', 'null', '{"manager":"admin"}', '{"manager":true}',
                     '{"manager":"full","manager":"read_only"}', '{"manager":"full","other":null}'):
            with self.subTest(text=text):
                self.path.write_text(text, encoding="utf-8")
                before = self.path.read_bytes()
                self.assertEqual(access.current_role(), "read_only")
                self.assertEqual(self.path.read_bytes(), before)
        self.path.unlink()
        self.assertEqual(access.current_role(), "read_only")
        self.assertFalse(self.path.exists())
        with patch.object(Path, "read_text", side_effect=PermissionError()):
            self.assertEqual(access.current_role(), "read_only")

    def test_nginx_proposal_overwrites_identity_clears_password_and_removes_legacy_proxy(self):
        root = Path(__file__).resolve().parents[1]
        proposal = (root / "deploy/nginx/rbac.patch").read_text(encoding="utf-8")
        self.assertIn('+        proxy_set_header X-Authenticated-User $remote_user;', proposal)
        self.assertIn('+        proxy_set_header Authorization "";', proposal)
        legacy = proposal.split('--- a/etc/nginx/conf.d/aiprgctrl-public.conf')[1]
        self.assertIn('-        proxy_pass http://127.0.0.1:8081;', legacy)
        self.assertEqual(legacy.count('+    return 410;'), 2)
        self.assertNotIn('+    return 301', legacy)
        self.assertNotIn('+    return 302', legacy)
        self.assertNotIn('--- a/etc/nginx/conf.d/aiprgctrl.conf', proposal)
        self.assertIn('/config/user_roles.json', (root / '.gitignore').read_text(encoding='utf-8'))


class ReadOnlyAgentInterfaceTest(unittest.TestCase):
    setUp = settings_fixture.AgentSettingsInterfaceTest.setUp

    def test_missing_identity_stops_before_data_or_paid_operations(self):
        with patch.object(access, "current_role", return_value=None), patch.object(ui, "schedule_options") as names:
            app = AppTest.from_string('import streamlit_app as ui\nui.main()').run(timeout=20)
            self.assertFalse(app.exception, app.exception)
            self.assertTrue(app.error)
            self.assertFalse(app.radio)
            names.assert_not_called()
        self.api.assert_not_called()
        self.rag.assert_not_called()

    def test_readonly_job_fields_navigation_ru_en_and_rag_do_not_change_files(self):
        job = save_job(self.root, name="Saved job", schedules=self.keys, interval_hours=3,
                       analysis_request="Saved request", enabled=True)
        before = {p: p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        with patch.object(access, "current_role", return_value="read_only"), patch.object(
            ui, "render_knowledge_base", REAL_KNOWLEDGE_BASE), patch("src.rag.index.VectorIndex") as index:
            app = AppTest.from_string('import streamlit_app as ui\nui.main()').run(timeout=20)
            self.assertFalse(app.exception, app.exception)
            self.assertTrue(any("Режим просмотра" in i.value for i in app.info))
            self.assertEqual(app.selectbox(key="agent_job_select").value, job)
            self.assertEqual(len(app.selectbox(key="agent_job_select").options), 1)
            for collection in (app.text_input, app.text_area, app.multiselect, app.checkbox):
                self.assertTrue(all(w.disabled for w in collection))
            for key in ("agent_job_save", "agent_job_run", "agent_job_delete"):
                self.assertTrue(app.button(key=key).disabled)
            app.selectbox(key="ui_language").set_value("EN").run(timeout=20)
            self.assertTrue(any("Read-only mode" in i.value for i in app.info))
            app.radio(key="main_section").set_value("Дополнительно").run(timeout=20)
            self.assertFalse(app.exception, app.exception)
            self.assertTrue(app.dataframe)
            self.assertTrue(app.button(key="rag_build").disabled)
            self.assertTrue(app.button(key="rag_search").disabled)
            app.selectbox(key="schedule_viewer_project").set_value(self.keys[1]).run(timeout=20)
            self.assertEqual(app.dataframe[0].value.iloc[0]["Наименование"], "Work 2")
            app.radio(key="main_section").set_value("Агент").run(timeout=20)
            app.selectbox(key="ui_language").set_value("RU").run(timeout=20)
            self.assertEqual(app.selectbox(key="agent_job_select").value, job)
            index.assert_not_called()
        self.assertEqual({p: p.read_bytes() for p in self.root.rglob('*') if p.is_file()}, before)
        self.api.assert_not_called()
        self.rag.assert_not_called()
        self.generate.assert_not_called()

    def test_job_handlers_recheck_permission_even_if_clicked_after_role_changes(self):
        save_job(self.root, name="Job", schedules=self.keys, interval_hours=3, enabled=False)
        for target in ("agent_job_save", "agent_job_run", "agent_job_delete"):
            role = ["full"]
            def button(label, **kwargs):
                if kwargs.get("key") == target:
                    role[0] = "read_only"
                    return True
                return False
            with self.subTest(target=target), patch.object(access, "current_role", side_effect=lambda: role[0]), patch.object(
                ui.st, "button", side_effect=button), patch.object(ui, "save_job") as save, patch.object(
                ui, "run_due") as run, patch.object(ui, "delete_job") as delete:
                app = AppTest.from_string('import streamlit_app as ui\nui.main()').run(timeout=20)
                self.assertFalse(app.exception, app.exception)
                self.assertTrue(app.error)
                for operation in (save, run, delete):
                    operation.assert_not_called()
        self.api.assert_not_called()

    def test_rag_handlers_recheck_permission_before_build_or_search(self):
        for target in ("rag_build", "rag_search"):
            role = ["full"]
            def button(label, **kwargs):
                if kwargs.get("key") == target:
                    role[0] = "read_only"
                    return True
                return False
            with self.subTest(target=target), patch.object(access, "current_role", side_effect=lambda: role[0]), patch.object(
                ui, "render_knowledge_base", REAL_KNOWLEDGE_BASE), patch.object(ui.st, "button", side_effect=button), patch(
                "src.rag.index.VectorIndex") as index, patch("src.rag.search.search") as search:
                index.return_value.stats.return_value = {"available":True,"chunks":3,"documents":1}
                app = AppTest.from_string('from pathlib import Path\nimport streamlit_app as ui\nui.render_knowledge_base(Path("unused"))').run(timeout=20)
                self.assertFalse(app.exception, app.exception)
                index.return_value.build.assert_not_called()
                search.assert_not_called()
        self.api.assert_not_called()


class ReadOnlyLettersInterfaceTest(unittest.TestCase):
    setUp = mail_fixture.MailInterfaceTest.setUp
    app = mail_fixture.MailInterfaceTest.app

    def test_reports_prepared_letters_and_decisions_are_read_without_any_file_changes(self):
        before = {p:p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        with patch.object(access,"current_role",return_value="read_only"), patch.object(ui,"regenerate_letters") as regenerate:
            app = self.app()
            self.assertFalse(app.exception,app.exception)
            self.assertTrue(app.code)
            self.assertFalse(app.text_area)
            self.assertFalse(app.text_input)
            self.assertTrue(app.button(key="letters_regenerate_" + self.run["run_id"]).disabled)
            self.assertTrue(app.button(key="reports_delete").disabled)
            app.run(timeout=20)
            regenerate.assert_not_called()
        self.assertEqual({p:p.read_bytes() for p in self.root.rglob('*') if p.is_file()},before)
        for api in (self.smtp,self.openai,self.generate,self.loader,self.rag):
            api.assert_not_called()

    def test_web_handlers_do_not_mutate_after_permission_is_revoked(self):
        save_recipient("Manager","recipient@example.test",path=self.book)
        run_id = self.run["run_id"]
        targets = ["letters_" + run_id, "letters_regenerate_apply_" + run_id, "mail_directory_save",
                   "mail_defer_", "mail_reject_", "mail_send_", "reports_delete_confirm"]
        for target in targets:
            role=["full"]
            def button(label,**kwargs):
                key=kwargs.get("key","")
                if key == target or (target.endswith('_') and key.startswith(target)):
                    role[0]="read_only"
                    return True
                return False
            code = self.code
            if target == "letters_" + run_id:
                extra = patch.object(ui,"load_letters",return_value=None)
            else:
                extra = ExitStack()
            if target == "letters_regenerate_apply_" + run_id:
                code = 'import streamlit as st\nst.session_state[' + repr('letters_regenerate_confirm_' + run_id) + '] = ' + repr(self.drafts['prepared_at']) + '\n' + code
            if target == "reports_delete_confirm":
                code = ('import streamlit as st\nst.session_state[' + repr('report_delete_' + run_id) + ']=True\nst.session_state["reports_delete_pending"]=[' + repr(run_id) + ']\n' + code)
            before={p:p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
            with self.subTest(target=target), extra, patch.object(access,"current_role",side_effect=lambda:role[0]), patch.object(
                ui.st,"button",side_effect=button), patch.object(ui,"regenerate_letters") as regenerate, patch.object(
                ui,"delete_runs") as delete, patch.object(ui,"save_recipient") as recipient, patch.object(
                ui,"record_decision") as decision, patch.object(ui,"approve_and_send") as send:
                app=AppTest.from_string(code).run(timeout=20)
                self.assertFalse(app.exception,app.exception)
                self.assertTrue(app.error,target)
                for operation in (regenerate,delete,recipient,decision,send,self.generate):
                    operation.assert_not_called()
            self.assertEqual({p:p.read_bytes() for p in self.root.rglob('*') if p.is_file()},before)
        self.smtp.assert_not_called()
        self.openai.assert_not_called()
