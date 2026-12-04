"""Factory watcher autostart: the team window and the watcher role of the launcher, with fake tmux and claude."""
import contextlib
import io
import importlib
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import runpy
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import textwrap
import unittest
import uuid
from unittest.mock import patch
import fcntl

import test_copilot_team as base
from test_copilot_team import is_watcher_window


PLUGIN = base.PLUGIN
WATCHER_SCRIPT = '.agents/skills/mailbox-orchestrator/scripts/watch_factory.py'
ALLOWED_TOOLS = (f'Bash({WATCHER_SCRIPT}:*),Bash(python3 {WATCHER_SCRIPT}:*),'
                 'Read,Glob,Grep,PushNotification')
WATCHER_ARGV = ['--allowedTools', ALLOWED_TOOLS, '--', '/loop 15m /mailbox-watcher']
WINDOW_FAILED = 'Could not start the factory watcher window.\n'
ALREADY_RUNNING = 'A factory watcher is already running in this mailbox.\n'


class WatcherWindowTests(base.TeamFixture):
    def new_team(self, *projects):
        code, errors, attached = self.invoke(*(projects or ('alpha',)))
        self.assertEqual(code, 0, errors)
        return errors, attached

    def lose_watcher(self):
        """The watcher process exited: its lock is released and its pane is gone."""
        self.server.release_watcher()
        for pane, (_, role) in list(self.server.panes.items()):
            if role == '' and pane != '%0':
                del self.server.panes[pane]
        self.server.calls.clear()

    def test_new_team_opens_one_watcher_window_with_exact_argv_cwd_and_environment(self):
        self.new_team('alpha', 'beta.v2')
        self.assertEqual(self.watcher_windows(), [self.expected_watcher_window()])
        window, = self.watcher_windows()
        self.assertEqual(window[window.index('-c') + 1], str(self.root))
        self.assertEqual(window[window.index('-n') + 1], 'watcher')

    def test_reconnect_opens_one_watcher_window_when_none_runs(self):
        self.new_team()
        self.lose_watcher()
        code, errors, attached = self.invoke('alpha', inside_tmux=True)
        self.assertEqual(code, 0, errors)
        self.assertEqual(self.watcher_windows(), [self.expected_watcher_window()])
        self.assertFalse(any(call[0] in ('new-session', 'kill-session') for call in self.server.calls))
        attached.assert_called_once()

    def test_held_watcher_lock_prevents_a_second_window_on_the_new_team_path(self):
        with (self.root / '.mailbox-watcher.lock').open('w') as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            self.assertEqual(self.new_team()[0], '')
        self.assertEqual(self.watcher_windows(), [])

    def test_held_watcher_lock_prevents_a_second_window_on_the_reconnect_path(self):
        self.new_team()
        self.server.calls.clear()
        code, errors, _ = self.invoke('alpha')
        self.assertEqual((code, errors), (0, ''))
        self.assertEqual(self.watcher_windows(), [])

    def test_reopening_the_team_many_times_leaves_one_watcher(self):
        self.new_team()
        for _ in range(3):
            code, errors, _ = self.invoke('alpha')
            self.assertEqual((code, errors), (0, ''))
        self.assertEqual(len(self.watcher_windows()), 1)
        self.assertEqual([role for _, role in self.server.panes.values() if role == ''], [''])

    def test_missing_claude_still_starts_selected_codex_watcher(self):
        code, errors, attached = self.invoke('alpha', '--orchestrator-harness', 'codex',
                                             '--worker-harness', 'codex', missing='claude')
        self.assertEqual((code, errors), (0, ''))
        self.assertEqual(self.watcher_windows(), [self.expected_watcher_window('codex')])
        attached.assert_called_once()

    def test_missing_claude_on_reconnect_restarts_copilot_watcher(self):
        self.new_team()
        self.lose_watcher()
        code, errors, attached = self.invoke('alpha', missing='claude')
        self.assertEqual((code, errors), (0, ''))
        self.assertEqual(self.watcher_windows(), [self.expected_watcher_window()])
        self.assertFalse(any(call[0] in ('new-session', 'kill-session') for call in self.server.calls))
        attached.assert_called_once()

    def assert_team_survives_failed_watcher_window(self):
        self.server.fail_watcher = True
        code, errors, attached = self.invoke('alpha')
        self.assertEqual((code, errors), (0, WINDOW_FAILED))
        self.assertFalse(any(call[0] == 'kill-session' for call in self.server.calls))
        self.assertEqual(sorted(role for _, role in self.server.panes.values() if role), ['alpha', 'orchestrator'])
        attached.assert_called_once()

    def test_tmux_failure_on_the_watcher_window_of_a_new_team_never_fails_or_rolls_back(self):
        self.assert_team_survives_failed_watcher_window()

    def test_tmux_failure_on_the_watcher_window_of_a_reconnect_never_fails_or_rolls_back(self):
        self.new_team()
        self.lose_watcher()
        self.assert_team_survives_failed_watcher_window()

    def test_unreadable_watcher_lock_never_fails_the_team(self):
        (self.root / '.mailbox-watcher.lock').symlink_to(self.root / 'projects.json')
        code, errors, attached = self.invoke('alpha')
        self.assertEqual((code, errors), (0, WINDOW_FAILED))
        self.assertEqual(self.watcher_windows(), [])
        attached.assert_called_once()

    def test_watcher_pane_is_not_a_roster_role(self):
        self.new_team('alpha', 'beta.v2')
        self.assertEqual(sorted(role for _, role in self.server.panes.values() if role),
                         ['alpha', 'beta.v2', 'orchestrator'])
        self.assertEqual(len(self.server.panes), 4)
        code, errors, _ = self.invoke('alpha')
        self.assertNotEqual(code, 0)
        self.assertIn('different team', errors)

    def test_missing_member_is_still_reported_with_a_watcher_present(self):
        self.new_team('alpha')
        worker = next(pane for pane, (_, role) in self.server.panes.items() if role == 'alpha')
        del self.server.panes[worker]
        self.server.calls.clear()
        code, errors, attached = self.invoke('alpha')
        self.assertNotEqual(code, 0)
        self.assertIn('A team member is missing', errors)
        self.assertFalse(any(call[0] in ('new-window', 'new-session', 'kill-session')
                             for call in self.server.calls))
        attached.assert_not_called()

    def test_launch_pane_for_the_watcher_sets_no_route_or_pane_pin(self):
        lock_descriptors = []
        with patch('os.set_inheritable', side_effect=lambda descriptor, _: lock_descriptors.append(descriptor)):
            code, errors, executed = self.invoke('--launch-pane', 'watcher', '--harness', 'claude',
                                                 inside_tmux=True, pane='%9')
        for descriptor in lock_descriptors:
            self.addCleanup(os.close, descriptor)
        self.assertEqual(code, 0, errors)
        self.assertEqual(len(lock_descriptors), 1)
        options = [call for call in self.server.calls if call[0] == 'set-option']
        self.assertFalse(any('@copilot_route' in call or '@mailbox_initial_pid' in call for call in options))
        tool, argv = executed.call_args.args
        self.assertEqual((tool, argv), ('claude', ['claude', *WATCHER_ARGV]))


