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


class InstalledMailbox(unittest.TestCase):
    """A prepared mailbox with its CLI installed for a throwaway home."""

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


class InstalledCLI(InstalledMailbox):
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

    def test_hook_group_creates_reports_and_removes_the_installed_arguslog_hook(self):
        created = self.json_call('hook', 'create')['data']
        self.assertRegex(created['address'], r'^http://host\.docker\.internal:\d+/hook/[A-Za-z0-9_-]{43}$')
        self.assertFalse(created['running'])
        self.assertEqual(self.json_call('hook', 'create')['data']['address'], created['address'])
        status = self.json_call('hook', 'status')['data']
        self.assertEqual((status['created'], status['running'], status['projects']), (True, False, ['demo']))
        self.assertNotIn(created['address'].rsplit('/', 1)[1], json.dumps(status))
        self.assertEqual(self.json_call('hook', 'remove')['data'], {'removed': True})
        self.assertFalse((self.root / '.arguslog-hook/settings.json').exists())

    def test_hook_group_lists_three_commands_and_refuses_others_and_a_second_root(self):
        catalog = json.loads(self.cli('capabilities').stdout)
        self.assertEqual({item['argv'][1] for item in catalog['commands'] if item['argv'][0] == 'hook'},
                         {'create', 'status', 'remove'})
        for args in (('hook', 'run'), ('hook', 'start'), ('hook', 'create', '--root', '/tmp'),
                     ('hook', 'create', '--ro=/tmp')):
            with self.subTest(args=args):
                self.assertEqual(self.json_call(*args, code=2)['error']['code'], 'invalid_arguments')
        self.assertFalse((self.root / '.arguslog-hook').exists())

    def test_readme_and_env_example_describe_the_hook_settings(self):
        readme = (APP / 'README.md').read_text(encoding='utf-8')
        section = readme[readme.index('## Arguslog hook'):readme.index('## Delivery package')]
        for text in ('ARGUSLOG_PAT', 'harness-mailbox hook create', 'webhook', 'error` and `fatal`',
                     'pause of 0', 'HARNESS_MAILBOX_CLAUDE_CHANNEL=1'):
            with self.subTest(text):
                self.assertIn(text, section)
        example = (APP / '.env.example').read_text(encoding='utf-8')
        for name in ('ARGUSLOG_PAT=', 'ARGUSLOG_API_URL='):
            self.assertIn('\n' + name + '\n', example)
        self.assertIn('.arguslog-hook', (APP / '.gitignore').read_text(encoding='utf-8'))

    def test_machine_calls_real_gate_and_preserves_refusal(self):
        result = self.cli('--json', 'orchestrator', 'dispatch', '--task', 'missing', '--worker-id', MISSING)
        self.assertNotEqual(result.returncode, 0)
        output = json.loads(result.stdout)
        self.assertFalse(output['ok'])
        self.assertFalse(output['data']['allowed'])
        self.assertFalse((self.root / 'inbox').exists())


