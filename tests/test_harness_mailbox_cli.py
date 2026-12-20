"""Exercise the installed agent CLI from another directory without providers or Docker."""

import contextlib
import io
import json
import os
import runpy
import sys
from pathlib import Path
import subprocess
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
        self.assertEqual(result['data'], ['--detach', 'demo', '--objective', 'unchanged; literal',
                                          '--orchestrator-harness', 'codex', '--worker-harness', 'copilot'])
        result = self.json_call('team', 'start', '--attach', 'demo', code=2)
        self.assertEqual(result['error']['code'], 'interactive_required')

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
        objective = 'literal ~/path and $(command); no expansion'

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
        self.assertEqual(new_session[new_session.index('--objective') + 1], objective)
        self.assertNotIn('--objective', new_worker)
