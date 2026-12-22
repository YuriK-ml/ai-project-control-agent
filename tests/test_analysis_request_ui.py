import importlib.util
import json
import unittest
from contextlib import ExitStack
from copy import deepcopy
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

from src.agent.result import validate_result
from src.agent.trace import new_run
from report_helpers import schedules, report, issue


class ReportPresentationTest(unittest.TestCase):
    """Historical manual reports remain readable; no manual analysis route is exposed."""

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch("ui_access.current_role", return_value="full"))
        self.st = MagicMock()
        self.st.session_state = {}
        self.st.button.return_value = False
        spec = importlib.util.spec_from_file_location('report_ui', Path(__file__).resolve().parents[1] / 'streamlit_app.py')
        self.ui = importlib.util.module_from_spec(spec)
        with patch.dict('sys.modules', {'streamlit': self.st}):
            spec.loader.exec_module(self.ui)
        sources = schedules()
        self.run = new_run('manual', sources, {}, date(2026, 11, 14), 'test-model')
        self.run['management_result'] = validate_result(json.dumps(report(issues=[issue()])), sources, [])
        self.run['status'] = 'completed'
        self.letter_sets = {}
        self.load = self.stack.enter_context(patch.object(self.ui, 'load_letters', side_effect=lambda r:self.letter_sets.get(r['run_id'])))
        def generate(run):
            value = {'run_id':run['run_id'], 'prepared_at':'2026-12-05T00:00:00+00:00', 'letters':[]}
            self.letter_sets[run['run_id']] = value
            return value
        self.generate = self.stack.enter_context(patch.object(self.ui, 'generate_letters', side_effect=generate))
        self.mail = self.stack.enter_context(patch.object(self.ui, 'render_letter_actions'))
        self.api = self.stack.enter_context(patch('openai.OpenAI'))

    def render(self, prepare=False):
        self.st.reset_mock()
        self.st.button.return_value = prepare
        self.ui.render_analysis_run(self.run)
        self.api.assert_not_called()

    def test_manual_and_agent_reports_share_renderer_and_explicit_letters(self):
        for mode in ('manual', 'agent'):
            self.run['mode'] = mode
            with patch.object(self.ui, 'render_management_result') as display:
                self.render()
                display.assert_called_once_with(self.run['management_result'])
                self.st.button.assert_called_once_with('Подготовить письма', key='letters_' + self.run['run_id'], disabled=False)
        self.generate.assert_not_called()

    def test_scroll_to_report_is_one_shot_and_only_requested_by_open_button(self):
        self.st.selectbox.return_value = self.run['run_id']
        with patch.object(self.ui, 'list_runs', return_value=([self.run], [])):
            self.ui.render_archive(Path('unused'))
            self.st.html.assert_not_called()
            self.ui.open_report(self.run['run_id'])
            self.assertEqual(self.st.session_state['report_run_id'], self.run['run_id'])
            self.ui.render_archive(Path('unused'))
            self.st.html.assert_called_once()
            self.assertTrue(self.st.html.call_args.kwargs['unsafe_allow_javascript'])
            self.assertIn("getElementById('job-report-start')", self.st.html.call_args.args[0])
            self.assertNotIn('scroll_to_job_report', self.st.session_state)
            self.ui.render_archive(Path('unused'))
            self.st.html.assert_called_once()
        self.api.assert_not_called()

    def test_saved_letters_reopen_without_generation(self):
        self.render(prepare=True)
        self.generate.assert_called_once_with(self.run)
        for _ in range(3):
            self.render()
            self.st.button.assert_called_once_with('Сгенерировать письма заново',
                key='letters_regenerate_' + self.run['run_id'], disabled=True)
            self.mail.assert_called_with(self.run, self.letter_sets[self.run['run_id']])
        self.generate.assert_called_once()

    def test_letter_failure_leaves_original_report_untouched(self):
        original = deepcopy(self.run)
        self.generate.side_effect = RuntimeError('offline')
        self.render(prepare=True)
        self.assertEqual(self.run, original)
        self.assertIn('Результаты анализа сохранены', self.st.error.call_args.args[0])

    def test_corrupt_saved_letters_do_not_start_api(self):
        self.load.side_effect = ValueError('bad set')
        self.render(prepare=True)
        self.st.error.assert_called_once()
        self.generate.assert_not_called()

    def test_renderer_preserves_text_groups_projects_sorts_issues_and_hides_diagnostics(self):
        value = self.run['management_result']
        value['summary'] = 'Проверить v1 и unknown-version'
        low = deepcopy(value['projects'][0]['issues'][0])
        low.update(title='Low', priority='low')
        high = deepcopy(low)
        high.update(title='High', priority='high')
        value['projects'][0]['issues'] = [low, high]
        self.render()
        self.st.markdown.assert_any_call('Проверить Project 1 и unknown-version')
        headings = [c.args[0] for c in self.st.subheader.call_args_list]
        self.assertLess(headings.index('High'), headings.index('Low'))
        for project in value['projects']:
            self.assertIn(project['name'], headings)
        self.assertEqual(value['summary'], 'Проверить v1 и unknown-version')
        self.assertEqual([i['priority'] for i in value['projects'][0]['issues']], ['low', 'high'])
        self.st.expander.assert_not_called()

    def test_header_preserves_exact_request_and_legacy_missing_parameters(self):
        self.run.update(analysis_request='  Проверить сроки\nбез догадок  ', rag_mode='enabled')
        self.render()
        self.st.text.assert_any_call('Задача анализа: ' + self.run['analysis_request'])
        self.assertNotIn('Режим: Ручной', [call.args[0] for call in self.st.text.call_args_list])
        self.st.text.assert_any_call('Дата анализа: 2026-11-14')
        del self.run['analysis_request']
        del self.run['rag_mode']
        self.render()
        self.st.text.assert_any_call('Задача анализа не сохранена.')
        self.st.text.assert_any_call('Режим RAG: Не сохранён')
        self.run['analysis_request'] = ''
        self.render()
        self.st.text.assert_any_call('Стандартный анализ')

    def test_failed_report_does_not_offer_letters(self):
        self.run.update(status='failed', management_result=None)
        self.render()
        self.st.warning.assert_called_once()
        self.st.button.assert_not_called()


if __name__ == '__main__':
    unittest.main()