class CommandRouting(InstalledMailbox):
    """The entry point in this process: what it prints and what it would execute."""

    def setUp(self):
        super().setUp()
        self.program = runpy.run_path(str(SCRIPT))['main'].__globals__
        for context in (patch.dict(os.environ, self.env, clear=True), patch.object(sys, 'path', list(sys.path))):
            context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)
        self.mailbox_root = self.root.resolve()

    def run_main(self, *args, stream=io.StringIO):
        out, err = stream(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                status = self.program['main'](list(args))
            except SystemExit as exit_:
                status = exit_.code
        return status or 0, out.getvalue(), err.getvalue()

    def executed(self, *args):
        with patch.object(os, 'execv') as execv:
            self.run_main('--mailbox', str(self.root), *args)
        execv.assert_called_once()
        return execv.call_args.args[1]

    def script_command(self, script, *args):
        path = self.mailbox_root / '.agents/skills/mailbox-orchestrator/scripts' / script
        return [sys.executable, '-B', str(path), '--root', str(self.mailbox_root), *args]

    def test_hook_commands_run_the_installed_script_on_the_selected_mailbox(self):
        for command in ('create', 'status', 'remove'):
            with self.subTest(command=command):
                self.assertEqual(self.executed('hook', command),
                                 self.script_command('arguslog_hook.py', command))

    def test_orchestrator_commands_forward_their_arguments(self):
        self.assertEqual(self.executed('orchestrator', 'pause', '--endpoint', MISSING),
                         self.script_command('status_round_runner.py', 'wake-control', '--state', 'paused',
                                             '--endpoint', MISSING))
        self.assertEqual(self.executed('orchestrator', 'task', '--project', 'demo', '--', '--root'),
                         self.script_command('new_task.py', '--project', 'demo', '--', '--root'))
        status, _, err = self.run_main('--mailbox', str(self.root), 'orchestrator', 'resume', '--sta', 'paused')
        self.assertEqual((status, err), (2, self.program['USAGE'] + '\n'))

    def test_team_commands_forward_to_the_installed_launcher(self):
        team = str(self.mailbox_root / 'copilot-mailbox/team')
        self.assertEqual(self.executed('team', 'start', 'demo'), [team, '--new-team', '--detach', 'demo'])
        self.assertEqual(self.executed('team', 'transition-status'), [team, 'transition-status'])
        self.assertEqual(self.executed('team', 'ui'),
                         [str(SCRIPT.parent / 'team'), '--mailbox', str(self.mailbox_root)])
        status, _, _ = self.run_main('--mailbox', str(self.root), 'team', 'start', '--attach', '--detach', 'demo')
        self.assertEqual(status, 2)

    def test_standalone_orchestrator_needs_a_terminal(self):
        with patch.object(sys, 'stdin', io.StringIO()):
            status, _, err = self.run_main('--mailbox', str(self.root), 'orchestrator', 'start')
        self.assertEqual((status, err),
                         (1, 'Standalone orchestrator startup requires an interactive terminal.\n'))
        terminal = Mock(isatty=Mock(return_value=True))
        with patch.object(sys, 'stdin', terminal):
            command = self.executed('orchestrator', 'start')
        self.assertEqual(command, [str(self.mailbox_root / 'copilot-mailbox/start'), 'orchestrator'])

    def test_help_catalog_and_refusals_need_no_mailbox(self):
        self.assertIn('usage:', self.run_main()[1])
        catalog = json.loads(self.run_main('capabilities')[1])
        for spec in catalog['commands']:
            with self.subTest(spec=spec['argv']):
                self.assertIn(' '.join(spec['argv']), self.run_main(*spec['help_argv'])[1])
                self.assertTrue(json.loads(self.run_main('--json', *spec['help_argv'])[1])['ok'])
        for args in (('capabilities', 'extra'), ('team', 'status', 'extra'), ('unknown',)):
            with self.subTest(args=args):
                status, out, _ = self.run_main('--json', *args)
                self.assertEqual((status, json.loads(out)['error']['code']), (2, 'invalid_arguments'))
        status, out, _ = self.run_main('--json', 'team', 'ui')
        self.assertEqual((status, json.loads(out)['error']['code']), (2, 'interactive_required'))
        self.assertIn('1.0.0', json.loads(self.run_main('--json', '--version')[1])['data']['text'])

    def test_unavailable_mailbox_gives_one_fixed_line(self):
        missing = str(self.base / 'private missing mailbox')
        line = self.program['UNAVAILABLE']
        self.assertEqual(self.run_main('--mailbox', missing, 'hook', 'status'), (1, '', line + '\n'))
        status, out, _ = self.run_main('--json', '--mailbox', missing, 'hook', 'status')
        self.assertEqual((status, json.loads(out)['error']),
                         (1, {'code': 'operation_unavailable', 'message': line}))

    def test_machine_result_of_a_script_is_validated(self):
        cases = {'valid': (0, '{"state": "x"}', 0, None), 'not json': (0, 'raw', 1, 'invalid_response'),
                 'not finite': (0, '{"a": NaN}', 1, 'invalid_response'),
                 'failed': (3, '', 3, 'operation_failed'), 'signalled': (-9, '', 137, 'operation_failed')}
        for name, (code, stdout, expected, error) in cases.items():
            with self.subTest(name), patch.object(
                    subprocess, 'run', return_value=subprocess.CompletedProcess([], code, stdout, 'SECRET')):
                status, out, _ = self.run_main('--json', '--mailbox', str(self.root), 'hook', 'status')
                self.assertEqual((status, json.loads(out).get('error', {}).get('code')), (expected, error))
                self.assertNotIn('SECRET', out)

    def team_call(self, snapshot, *args, confirmed=True, tty=False):
        sys.path.insert(0, str(SCRIPT.parent / 'copilot-mailbox'))
        import team_control
        import team_stop
        import team_ui_data

        def stop_managed(root, managed, role=None, before_stop=None):
            if before_stop:
                before_stop()

        class Output(io.StringIO):
            def isatty(self):
                return tty

        terminal = Mock(isatty=Mock(return_value=tty))
        with patch('shutil.which', return_value='/fixture/tmux'), \
                patch.object(team_control, 'managed_team', return_value=snapshot), \
                patch.object(team_control, 'stop_managed', side_effect=stop_managed), \
                patch.object(team_stop, 'run_background_stops', return_value=confirmed), \
                patch.object(team_ui_data, 'reconnect') as reconnect, \
                patch.object(sys, 'stdin', terminal):
            return (*self.run_main('--mailbox', str(self.root), 'team', *args, stream=Output), reconnect)

    def test_team_status_and_stop_report_the_managed_team(self):
        snapshot = {'panes': {'orchestrator': '%1'}, 'projects': ['demo']}
        status, out, _, _ = self.team_call(snapshot, 'status')
        self.assertEqual(json.loads(out), {'running': True, 'workers': [{'slot': 'demo', 'running': False}]})
        self.assertEqual(json.loads(self.team_call(None, 'status')[1]), {'running': False, 'workers': []})
        status, out, err, _ = self.team_call(snapshot, 'stop', confirmed=False)
        self.assertEqual((status, err), (0, 'A background process did not confirm its stop.\n'))
        self.assertEqual(json.loads(out), {'stopped': True, 'worker': None, 'background_confirmed': False})
        status, out, err, _ = self.team_call(snapshot, 'stop', '--worker', 'demo')
        self.assertEqual((json.loads(out)['background_confirmed'], err), (None, ''))

    def test_team_reconnect_needs_a_team_and_a_terminal(self):
        snapshot = {'panes': {}, 'projects': []}
        status, _, err, _ = self.team_call(None, 'reconnect')
        self.assertEqual((status, err), (1, self.program['TEAM_ERROR'] + '\n'))
        status, _, err, reconnect = self.team_call(snapshot, 'reconnect')
        self.assertEqual((status, err), (1, 'Reconnect requires an interactive terminal.\n'))
        reconnect.assert_not_called()
        status, _, _, reconnect = self.team_call(snapshot, 'reconnect', tty=True)
        self.assertEqual(status, 0)
        reconnect.assert_called_once_with(self.mailbox_root, snapshot)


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