FAKE_CLAUDE = '''#!{python}
import fcntl, json, os, sys
lock = os.open(os.path.join(os.environ['HARNESS_MAILBOX_ROOT'], '.mailbox-watcher.lock'), os.O_RDWR)
try:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    held = False
except BlockingIOError:
    held = True
keys = ('HARNESS_MAILBOX_ROOT', 'HARNESS_MAILBOX_CWD', 'HARNESS_MAILBOX_ROUTE', 'HARNESS_MAILBOX_WORKER_NUMBER',
        'HARNESS_MAILBOX_AGENT_PID', 'OTEL_RESOURCE_ATTRIBUTES', 'CLAUDE_CODE_ENABLE_TELEMETRY')
print(json.dumps({{'cwd': os.getcwd(), 'options': sys.argv[1:], 'lock_held': held, 'pid': os.getpid(),
                   'env': {{key: os.environ.get(key) for key in keys}}}}), flush=True)
'''
FAKE_TMUX = '''#!/bin/sh
printf '%s\\n' "$*" >> "$TMUX_LOG"
[ "$1" = display-message ] && echo "$PPID"
exit 0
'''


class SurvivingWatcherSessionTests(base.TeamFixture):
    def survive_through_the_watcher_pane_only(self):
        """The members exited and the orchestrator lock is gone; only the watcher pane keeps the session."""
        self.assertEqual(self.invoke('alpha')[0], 0)
        for pane, (_, role) in list(self.server.panes.items()):
            if role:
                del self.server.panes[pane]
        self.server.owner.close()
        self.server.owner = None
        self.server.calls.clear()

    def release_session(self, team):
        """What release_surviving_session does: the old session keeps its name no more."""
        self.released.append(team)
        self.server.projects = None

    def reopen(self):
        self.released = []
        previous = {'owned': {}, 'session': 'old'}
        with patch.dict(self.program.__globals__['control'],
                        {'managed_team': lambda *args, **kwargs: previous,
                         'release_surviving_session': self.release_session}):
            return self.invoke('alpha'), previous

    def test_reopening_a_team_that_survives_only_through_the_watcher_releases_it_and_starts_a_new_team(self):
        self.survive_through_the_watcher_pane_only()
        (code, errors, attached), previous = self.reopen()
        self.assertEqual((code, errors), (0, ''))
        self.assertEqual(self.released, [previous])
        self.assertEqual([call[0] for call in self.server.calls].count('new-session'), 1)
        self.assertEqual(sorted(role for _, role in self.server.panes.values() if role),
                         ['alpha', 'orchestrator'])
        attached.assert_called_once()

    def test_the_watcher_of_the_released_session_keeps_its_lock_and_no_second_watcher_window_opens(self):
        self.survive_through_the_watcher_pane_only()
        (code, errors, _), _ = self.reopen()
        self.assertEqual((code, errors), (0, ''))
        self.assertEqual(self.watcher_windows(), [])
        with (self.root / '.mailbox-watcher.lock').open('a') as probe:
            with self.assertRaises(BlockingIOError):
                fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)


class WatcherLauncherTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        base_directory = Path(directory.name).resolve()
        self.root = base_directory / 'mailbox with spaces'
        shutil.copytree(PLUGIN, self.root / 'copilot-mailbox')
        self.launcher = self.root / 'copilot-mailbox' / 'start'
        self.bin = base_directory / 'bin'
        self.bin.mkdir()
        self.install('claude', FAKE_CLAUDE.format(python=sys.executable))
        self.install('tmux', FAKE_TMUX)
        self.tmux_log = base_directory / 'tmux.log'
        self.environment = {'PATH': str(self.bin) + os.pathsep + os.defpath, 'TMUX_LOG': str(self.tmux_log)}

    def install(self, name, text):
        binary = self.bin / name
        binary.write_text(text, encoding='utf-8')
        binary.chmod(stat.S_IRWXU)

    def launch(self, *args, **environment):
        return subprocess.run([sys.executable, str(self.launcher), 'watcher', *args],
                              env={**self.environment, **environment}, capture_output=True, text=True,
                              timeout=10, check=False)

    def report(self, *args, **environment):
        result = self.launch(*args, **environment)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_watcher_runs_claude_in_the_mailbox_root_with_exactly_the_watcher_argv(self):
        report = self.report('--harness', 'claude')
        self.assertEqual(report['options'], WATCHER_ARGV)
        self.assertEqual(report['cwd'], str(self.root))
        self.assertEqual(report['env']['HARNESS_MAILBOX_ROUTE'], 'watcher')
        self.assertEqual(report['env']['HARNESS_MAILBOX_CWD'], str(self.root))
        self.assertIsNone(report['env']['HARNESS_MAILBOX_WORKER_NUMBER'])

    def test_model_and_effort_precede_the_watcher_prompt(self):
        report = self.report('--harness', 'claude', '--model', 'example', '--reasoning-effort', 'low')
        self.assertEqual(report['options'], ['--model', 'example', '--effort', 'low', *WATCHER_ARGV])

    def test_watcher_needs_no_registry_and_creates_no_route_directories(self):
        self.assertFalse((self.root / 'projects.json').exists())
        self.report('--harness', 'claude')
        for directory in ('inbox', 'outbox', 'archive'):
            self.assertFalse((self.root / directory / 'watcher').exists(), directory)
        self.assertEqual(sorted(path.name for path in self.root.iterdir()),
                         ['.mailbox-watcher.lock', 'copilot-mailbox'])

    def test_claude_process_holds_the_watcher_lock_through_exec(self):
        self.assertTrue(self.report('--harness', 'claude')['lock_held'])

    def test_second_launch_while_the_lock_is_held_exits_with_the_fixed_message(self):
        with (self.root / '.mailbox-watcher.lock').open('w') as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            result = self.launch('--harness', 'claude')
        self.assertEqual((result.returncode, result.stdout, result.stderr), (1, '', ALREADY_RUNNING))

    def test_orchestrator_lock_does_not_block_the_watcher(self):
        with (self.root / '.copilot-mailbox-orchestrator.lock').open('w') as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            self.assertTrue(self.report('--harness', 'claude')['lock_held'])

    def test_watcher_takes_no_objective_or_projects_on_any_harness(self):
        for harness in ('claude', 'copilot', 'codex'):
            for args in (('--objective', 'ship'), ('--project', 'alpha'), ('alpha',)):
                with self.subTest(harness=harness, args=args):
                    result = self.launch('--harness', harness, *args)
                    self.assertEqual((result.returncode, result.stdout), (2, ''))
                    self.assertTrue(result.stderr.strip())
                    self.assertFalse((self.root / '.mailbox-watcher.lock').exists())

    def test_non_claude_reporter_exec_inherits_lock_and_releases_it_on_exit(self):
        script = self.root / WATCHER_SCRIPT
        script.parent.mkdir(parents=True)
        script.write_text("""
import fcntl, json, os
def load_incidents(root):
    return []
class WatchError(Exception):
    pass
class Services:
    pass
class Parser:
    def parse_args(self, argv):
        return argv
def build_parser():
    return Parser()
def watcher_fields(root, services):
    return {'running': False}
def newest_watch_run(root):
    return None
def execute(argv, services):
    if argv[-1] == 'start':
        with open(os.path.join(os.environ['HARNESS_MAILBOX_ROOT'], '.mailbox-watcher.lock')) as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                held = False
            except BlockingIOError:
                held = True
        print(json.dumps({'held': held, 'pid': os.getpid(), 'cwd': os.getcwd(),
                          'route': os.environ['HARNESS_MAILBOX_ROUTE']}), flush=True)
        raise SystemExit(0)
""", encoding='utf-8')
        for harness in ('copilot', 'codex'):
            with self.subTest(harness=harness):
                result = self.launch('--harness', harness, TMUX_PANE='%9')
                self.assertEqual(result.returncode, 0, result.stderr)
                report = json.loads(result.stdout.splitlines()[-1])
                self.assertTrue(report['held'])
                self.assertEqual(report['cwd'], str(self.root))
                self.assertEqual(report['route'], 'watcher')
                self.assertIn(f"@mailbox_agent_pid {report['pid']}",
                              self.tmux_log.read_text(encoding='utf-8'))
                with (self.root / '.mailbox-watcher.lock').open('a') as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    duplicate = self.launch('--harness', harness)
                    self.assertEqual(duplicate.returncode, 1)
                    self.assertEqual(duplicate.stdout, '')
                self.assertFalse((self.root / 'inbox').exists())

    def test_non_claude_reporter_starts_one_real_detached_journal_and_releases_locks(self):
        script = self.root / WATCHER_SCRIPT
        script.parent.mkdir(parents=True)
        source = PLUGIN.parent / Path(WATCHER_SCRIPT).parent
        for name in ('watch_factory.py', 'mailbox_layout.py'):
            shutil.copy2(source / name, script.parent / name)
        (self.root / 'projects.json').write_text('{"projects":[]}', encoding='utf-8')
        # Force the real journal to report unknown without probing any network.
        dashboard = self.root / 'dashboard'
        dashboard.mkdir()
        (dashboard / 'dispatch_gate.py').write_text('', encoding='utf-8')
        (dashboard / 'context_graph.py').write_text('', encoding='utf-8')
        (dashboard / 'server.py').write_text('raise ImportError("synthetic missing dashboard")',
                                             encoding='utf-8')

        def journal(command):
            result = subprocess.run([sys.executable, str(script), '--root', str(self.root), command],
                                    env=self.environment, capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout

        process = subprocess.Popen([sys.executable, str(self.launcher), 'watcher', '--harness', 'codex'],
                                   env=self.environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 10
            while not list((self.root / 'watch-runs').glob('*.json')):
                self.assertIsNone(process.poll(), 'reporter exited before journal tick')
                self.assertLess(time.monotonic(), deadline, 'journal failed to tick')
                time.sleep(0.05)
            run, = (self.root / 'watch-runs').glob('*.json')
            record = json.loads(run.read_text(encoding='utf-8'))
            status = json.loads(journal('status'))
            self.assertEqual(record['status'], 'unknown')
            self.assertTrue(status['running'])
            self.assertNotEqual(status['pid'], process.pid)
            self.assertEqual(status['last_slot'], record['slot'])
            self.assertEqual(journal('start'), 'running\n')
            self.assertEqual(json.loads(journal('status'))['pid'], status['pid'])
            duplicate = self.launch('--harness', 'copilot')
            self.assertEqual(duplicate.returncode, 1)
            self.assertEqual(duplicate.stdout, '')
            self.assertEqual(json.loads(journal('status'))['pid'], status['pid'])
        finally:
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
            # The only process stopped is the journal bound to this fixture's lock.
            journal('stop')
        self.assertFalse(json.loads(journal('status'))['running'])
        for lock_name in ('.mailbox-watcher.lock', '.watch-factory.lock'):
            with (self.root / lock_name).open('a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_missing_reporter_module_fails_cleanly_and_releases_lock(self):
        for harness in ('copilot', 'codex'):
            with self.subTest(harness=harness):
                result = self.launch('--harness', harness)
                self.assertEqual(result.returncode, 1)
                self.assertNotIn('Traceback', result.stderr)
                self.assertIn('make setup', result.stderr)
                with (self.root / '.mailbox-watcher.lock').open('a') as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_missing_claude_executable_reports_a_fixed_message(self):
        (self.bin / 'claude').unlink()
        result = self.launch('--harness', 'claude')
        self.assertEqual((result.returncode, result.stderr),
                         (1, 'Claude Code could not start. Check the installation.\n'))

    def test_telemetry_role_is_watcher_when_the_mailbox_opted_in(self):
        (self.root / 'telemetry').mkdir()
        attributes = self.report('--harness', 'claude')['env']['OTEL_RESOURCE_ATTRIBUTES']
        self.assertEqual(attributes, 'mailbox.project=watcher,mailbox.role=watcher')
        self.assertEqual(self.report('--harness', 'claude')['env']['CLAUDE_CODE_ENABLE_TELEMETRY'], '1')

    def test_no_telemetry_without_the_opt_in_directory(self):
        env = self.report('--harness', 'claude')['env']
        self.assertIsNone(env['OTEL_RESOURCE_ATTRIBUTES'])
        self.assertIsNone(env['CLAUDE_CODE_ENABLE_TELEMETRY'])

    def test_telemetry_roles_stay_distinct_for_every_participant(self):
        (self.root / 'telemetry').mkdir()
        telemetry = runpy.run_path(str(self.launcher))['telemetry_environment']
        roles = {'watcher': telemetry({}, self.root, 'watcher', False, '1', True),
                 'orchestrator': telemetry({}, self.root, 'orchestrator', False, '1'),
                 'worker': telemetry({}, self.root, 'alpha', True, '2')}
        for role, environment in roles.items():
            with self.subTest(role):
                attributes = environment['OTEL_RESOURCE_ATTRIBUTES'].split(',')
                self.assertIn('mailbox.role=' + role, attributes)
        self.assertNotIn('mailbox.role=watcher', roles['orchestrator']['OTEL_RESOURCE_ATTRIBUTES'])
        self.assertNotIn('mailbox.role=watcher', roles['worker']['OTEL_RESOURCE_ATTRIBUTES'])

    def test_watcher_pane_is_marked_so_team_stop_finds_it(self):
        report = self.report('--harness', 'claude', TMUX_PANE='%9')
        logged = self.tmux_log.read_text(encoding='utf-8').splitlines()
        self.assertEqual(logged[-1], ' '.join([
            'set-option -p -t %9 @mailbox_root', str(self.root), ';',
            'set-option -p -t %9 @mailbox_agent_pid', str(report['pid'])]))
        self.assertFalse(any('@copilot_route' in line for line in logged))


class ReporterTests(unittest.TestCase):
    SLOT = '2026-12-04T12:00:00Z'

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        scripts = self.root / Path(WATCHER_SCRIPT).parent
        source = PLUGIN.parent / Path(WATCHER_SCRIPT).parent
        scripts.mkdir(parents=True)
        for module in ('watch_factory.py', 'mailbox_layout.py'):
            shutil.copy2(source / module, scripts / module)
        with patch.object(sys, 'path', [str(scripts), *sys.path]), patch.dict(sys.modules):
            sys.modules.pop('watch_factory', None)
            sys.modules.pop('mailbox_layout', None)
            self.watcher = importlib.import_module('watch_factory')
        self.program = runpy.run_path(str(PLUGIN / 'watcher_reporter.py'))

    def record(self, path, data):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(data), encoding='utf-8')

    def open_incident(self, number):
        identity = str(uuid.UUID(int=number))
        self.record(f'incidents/{identity}/opened.json', {
            'type': 'incident_opened', 'id': identity, 'detector': 'dashboard_unreachable',
            'subject': 'dashboard', 'first_seen': self.SLOT, 'anomaly_since': self.SLOT,
            'cause': 'untrusted cause', 'evidence': {'secret': 'synthetic private evidence'},
        })
        return identity

    def resolve(self, identity, **overrides):
        self.record(f'incidents/{identity}/resolved.json', {
            'type': 'incident_resolved', 'id': identity, 'resolved_at': '2026-12-04T12:15:00Z',
            'duration_minutes': 15, 'detector': 'dashboard_unreachable',
            'subject': 'dashboard', 'first_seen': self.SLOT, 'anomaly_since': self.SLOT,
            'last_seen': self.SLOT, **overrides,
        })

    def run_reporter(self, transitions, statuses=None):
        output = io.StringIO()
        chunks = []
        pending = iter(transitions)

        class EndChecks(Exception):
            pass

        def advance(seconds):
            self.assertEqual(seconds, 900)
            chunks.append(output.getvalue())
            output.seek(0)
            output.truncate()
            try:
                change = next(pending)
            except StopIteration:
                raise EndChecks
            change()

        watcher = self.watcher
        services = watcher.Services(clock=lambda: datetime(2026, 12, 4, 13, tzinfo=timezone.utc))
        with (patch.object(sys, 'path', list(sys.path)),
              patch.object(sys, 'dont_write_bytecode', True),
              patch.dict(sys.modules, {'watch_factory': watcher}),
              patch.object(watcher, 'execute', return_value='started') as command,
              patch.object(watcher, 'watcher_fields', side_effect=statuses or
                           [{'running': True}] * (len(transitions) + 1)),
              patch.object(watcher, 'Services', return_value=services),
              patch('time.sleep', side_effect=advance), contextlib.redirect_stdout(output)):
            with self.assertRaises(EndChecks):
                self.program['report_watcher'](self.root)
        calls = [call.args[0].command for call in command.call_args_list]
        return chunks, calls

    def test_open_resolved_between_checks_and_historical_incidents_are_reported_once(self):
        historical = self.open_incident(1)
        self.resolve(historical)
        current = self.open_incident(2)
        between = str(uuid.UUID(int=3))

        def transition():
            self.resolve(current)
            self.resolve(self.open_incident(3))

        chunks, calls = self.run_reporter([lambda: None, transition, lambda: None])
        self.assertEqual(calls, ['start'])
        reports = []
        for chunk in chunks:
            self.assertNotIn(historical, chunk)
            self.assertNotIn('synthetic private evidence', chunk)
            self.assertNotIn('untrusted cause', chunk)
            reports.append([json.loads(line[line.index('{'):]) for line in chunk.splitlines() if '{' in line])
        self.assertEqual([[item['идентификатор'] for item in batch] for batch in reports],
                         [[current], [], [current, between, between], []])
        opened = reports[0][0]
        self.assertEqual(opened['проблем'], 'Таблото е недостъпно')
        self.assertEqual(opened['обект'], 'dashboard')
        self.assertEqual(opened['от'], self.SLOT)
        self.assertEqual(opened['доказателство'], f'incidents/{current}/opened.json')
        self.assertTrue(opened['отговорник'])
        for closing in (reports[2][0], reports[2][2]):
            self.assertEqual(closing['продължителност в минути'], 15)
            self.assertEqual(closing['до'], '2026-12-04T12:15:00Z')

    def test_resolution_reports_fixed_cause_not_untrusted_record_text(self):
        self.slot(13 * 60, 'ok')
        identity = self.open_incident(1)
        chunks, _ = self.run_reporter([lambda: self.resolve(identity, cause='untrusted resolution cause')])
        closing, = [json.loads(line[line.index('{'):]) for line in chunks[1].splitlines() if '{' in line]
        self.assertEqual(closing['идентификатор'], identity)
        self.assertTrue(closing['причина'].strip())
        self.assertNotIn('untrusted', closing['причина'])
        self.assertNotEqual(closing['причина'], closing['проблем'])

    def test_invalid_historical_resolution_does_not_hide_open_incident(self):
        identities = []
        for number, invalid in enumerate((
            {'duration_minutes': 999}, {'duration_minutes': True},
            {'resolved_at': 'invalid'}, {'subject': 'different'},
            {'detector': 'task_orphaned'}, {'last_seen': '2026-12-04T12:30:00Z'},
            {'type': 'other'}, {'id': str(uuid.UUID(int=999))},
        ), start=1):
            identity = self.open_incident(number)
            self.resolve(identity, **invalid)
            identities.append(identity)
        chunks, _ = self.run_reporter([lambda: None])
        records = [json.loads(line[line.index('{'):]) for line in chunks[0].splitlines() if '{' in line]
        self.assertCountEqual([record['идентификатор'] for record in records], identities)
        self.assertTrue(all(record['доказателство'].endswith('/opened.json') for record in records))
        self.assertEqual(chunks[1], '')

    def test_subject_control_characters_are_not_printed_raw(self):
        identity = self.open_incident(1)
        path = self.root / 'incidents' / identity / 'opened.json'
        record = json.loads(path.read_text(encoding='utf-8'))
        record['subject'] = 'worker\x1b[31m\u202e\nother'
        path.write_text(json.dumps(record), encoding='utf-8')
        chunks, _ = self.run_reporter([])
        self.assertNotIn('\x1b', chunks[0])
        self.assertNotIn('\u202e', chunks[0])
        report, = [json.loads(line[line.index('{'):]) for line in chunks[0].splitlines() if '{' in line]
        self.assertEqual(report['идентификатор'], identity)
        self.assertIn('worker', report['обект'])
        self.assertIn('other', report['обект'])

    def test_unreadable_status_does_not_prevent_incident_reporting_or_repeat_warning(self):
        identity = self.open_incident(1)
        chunks, calls = self.run_reporter([lambda: None, lambda: None],
            [OSError('synthetic private error'), OSError('synthetic private error'), {'running': True}])
        self.assertEqual(calls, ['start'])
        self.assertIn(identity, chunks[0])
        self.assertNotIn('synthetic private error', ''.join(chunks))
        self.assertEqual(chunks[1], '')
        self.assertTrue(chunks[2].strip())

    def slot(self, minute, status):
        hour, minute = divmod(minute, 60)
        timestamp = f'2026-12-04T{hour:02d}:{minute:02d}:00Z'
        self.record(f'watch-runs/20261204T{hour:02d}{minute:02d}00Z.json',
                    {'type': 'watch_run', 'slot': timestamp, 'status': status})

    def test_missing_heartbeat_is_distinct_from_healthy_and_stale(self):
        chunks, calls = self.run_reporter([
            lambda: None,
            lambda: self.slot(13 * 60, 'ok'),
        ])
        # Missing heartbeat is reported once and arrival of a real slot is a
        # distinct state transition, even if the process was running all along.
        self.assertTrue(chunks[0].strip())
        self.assertTrue(chunks[2].strip())
        self.assertIn('2026-12-04T13:00:00Z', chunks[2])
        self.assertEqual(chunks[1], '')

    def test_stopped_and_stale_restart_but_blind_warning_is_not_repeated(self):
        self.slot(12 * 60, 'ok')
        chunks, calls = self.run_reporter([
            lambda: self.slot(12 * 60 + 45, 'unknown'),
            lambda: None,
            lambda: self.slot(13 * 60, 'ok'),
            lambda: None,
        ], [{'running': True}, {'running': True}, {'running': True},
            {'running': True}, {'running': False}])
        self.assertEqual(calls, ['start', 'start'])
        self.assertTrue(chunks[0].strip())
        self.assertTrue(chunks[1].strip())
        self.assertEqual(chunks[2:4], ['', ''])
        self.assertTrue(chunks[4].strip())



if __name__ == '__main__':
    unittest.main()
