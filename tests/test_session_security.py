"""Synthetic, offline regressions for output exposure and browser-session isolation."""
import json
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

os.environ['MODEL_PROVIDER'] = 'deterministic'

from fastapi.testclient import TestClient
import app as application

ROOT = Path(__file__).resolve().parents[1]


class SessionSecurityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        old_cwd = os.getcwd()
        self.addCleanup(os.chdir, old_cwd)
        os.chdir(self.tmp.name)
        Path('outputs/analyst/charts').mkdir(parents=True)
        Path('outputs/architect/charts').mkdir(parents=True)
        Path('outputs/cleaner/cleaned_files').mkdir(parents=True)
        Path('private/session_state').mkdir(parents=True)
        Path('templates').symlink_to(ROOT / 'templates', target_is_directory=True)
        Path('static').symlink_to(ROOT / 'static', target_is_directory=True)
        self.state_patch = patch.object(application, 'SESSION_STATE_DIR', 'private/session_state')
        self.state_patch.start()
        self.addCleanup(self.state_patch.stop)
        self.owner = TestClient(application.app)
        self.stranger = TestClient(application.app)

    def test_public_visualization_routes_never_expose_files(self):
        paths = [
            'analyst/charts/chart.html', 'analyst/charts/raw-data.html',
            'analyst/charts/chart.svg', 'analyst/charts/chart.png',
            'architect/charts/chart.html', 'architect/architecture_diagram.png',
            'cleaner/cleaned_files/raw.csv',
        ]
        for name in paths:
            # A permitted suffix does not prove a file is a safe visualization.
            Path('outputs', name).write_text('SYNTHETIC-RAW-DATA')
            for client in (self.owner, self.stranger):
                with self.subTest(path=name, client=client):
                    response = client.get('/outputs/' + name)
                    self.assertEqual(response.status_code, 404)
                    self.assertNotIn('SYNTHETIC-RAW-DATA', response.text)
        Path('outputs/analyst/charts/link.png').symlink_to(
            Path('outputs/cleaner/cleaned_files/raw.csv').resolve())
        self.assertEqual(self.stranger.get('/outputs/analyst/charts/link.png').status_code, 404)
        self.assertEqual(self.stranger.get('/outputs/analyst/charts/%2e%2e/%2e%2e/cleaner/cleaned_files/raw.csv').status_code, 404)

    def test_analysis_charts_and_reports_stay_in_owner_session(self):
        report = {'question': 'Synthetic question', 'direct_answer': 'OWNER-ONLY',
                  'charts': [{'title': 'Synthetic chart', 'primary': True,
                              'option': {'series': [{'type': 'bar', 'data': [1, 2]}]}}]}
        with patch.object(application, 'run_agentic_analysis_pipeline', return_value=report):
            response = self.owner.post('/analyze',
                files={'file': ('same.csv', b'amount\n1\n2\n', 'text/csv')},
                data={'question': 'Synthetic question'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['charts'][0]['option']['series'][0]['data'], [1, 2])
        self.assertIn('OWNER-ONLY', self.owner.get('/download-analysis-report').text)
        self.assertEqual(self.stranger.get('/download-analysis-report').status_code, 404)
        self.assertNotIn('OWNER-ONLY', self.stranger.get('/analysis-report').text)
        owner_path = response.json()['active_dataset']['path']
        self.assertIsNone(self.stranger.get('/shared-dataset').json()['shared_dataset'])
        self.assertEqual(self.stranger.post('/set-shared-dataset', data={'dataset_path': owner_path}).status_code, 400)
        self.assertEqual(self.stranger.post('/use-cleaned-for-analysis', data={'cleaned_file_path': owner_path}).status_code, 400)

    def test_identically_named_cleaner_uploads_have_private_downloads(self):
        for client, amount in [(self.owner, 11), (self.stranger, 22)]:
            response = client.post('/clean',
                files={'dataset': ('same.csv', f'customer_id,amount\n001,{amount}\n'.encode(), 'text/csv')})
            self.assertEqual(response.status_code, 200)
        first = self.owner.get('/download-cleaned-dataset')
        second = self.stranger.get('/download-cleaned-dataset')
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertIn('11', first.text)
        self.assertNotIn('22', first.text)
        self.assertIn('22', second.text)
        other_path = self.stranger.get('/shared-dataset').json()['shared_dataset']['path']
        self.assertEqual(self.owner.post('/set-shared-dataset', data={'dataset_path': other_path}).status_code, 400)

    def test_architecture_report_stays_in_owner_session(self):
        with patch.object(application, 'run_architect_pipeline', return_value={
            'data_contract': 'OWNER-ARCHITECTURE', 'mermaid_diagram': 'flowchart LR\n A --> B'
        }):
            response = self.owner.post('/design', data={'requirements': 'Synthetic architecture'})
        self.assertEqual(response.status_code, 200)
        self.assertIn('OWNER-ARCHITECTURE', self.owner.get('/download-architecture-report').text)
        self.assertEqual(self.stranger.get('/download-architecture-report').status_code, 404)
        self.assertNotIn('OWNER-ARCHITECTURE', self.stranger.get('/architecture-report').text)

    def test_session_responses_cannot_be_cached_between_users(self):
        for route in ['/analyst', '/analysis-report', '/shared-dataset', '/download-cleaned-dataset']:
            with self.subTest(route=route):
                response = self.owner.get(route)
                self.assertEqual(response.headers.get('cache-control'), 'no-store')

    def test_interrupted_session_write_preserves_last_good_state(self):
        request = SimpleNamespace(session={'session_id': '00000000-0000-4000-8000-000000000001'})
        application.save_session_state(request, {'shared_dataset': {'path': 'owner.csv'}})
        path = Path(application.session_state_path(request.session['session_id']))
        def interrupted(value, stream, **kwargs):
            stream.write('{')
            raise OSError('synthetic disk failure')
        with patch.object(application.json, 'dump', side_effect=interrupted):
            with self.assertRaises(OSError):
                application.save_session_state(request, {'shared_dataset': {'path': 'new.csv'}})
        self.assertEqual(json.loads(path.read_text())['shared_dataset']['path'], 'owner.csv')
        self.assertEqual(list(path.parent.iterdir()), [path])


if __name__ == '__main__':
    unittest.main()
