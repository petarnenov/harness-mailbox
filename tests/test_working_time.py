"""Calendar, gating and managed-worker suspension without actual model calls."""

from dataclasses import asdict
from datetime import date, datetime, timezone
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import shlex
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

APP = Path(__file__).resolve().parents[1]
PLUGIN = APP / 'workspace/copilot-mailbox'
SCRIPTS = APP / 'workspace/.agents/skills/mailbox-orchestrator/scripts'
sys.path.insert(0, str(PLUGIN))
import team_schedule as controller
import working_time as policy


def utc(month, day, hour, minute=0):
    return datetime(2027, month, day, hour, minute, tzinfo=timezone.utc)


class WorkingTimeTests(unittest.TestCase):
    def test_calendar_boundaries_dst_weekends_and_bulgarian_holidays(self):
        plan = policy.Schedule(enabled=True)
        for timepoint, expected in [(utc(1, 4, 5, 59), False), (utc(1, 4, 6), True),
                                    (utc(1, 4, 10), False), (utc(1, 4, 11), True),
                                    (utc(1, 4, 15), False), (utc(7, 5, 5), True),
                                    (utc(1, 3, 8), False), (utc(9, 6, 8), False),
                                    (utc(12, 27, 8), False), (utc(12, 28, 8), False),
                                    (utc(4, 30, 8), False), (utc(5, 3, 8), False),
                                    (utc(11, 1, 8), True)]:
            with self.subTest(timepoint=timepoint):
                self.assertEqual(plan.active(timepoint), expected)
        self.assertIn(date(2027, 1, 1), policy.holidays(2027))
        self.assertFalse(policy.workday(date(2026, 1, 2)))
        self.assertFalse(policy.workday(date(2025, 12, 31)))

    def test_month_day_precedence_total_and_closed_day_override(self):
        plan = policy.Schedule(True, '08:00-12:00', {'2027-01': '09:00-11:00'},
                               {'2027-01-04': '10:00-11:00', '2027-01-05': 'off',
                                '2027-01-01': '08:00-12:00'})
        report = controller.summary(plan, '2027-01', utc(1, 4, 8))
        self.assertEqual([report['days'][i]['minutes'] for i in (0, 3, 4, 5)], [0, 60, 0, 120])
        self.assertEqual(report['total_minutes'], 18 * 120 + 60)
        self.assertEqual(report['state'], 'open')

    def test_cli_changes_and_validates_windows_without_overriding_days(self):
        parse = controller.parser().parse_args
        blank = policy.Schedule()
        plan = controller.update(blank, parse(['enable']))
        self.assertEqual(plan.windows, policy.DEFAULT)
        modified = controller.update(plan, parse(['set', '--day', '2027-01-04', '--windows', 'off']))
        self.assertEqual(modified.intervals(date(2027, 1, 4)), ())
        self.assertEqual(controller.update(modified, parse(['clear', '--day', '2027-01-04'])), plan)
        self.assertFalse(controller.update(modified, parse(['disable'])).enabled)
        for value in ('17:00-08:00', '08:00-12:00,11:59-13:00', '08:00-24:01', '8:00-12:00'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                policy.parse_windows(value)

    def test_invalid_records_fail_closed_and_never_reveal_raw_text(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertIsNone(policy.hold_reason(root))
            policy.write_private(root / policy.CONFIG, None)
            self.assertEqual(policy.hold_reason(root), policy.INVALID)
            policy.write_private(root / policy.CONFIG, asdict(policy.Schedule(True, months={'2027-01': 'off'})))
            self.assertEqual(policy.hold_reason(root, utc(1, 4, 8)), policy.CLOSED)
            (root / policy.CONFIG).unlink()
            (root / policy.CONFIG).symlink_to(root / 'missing')
            self.assertEqual(policy.hold_reason(root), policy.INVALID)

    def test_cli_gate_and_receive_hold_offhours_without_publish(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            today = datetime.now(timezone.utc).astimezone(controller.ZoneInfo(policy.ZONE)).date().isoformat()
            policy.write_private(root / policy.CONFIG, asdict(policy.Schedule(True, days={today: 'off'})))
            endpoint = '51f7d8ff-07d9-4faa-b5a3-2b5b0868e354'
            for action, flag in [('dispatch', '--task'), ('validate', '--message')]:
                result = subprocess.run([sys.executable, str(APP / 'dispatch_gate.py'), '--root', str(root),
                                         action, flag, 'absent', '--worker-id', endpoint],
                                        capture_output=True, text=True, timeout=5)
                self.assertIn(policy.CLOSED, result.stdout)
                self.assertNotEqual(result.returncode, 0)
            response = subprocess.run([sys.executable, str(SCRIPTS / 'receive.py'), '--root', str(root),
                                       '--endpoint', endpoint, '--active-goal'],
                                      check=True, capture_output=True, text=True, timeout=5)
            self.assertEqual(json.loads(response.stdout)['state'], 'paused')
            self.assertFalse((root / 'inbox').exists())

    @unittest.skipUnless(controller.supported(), 'Linux pidfd required')
    def test_signals_and_journal_on_real_disposable_processes(self):
        def wait_for(predicate):
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                if predicate():
                    return
                time.sleep(0.02)
            self.fail('Worker state did not settle')

        children = [subprocess.Popen(['sleep', '40']) for _ in range(3)]
        try:
            already_stopped, worker, outside = (child.pid for child in children)
            os.kill(already_stopped, signal.SIGSTOP)
            wait_for(lambda: controller.process_state(already_stopped)[0] == 'T')
            with tempfile.TemporaryDirectory() as folder, patch.object(
                    controller, 'worker_roots', return_value={already_stopped, worker}):
                root = Path(folder)
                held = controller.reconcile(root, 'test-boot', {}, True, {})
                self.assertEqual(list(held), [worker])
                self.assertEqual(controller.read_journal(root, 'test-boot'), held)
                wait_for(lambda: controller.process_state(worker)[0] == 'T')
                os.kill(worker, signal.SIGCONT)
                wait_for(lambda: controller.process_state(worker)[0] != 'T')
                controller.reconcile(root, 'test-boot', held, True, {})
                wait_for(lambda: controller.process_state(worker)[0] == 'T')
                self.assertEqual(controller.reconcile(root, 'test-boot', held, False, {}), {})
                wait_for(lambda: controller.process_state(worker)[0] != 'T')
                self.assertNotEqual(controller.process_state(outside)[0], 'T')
                self.assertEqual(controller.process_state(already_stopped)[0], 'T')
        finally:
            for child in children:
                child.kill()
                child.wait(timeout=3)

    def test_disable_can_recover_invalid_calendar_without_timezone_data(self):
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()), patch.object(
                controller, 'require_orchestrator'), patch.object(controller, 'ZoneInfo', side_effect=KeyError):
            root = Path(folder)
            policy.write_private(root / policy.CONFIG, {'broken': True})
            self.assertEqual(controller.main(['disable'], root), 0)
            self.assertFalse(policy.read_schedule(root).enabled)

    def test_freeze_defers_when_a_mailbox_transaction_is_in_progress(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with controller.coordinator_action.lock(root):
                with controller.freeze_lock(root) as locked:
                    self.assertFalse(locked)
            with controller.freeze_lock(root) as locked:
                self.assertTrue(locked)

    @unittest.skipUnless(controller.supported() and shutil.which('tmux'), 'Linux pidfd and tmux required')
    def test_installed_orchestrator_command_pauses_and_resumes_same_three_worker_processes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            subprocess.run(['sh', str(APP / 'scripts/prepare-team.sh'), str(root)],
                           check=True, capture_output=True, timeout=30)
            (root / 'projects.json').write_text('[]')
            socket = root / 'test.sock'

            def tmux(*args, check=True):
                return subprocess.run(['tmux', '-S', str(socket), '-f', '/dev/null', *args],
                                      capture_output=True, text=True, check=check, timeout=5).stdout.strip()

            title = 'copilot-mailbox-' + hashlib.sha256(os.fsencode(root)).hexdigest()[:16]
            try:
                coordinator = tmux('new-session', '-d', '-P', '-F', '#{pane_id}', '-s', title,
                                   '-n', 'orchestrator', '-c', str(root), 'sh')
            except subprocess.CalledProcessError as error:
                if 'Operation not permitted' in error.stderr:
                    self.skipTest('Sandbox does not permit tmux Unix sockets')
                raise
            try:
                controller.team_control.remember_socket(root, str(socket))
                token = 'a' * 32
                roles = ('claude', 'codex', 'copilot')
                tmux('set-option', '-t', title, '@mailbox_team_token', token)
                tmux('set-option', '-t', title, '@copilot_projects', ','.join(roles))

                def tag(pane, role):
                    pid = int(tmux('display-message', '-p', '-t', pane, '#{pane_pid}'))
                    for option, value in [('@mailbox_pane_token', token), ('@mailbox_initial_pid', str(pid)),
                                          ('@copilot_route', role)]:
                        tmux('set-option', '-p', '-t', pane, option, value)
                    return pid

                coordinator_pid = tag(coordinator, 'orchestrator')
                workers = []
                for role in roles:
                    pane = tmux('new-window', '-d', '-P', '-F', '#{pane_id}', '-t', title,
                                '-n', role, 'sh', '-c', 'sleep 120 & wait')
                    workers.append(tag(pane, role))
                outside = int(tmux('display-message', '-p', '-t',
                                   tmux('new-window', '-d', '-P', '-F', '#{pane_id}', '-t', title,
                                        '-n', 'outside', 'sleep', '120'), '#{pane_pid}'))
                os.kill(workers[0], signal.SIGSTOP)  # This is not a schedule-owned pause.
                env = dict(os.environ, HARNESS_MAILBOX_ROOT=str(root), HARNESS_MAILBOX_ROUTE='orchestrator',
                           TMUX_PANE=coordinator)
                entry = [sys.executable, str(root / 'team'), 'working-time']
                month = datetime.now(timezone.utc).astimezone(controller.ZoneInfo(policy.ZONE)).strftime('%Y-%m')
                def invoke(*args):
                    result = root / 'result.json'
                    result.unlink(missing_ok=True)
                    command = shlex.join(['env', f'HARNESS_MAILBOX_ROOT={root}',
                                          'HARNESS_MAILBOX_ROUTE=orchestrator', *entry, *args])
                    tmux('send-keys', '-t', coordinator, command + ' > ' + shlex.quote(str(result)), 'Enter')
                    wait_for(lambda: result.exists() and result.stat().st_size > 0)

                def wait_for(predicate):
                    until = time.monotonic() + 8
                    while time.monotonic() < until:
                        if predicate():
                            return
                        time.sleep(0.05)
                    self.fail('Worker state did not settle')

                self.assertNotEqual(subprocess.run([*entry, 'status'], env=env, capture_output=True,
                                                   timeout=5).returncode, 0)
                invoke('enable', '--month', month, '--windows', 'off')
                wait_for(lambda: all(controller.process_state(pid)[0] == 'T' for pid in workers))
                self.assertNotEqual(controller.process_state(outside)[0], 'T')
                self.assertNotEqual(controller.process_state(coordinator_pid)[0], 'T')
                locked_record = root / controller.JOURNAL
                self.assertNotIn(str(workers[0]), json.loads(locked_record.read_text())['held'])
                invoke('disable')
                wait_for(lambda: all(controller.process_state(pid)[0] != 'T' for pid in workers[1:]))
                self.assertEqual(controller.process_state(workers[0])[0], 'T')
                os.kill(workers[0], signal.SIGCONT)
                wait_for(lambda: not locked_record.exists())
            finally:
                tmux('kill-server', check=False)
