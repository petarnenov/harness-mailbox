"""Exercise the installed agent CLI from another directory without providers or Docker."""

import base64
import contextlib
import fcntl
import io
import json
import os
import runpy
import sys
from pathlib import Path
import subprocess
from datetime import datetime
from zoneinfo import ZoneInfo
import tempfile
import unittest
from unittest.mock import Mock, patch

APP = Path(__file__).resolve().parents[1]
SCRIPT = APP / 'workspace/harness-mailbox'
MISSING = '5584b43e-ea59-4681-90c9-92afa03ef709'


class InstalledCLI(unittest.TestCase):
    def setUp(self):
        fixture = tempfile.TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        self.base = Path(fixture.name)
        self.root = self.mailbox('first mailbox')
        self.home = self.base / 'home'
        self.bin = self.home / '.local/bin'
        self.bin.mkdir(parents=True)
        self.other_cwd = self.base / 'arbitrary cwd'
        self.other_cwd.mkdir()
        self.env = dict(os.environ, HOME=str(self.home), SHELL='/bin/bash',
                        PATH=f'{self.bin}:{os.environ["PATH"]}')
        for key in ('HARNESS_MAILBOX_ROOT', 'TEAM_SHELL_PATH', 'WSL_DISTRO_NAME'):
            self.env.pop(key, None)
        self.install()

    def mailbox(self, name):
        root = self.base / name
        root.mkdir()
        project = root / 'sample project'
        project.mkdir()
        skill = project / '.agents/skills/sample.loop/SKILL.md'
        skill.parent.mkdir(parents=True)
        skill.write_text('# Synthetic fixture\n')
        (root / 'projects.json').write_text(json.dumps({'projects': [{
            'id': 'demo', 'working_directory': str(project), 'repository_path': str(project),
        }]}))
        return root

    def install(self):
        result = subprocess.run(['make', 'install-cli', f'MAILBOX_ROOT={self.root}'], cwd=APP,
                                env=self.env, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.bin / 'harness-mailbox').resolve(), self.root / 'harness-mailbox')

    def cli(self, *args, **kwargs):
        return subprocess.run(['harness-mailbox', *args], cwd=self.other_cwd,
                              env=kwargs.pop('env', self.env), capture_output=True, text=True,
                              timeout=10, **kwargs)

    def json_call(self, *args, code=0, **kwargs):
        result = self.cli('--json', *args, **kwargs)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertEqual(result.stderr, '')
        payload = json.loads(result.stdout)
        self.assertEqual(payload['schema_version'], 1)
        self.assertEqual(payload['ok'], code == 0)
        return payload

    def test_installs_separately_and_preserves_a_conflicting_team_command(self):
        legacy = self.bin / 'team'
        legacy.write_text('#!/bin/sh\nprintf "legacy-team\\n"\n')
        legacy.chmod(0o755)
        self.install()
        completed = subprocess.run(['team'], env=self.env, cwd=self.other_cwd,
                                   check=True, capture_output=True, text=True)
        self.assertEqual(completed.stdout, 'legacy-team\n')
        self.assertIn('usage:', self.cli().stdout)

    def test_regular_team_install_continues_if_an_unrelated_cli_owns_the_name(self):
        conflict = self.bin / 'harness-mailbox'
        conflict.unlink()
        conflict.write_text('#!/bin/sh\nexit 0\n')
        conflict.chmod(0o755)
        result = subprocess.run(['sh', str(self.root / 'install-team.sh')], cwd=self.other_cwd,
                                env=self.env, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Skipped harness-mailbox', result.stderr)
        self.assertEqual((self.bin / 'team').resolve(), self.root / 'team')
        self.assertFalse(conflict.is_symlink())
        doctor = subprocess.run(['sh', str(self.root / 'install-team.sh'), '--check'], cwd=self.other_cwd,
                                env=self.env, capture_output=True, text=True, timeout=10)
        self.assertEqual(doctor.returncode, 0, doctor.stderr)
        self.assertIn('OK: team launcher and PATH', doctor.stdout)

    def test_cli_refresh_refuses_a_live_runner_and_path_conflict_before_writing(self):
        launcher = self.root / 'harness-mailbox'
        original = launcher.read_bytes()
        launcher.write_bytes(original + b'\n# installed version sentinel\n')
        lock = self.root / '.status-round-runner.lock'
        with lock.open('w') as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            busy = subprocess.run(['make', 'install-cli', f'MAILBOX_ROOT={self.root}'], cwd=APP,
                                  env=self.env, capture_output=True, text=True, timeout=10)
        self.assertNotEqual(busy.returncode, 0)
        self.assertIn('active mailbox team or runner', busy.stderr)
        self.assertTrue(launcher.read_bytes().endswith(b'# installed version sentinel\n'))

        conflict = self.bin / 'harness-mailbox'
        conflict.unlink()
        conflict.write_text('#!/bin/sh\nexit 0\n')
        conflict.chmod(0o755)
        result = subprocess.run(['make', 'install-cli', f'MAILBOX_ROOT={self.root}'], cwd=APP,
                                env=self.env, capture_output=True, text=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Another harness-mailbox command', result.stderr)
        self.assertTrue(launcher.read_bytes().endswith(b'# installed version sentinel\n'))

    def test_capabilities_and_all_declared_help_work_without_a_mailbox(self):
        result = subprocess.run([str(SCRIPT), 'capabilities'], cwd=self.other_cwd,
                                env=self.env, check=True, capture_output=True, text=True)
        catalog = json.loads(result.stdout)
        self.assertEqual(catalog['schema_version'], 1)
        specs = {tuple(item['argv']): item for item in catalog['commands']}
        self.assertTrue(specs[('orchestrator', 'dispatch')]['json'])
        self.assertFalse(specs[('team', 'reconnect')]['json'])
        self.assertEqual(specs[('team', 'working-time')]['context'], 'orchestrator_pane')
        for spec in specs.values():
            with self.subTest(spec=spec['argv']):
                help_result = subprocess.run([str(SCRIPT), *spec['help_argv']], env=self.env,
                                             capture_output=True, text=True)
                self.assertEqual(help_result.returncode, 0, help_result.stderr)
                self.assertTrue(help_result.stdout)

    def test_installed_task_stdin_and_explicit_mailbox_precedence(self):
        second = self.mailbox('second mailbox')
        subprocess.run(['sh', str(APP / 'scripts/prepare-team.sh'), str(second)], check=True,
                       capture_output=True, text=True, timeout=15)
        body = 'Check "$(touch forbidden)" only as description.\nUnicode: тест.\n'
        env = dict(self.env, HARNESS_MAILBOX_ROOT=str(self.root))
        payload = self.json_call('--mailbox', str(second), 'orchestrator', 'task', '--project',
                                 'demo', '-', env=env, input=body)['data']
        record = json.loads((second / 'tasks/demo' / (payload['id'] + '.json')).read_text())
        self.assertEqual(record['description'], body)
        self.assertFalse((self.root / 'tasks').exists())
        self.assertFalse((self.other_cwd / 'forbidden').exists())
        self.assertFalse((second / 'inbox').exists())

    def test_headless_start_forwards_argv_and_protects_interactive_modes(self):
        backend = self.root / 'copilot-mailbox/team'
        backend.write_text('#!/usr/bin/env python3\nimport json, sys\nprint(json.dumps(sys.argv[1:]))\n')
        backend.chmod(0o700)
        result = self.json_call('team', 'start', 'demo', '--objective', 'unchanged; literal',
                                '--orchestrator-harness', 'codex', '--worker-harness', 'copilot')
        self.assertEqual(result['data'], ['--new-team', '--detach', 'demo', '--objective', 'unchanged; literal',
                                          '--orchestrator-harness', 'codex', '--worker-harness', 'copilot'])
        result = self.json_call('team', 'start', '--attach', 'demo', code=2)
        self.assertEqual(result['error']['code'], 'interactive_required')
        attached = self.cli('team', 'start', '--attach', 'transition-status')
        self.assertEqual(json.loads(attached.stdout), ['--new-team', 'transition-status'])

    def test_machine_metadata_and_transition_status_are_json(self):
        for args in (('--version',), ('--help',), ('team', 'status', '--help'), ('orchestrator', 'task', '--help')):
            with self.subTest(args=args):
                self.assertIsInstance(self.json_call(*args)['data'], dict)
        self.assertEqual(self.json_call('team', 'transition-status')['data'], {'transition': None})
        journal = self.root / '.copilot-mailbox-transition.json'
        journal.write_text(json.dumps({'id': MISSING, 'phase': 'held'}))
        journal.chmod(0o600)
        self.assertEqual(self.json_call('team', 'transition-status')['data'],
                         {'transition': {'id': MISSING, 'phase': 'held'}})
        raw = self.cli('team', 'transition-status')
        self.assertEqual(raw.stdout.strip(), MISSING + ' held')

    def test_closed_calendar_blocks_initial_objectives_before_launch(self):
        day = datetime.now(ZoneInfo('Europe/Sofia')).date().isoformat()
        schedule = self.root / '.mailbox-working-time.json'
        schedule.write_text(json.dumps({'enabled': True, 'windows': '08:00-12:00', 'months': {}, 'days': {day: 'off'}}))
        schedule.chmod(0o600)
        tmux = self.bin / 'tmux'
        tmux.write_text('#!/bin/sh\ncase "$1" in has-session) exit 1 ;; esac\ntouch unexpected-tmux\nexit 9\n')
        tmux.chmod(0o755)
        options = ['--objective', 'must not run outside working time']
        managed = self.cli('team', 'start', 'demo', *options)
        self.assertNotEqual(managed.returncode, 0)
        self.assertIn('outside scheduled working time', managed.stderr)
        standalone = subprocess.run([str(self.root / 'copilot-mailbox/start'), 'orchestrator', *options],
                                    cwd=self.other_cwd, env=self.env, capture_output=True, text=True, timeout=10)
        self.assertNotEqual(standalone.returncode, 0)
        self.assertIn('outside scheduled working time', standalone.stderr)
        self.assertFalse((self.other_cwd / 'unexpected-tmux').exists())
        self.assertFalse((self.root / '.copilot-mailbox-orchestrator.lock').exists())

    def test_machine_errors_are_single_json_and_no_native_raw_stderr(self):
        payload = self.json_call('orchestrator', 'task', '--root', '/tmp', '--project', 'demo',
                                 'test', code=2)
        self.assertEqual(payload['error']['code'], 'invalid_arguments')
        payload = self.json_call('orchestrator', 'pause', '--endpoint', MISSING,
                                 '--state', 'active', code=2)
        self.assertEqual(payload['error']['code'], 'invalid_arguments')
        runner = self.root / '.agents/skills/mailbox-orchestrator/scripts/status_round_runner.py'
        runner.write_text('import sys\nprint("raw provider failed with SECRET", file=sys.stderr)\nsys.exit(9)\n')
        payload = self.json_call('orchestrator', 'status', code=9)
        self.assertEqual(payload['error']['code'], 'operation_failed')
        self.assertNotIn('SECRET', repr(payload))

    def test_machine_calls_real_gate_and_preserves_refusal(self):
        result = self.cli('--json', 'orchestrator', 'dispatch', '--task', 'missing', '--worker-id', MISSING)
        self.assertNotEqual(result.returncode, 0)
        output = json.loads(result.stdout)
        self.assertFalse(output['ok'])
        self.assertFalse(output['data']['allowed'])
        self.assertFalse((self.root / 'inbox').exists())


class ManagedLauncher(unittest.TestCase):
    def test_native_detach_does_not_require_tty_and_never_attaches(self):
        entry = APP / 'workspace/copilot-mailbox/team'
        namespace = runpy.run_path(str(entry))['main'].__globals__
        setup = Mock(return_value=('socket', '%1', 'identity'))
        attach = Mock()
        objective = 'Finish a synthetic task; this is text'
        with patch.dict(namespace, setup_team=setup, control={'attach': attach}), patch(
                'shutil.which', return_value='/fixture/tmux'), patch.object(
                sys, 'argv', [str(entry), 'demo', '--detach', '--objective', objective]), patch.object(
                sys, 'stdin', io.StringIO()), contextlib.redirect_stdout(io.StringIO()) as stdout:
            namespace['main']()
        self.assertEqual(json.loads(stdout.getvalue()), {'running': True, 'attached': False})
        self.assertEqual(setup.call_args.kwargs['objective'], objective)
        self.assertTrue(setup.call_args.args[4])  # an objective cannot be silently applied to an old team
        attach.assert_not_called()

    def test_objective_is_one_argument_to_new_coordinator_only(self):
        entry = APP / 'workspace/copilot-mailbox/team'
        namespace = runpy.run_path(str(entry))['create_team'].__globals__
        captured = []
        root = Path('/tmp/synthetic mailbox')
        objective = 'literal ~/path and $(command)\\;'

        def fake_tmux(*args, **kwargs):
            captured.append(args)
            return Mock(stdout={
                'new-session': '%1 /tmp/synthetic.sock',
                'show-options': '',
                'new-window': '%2',
            }.get(args[0], ''))

        role = namespace['RoleSettings']
        with patch.dict(namespace, tmux=fake_tmux, coordinator_running=Mock(return_value=False),
                        wait_for_members=Mock(), control={'remember_socket': Mock()}), patch(
                'shutil.which', return_value='/fixture/provider'):
            namespace['create_team'](root, root / 'copilot-mailbox' / 'start', 'fixture',
                                     ['demo'], {'demo': ('demo', 1)}, role('codex', None, None),
                                     role('claude', None, None), objective=objective)
        new_session = next(value for value in captured if value[0] == 'new-session')
        new_worker = next(value for value in captured if value[0] == 'new-window')
        encoded = next(arg for arg in new_session if arg.startswith('--objective-b64='))
        self.assertEqual(base64.urlsafe_b64decode(encoded.split('=', 1)[1]).decode(), objective)
        self.assertFalse(any(arg.endswith(';') for arg in new_session))
        self.assertFalse(any(arg.startswith('--objective') for arg in new_worker))
        team_token = next(args[-1] for args in captured if '@mailbox_team_token' in args)
        self.assertRegex(team_token, r'^[0-9a-f]{32}$')

        launch = namespace['launch_pane']
        observed = []
        launcher = root / 'copilot-mailbox' / 'start'
        fake_provider = {'main': lambda **kwargs: observed.extend(sys.argv)}
        arguments = new_session[new_session.index('--launch-pane'):]
        with patch.object(sys, 'argv', [str(entry), *arguments]), patch.dict(
                os.environ, {'TMUX_PANE': '%1'}), patch('runpy.run_path', return_value=fake_provider):
            launch(launcher)
        self.assertEqual(observed[:3], [str(launcher), 'orchestrator', '--objective=' + objective])
        self.assertIn('--harness', observed)
