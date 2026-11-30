"""Exercise the shipped installer and installed runner across two UTC slots."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = Path('.agents/skills/mailbox-orchestrator/scripts')
ORCH = '30000000-0000-4000-8000-000000000001'
WORKER = '30000000-0000-4000-8000-000000000002'
REPLY = '30000000-0000-4000-8000-000000000003'
TWO_TICKS = """
from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
import sys
import status_round_runner as runner

root, orch, worker, reply_id = Path.cwd(), *sys.argv[1:]
status = runner.require_siblings()
assert Path(status.receive.__file__).resolve().parent == Path(runner.__file__).resolve().parent
first = datetime(2026,11,29,12,0,tzinfo=timezone.utc)
notify = lambda *a, **k: {'notification':'unconfirmed','wake':'unconfirmed','reason':'recipient_unavailable'}
assert runner.run_tick(root, orch, first, status, notify=notify)
[request_path] = list((root/'inbox/sample').glob('*.json'))
request = json.loads(request_path.read_text())
assert request['type'] == 'status_request'
reply = dict(request['expected_reply'], id=reply_id, status='working', task_ids=[],
             created_at='2026-11-29T12:02:00Z', summary='Synthetic status reply')
for key in ('task_id','blocker'): reply.pop(key)
(root/'inbox/orchestrator'/(reply_id+'.json')).write_text(json.dumps(reply))
second=first+timedelta(minutes=15)
assert runner.run_tick(root, orch, second, status, notify=notify)
records=[json.loads((root/'status-rounds'/t.strftime(runner.TICK_NAME_FORMAT)).read_text())
         for t in (first,second)]
print(json.dumps(records))
"""


class NextWorkInstallTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.scripts = self.root / SCRIPTS

    def install(self):
        result = subprocess.run(['sh', str(REPO / 'scripts/prepare-team.sh'), str(self.root)],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def installed(self, command, *args):
        return subprocess.run([sys.executable, '-B', '-c', command, *args],
                              cwd=self.root, env={'PYTHONPATH': str(self.scripts)},
                              text=True, capture_output=True, timeout=30)

    def two_ticks(self, scenario):
        for route in ('sample', 'orchestrator'):
            (self.root / 'inbox' / route).mkdir(parents=True)
        (self.root / 'sessions').mkdir()
        (self.root / 'sessions/worker.json').write_text(json.dumps({
            'role': 'worker', 'project': 'sample', 'session_id': WORKER}))
        (self.root / 'sessions/orchestrator.json').write_text(json.dumps({
            'role': 'orchestrator', 'session_id': ORCH}))
        (self.root / 'projects.json').write_text(json.dumps({'projects': [{'id': 'sample'}]}))
        result = self.installed(TWO_TICKS, ORCH, WORKER, REPLY)
        self.assertEqual((result.returncode, result.stderr), (0, ''), result.stderr)
        first, second = json.loads(result.stdout)
        self.assertEqual((first['errors'], second['errors']), ([], []))
        for tick in (first, second):
            self.assertEqual(tick['next_work']['reason'], 'no_active_goal')
        self.assertIsNone(first['collect'])
        [worker] = second['collect']['workers']
        self.assertEqual((worker['project'], worker['session_id'], worker['status'], worker['reply']),
                         ('sample', WORKER, 'working', f'inbox/orchestrator/{REPLY}.json'))
        self.assertEqual(second['previous_slot'], first['slot'])
        if os.environ.get('SHOW_NEXT_WORK_PROOF') == '1':
            print(json.dumps({'scenario': scenario, 'slots': [first['slot'], second['slot']],
                              'errors': [first['errors'], second['errors']], 'collected': worker}))

    def test_clean_install_is_repeatable_and_collects_previous_reply_on_second_slot(self):
        self.install()
        before = (self.scripts / 'receive.py').stat().st_mtime_ns
        self.install()
        self.assertEqual((self.scripts / 'receive.py').stat().st_mtime_ns, before)
        self.two_ticks('fresh_install')

    def test_upgrade_keeps_local_rules_and_original_script_but_loads_compatible_runtime(self):
        self.install()
        rules = [self.root / 'AGENTS.md', self.scripts.parent / 'SKILL.md']
        for rule in rules:
            rule.write_text(f'local synthetic customization: {rule.name}\n')
        installed = self.scripts / 'receive.py'
        legacy_source = installed.read_text().replace('def attach_context(', 'def legacy_context(')
        installed.write_text(legacy_source)
        check = self.installed("import status_round_runner as r; print(r.load_status_round() is None)")
        self.assertEqual((check.returncode, check.stdout.strip()), (0, 'True'))
        self.install()
        self.install()
        for rule in rules:
            self.assertEqual(rule.read_text(), f'local synthetic customization: {rule.name}\n')
        [backup] = list((self.root / '.team-runtime-backups').glob('*/receive.py'))
        self.assertEqual(backup.read_text(), legacy_source)
        self.assertEqual(installed.read_bytes(), (REPO / 'workspace' / SCRIPTS / 'receive.py').read_bytes())
        self.two_ticks('upgrade_legacy_receive')
