"""Behavioral tests for Make's shell workflow, using an isolated Docker CLI double."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch


FAKE_DOCKER = r'''
import json, os, pathlib, sys
args = sys.argv[1:]
with open(os.environ['DOCKER_LOG'], 'a') as log:
    log.write(json.dumps({'args': args, 'root': os.environ.get('MAILBOX_ROOT'),
                          'user': os.environ.get('DASHBOARD_USER'),
                          'library_user': os.environ.get('DASHBOARD_LIBRARY_USER'),
                          'mailbox_library': os.environ.get('DASHBOARD_MAILBOX_LIBRARY')}) + '\n')
if args == ['--version']:
    sys.exit(int(os.environ.get('FAIL_CLI', '0')))
if args == ['info']:
    sys.exit(int(os.environ.get('FAIL_DAEMON', '0')))
if args[0] == 'ps':
    if os.environ.get('FAIL_STATUS'):
        print('Cannot connect to the Docker daemon at unix:///Users/someone/.docker/run/docker.sock', file=sys.stderr)
        sys.exit(1)
    state = pathlib.Path(os.environ['DASHBOARD_STATE'])
    if state.exists():
        prefix = 'abcde1234567 ' if '{{.ID}}' in args[-1] else ''
        print(prefix + state.read_text() + ' ' + os.environ.get('SERVICE_OWNER', os.getcwd()))
    if os.environ.get('ONEOFF') and 'label=com.docker.compose.oneoff=False' not in args:
        print('running ' + os.getcwd())
if args[0] == 'inspect':
    if args[-1] != 'abcde1234567':
        sys.exit(1)
    if '.Config.User' in args[2]:
        if os.environ.get('FAIL_USER_INSPECT'):
            print('synthetic-private-detail', file=sys.stderr)
            sys.exit(1)
        stored = pathlib.Path(os.environ['DASHBOARD_STATE']).with_suffix('.user')
        user = os.environ.get('SERVICE_USER', os.environ.get('DASHBOARD_USER', ''))
        print(stored.read_text() if stored.exists() else user)
        sys.exit()
    # The Docker inspect template should prefer the client-visible label on desktop engines.
    label = os.environ.get('SERVICE_LABEL') if 'io.harness-mailbox.root' in args[2] else None
    mount = os.environ.get('SERVICE_DATA', os.environ.get('MAILBOX_ROOT', ''))
    print(label or mount)
if args[:2] == ['compose', 'version']:
    sys.exit(int(os.environ.get('FAIL_COMPOSE', '0')))
if args[0] == 'compose':
    command = args[7:]
    if '--help' in command:
        if command[0] == 'config' and not os.environ.get('OLD_CONFIG'):
            print('--environment')
        if command[0] == 'up' and not os.environ.get('OLD_UP'):
            print('--wait')
    elif command == ['config', '--quiet']:
        sys.exit(int(os.environ.get('FAIL_CONFIG', '0')))
    elif command == ['config', '--environment']:
        value = os.environ.get('MAILBOX_ROOT')
        if value is None:
            env = pathlib.Path('.env')
            if env.exists():
                value = env.read_text().split('MAILBOX_ROOT=', 1)[-1].splitlines()[0].strip()
                if value.startswith("'") and value.endswith("'"):
                    value = value[1:-1].replace("\\'", "'")
        print('MAILBOX_ROOT=' + (value or ''))
    elif command[0] == 'exec' and os.environ.get('FAIL_PROBE'):
        print('Traceback (most recent call last):\n  urllib.error.URLError: http://127.0.0.1:8080/healthz', file=sys.stderr)
        sys.exit(1)
    elif command[0] == 'up' and 'DASHBOARD_STATE' in os.environ:
        if os.environ.get('FAIL_START'):
            print('synthetic-private-detail', file=sys.stderr)
            sys.exit(1)
        if os.environ.get('SLOW_START'):
            import time
            time.sleep(0.15)
        if os.environ.get('UP_NOISE'):
            print('Container private-dashboard-1  Recreated /Users/someone/dashboard')
            print('Container private-dashboard-1  Healthy', file=sys.stderr)
        state = pathlib.Path(os.environ['DASHBOARD_STATE'])
        if not state.exists() or '--force-recreate' in command:
            state.with_suffix('.user').write_text(os.environ.get('DASHBOARD_USER', ''))
        state.write_text('running')
'''


class WorkflowFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve() / 'mailbox space $ #'
        self.app = self.root / 'dashboard'
        source = Path(__file__).resolve().parents[1]
        for directory in ('scripts', 'workspace'):
            shutil.copytree(source / directory, self.app / directory, symlinks=True,
                            ignore=shutil.ignore_patterns('__pycache__'))
        for name in ('Makefile', 'workspace.Makefile', 'compose.yaml', 'README.md'):
            shutil.copyfile(source / name, self.app / name)
        # Installer behavior has its own fully mocked test suite. Keep workflow
        # tests incapable of invoking any host package manager or network fetch.
        (self.app / 'scripts/install-system.sh').write_text(
            '#!/bin/sh\nprintf "called\\n" >> "$INSTALLER_LOG"\n')
        self.installer_log = Path(self.temp.name) / 'installer.log'
        (self.root / 'projects.json').write_text('{"projects": []}')
        self.log = Path(self.temp.name) / 'docker-log.jsonl'
        self.docker = Path(self.temp.name) / 'fake docker'
        self.docker.write_text('#!' + sys.executable + '\n' + FAKE_DOCKER)
        self.docker.chmod(0o755)
        self.home = Path(self.temp.name).resolve() / 'home'
        self.home.mkdir()
        self.bin = self.home / '.local' / 'bin'
        tools = self.home / 'test-tools'
        tools.mkdir()
        (tools / 'python3').symlink_to(sys.executable)
        (tools / 'tmux').write_text('#!/bin/sh\nprintf "tmux 3.4\n"\n')
        (tools / 'tmux').chmod(0o755)
        self.env = dict(HOME=str(self.home), SHELL='/bin/sh', PATH=f'{tools}:/usr/bin:/bin',
                        DOCKER=str(self.docker), DOCKER_LOG=str(self.log), INSTALLER_LOG=str(self.installer_log))

    def run_workflow(self, command, **changes):
        env = dict(self.env, **changes)
        if command == 'setup':
            # Setup asks Docker whether the dashboard runs; without a state file it is missing.
            env.setdefault('DASHBOARD_STATE', str(self.app / 'setup-dashboard-state'))
        return subprocess.run(['sh', str(self.app / 'scripts/workflow.sh'), command],
                              cwd=self.temp.name, env=env,
                              text=True, capture_output=True, timeout=20)

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []


class WorkflowTests(WorkflowFixture):
    def test_dashboard_start_uses_only_the_private_managed_mailbox_source(self):
        xdg_data = self.home / 'Data root $ #'
        unmanaged = self.home / 'unmanaged'
        unmanaged.mkdir()
        for action, data_home, expected_source in (
            ('up', str(xdg_data), xdg_data / 'harness-mailbox/mailboxes'),
            ('restart', 'relative-home', self.home / '.local/share/harness-mailbox/mailboxes'),
        ):
            with self.subTest(action=action):
                self.log.unlink(missing_ok=True)
                result = self.run_workflow(action, MAILBOX_ROOT=str(self.root), XDG_DATA_HOME=data_home,
                                           DASHBOARD_MAILBOX_LIBRARY=str(unmanaged), DASHBOARD_LIBRARY_USER='1:1')
                self.assertEqual(result.returncode, 0, result.stderr)
                start, = (call for call in self.calls()
                          if call['args'][7:8] == ['up'] and '--help' not in call['args'])
                self.assertEqual(start['root'], str(self.root))
                self.assertEqual(start['mailbox_library'], str(expected_source))
                library = expected_source.stat()
                self.assertEqual(library.st_mode & 0o777, 0o700)
                expected_user = f'{library.st_uid}:{library.st_gid}' if library.st_uid and library.st_gid else '65534:65534'
                self.assertEqual(start['library_user'], expected_user)
                self.assertEqual(start['user'], '65534:65534')
                self.assertEqual(list(unmanaged.iterdir()), [])

    def test_dashboard_restart_refuses_symlinked_managed_mailbox_source(self):
        outside = self.home / 'private'
        outside.mkdir()
        xdg_data = self.home / 'data'
        xdg_data.mkdir()
        package = xdg_data / 'harness-mailbox'
        for target in (package, package / 'mailboxes'):
            with self.subTest(target=target):
                self.log.unlink(missing_ok=True)
                target.parent.mkdir(exist_ok=True)
                target.symlink_to(outside, target_is_directory=True)
                result = self.run_workflow('restart', MAILBOX_ROOT=str(self.root), XDG_DATA_HOME=str(xdg_data))
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stderr, 'ERROR: The managed dashboard mailbox directory must not be a symbolic link.\n')
                self.assertFalse(any(call['args'][7:8] == ['up'] and '--help' not in call['args']
                                     for call in self.calls()))
                self.assertEqual(list(outside.iterdir()), [])
                target.unlink()

    def test_setup_mailbox_prepares_only_the_selected_workspace(self):
        additional = self.root.parent / 'second mailbox $ #'
        additional.mkdir()
        registry = additional / 'projects.json'
        registry.write_text('{"projects": []}')
        self.bin.mkdir(parents=True)
        global_team = self.bin / 'team'
        global_team.symlink_to(self.root / 'team')
        saved = self.app / '.env'
        saved.write_text(f"MAILBOX_ROOT='{self.root}'\n")
        result = subprocess.run(['make', '-C', str(self.app), 'setup-mailbox'],
                                env=dict(self.env, MAILBOX_ROOT=str(additional)),
                                text=True, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((additional / 'dashboard').samefile(self.app))
        for path in ('team', 'copilot-mailbox/team', 'copilot-mailbox/start'):
            launcher = additional / path
            self.assertTrue(os.access(launcher, os.X_OK), path)
            self.assertEqual(launcher.read_bytes(), (self.app / 'workspace' / path).read_bytes())
        self.assertEqual(registry.read_text(), '{"projects": []}')
        self.assertEqual(global_team.readlink(), self.root / 'team')
        self.assertFalse((self.root / 'team').exists())
        self.assertEqual(saved.read_text(), f"MAILBOX_ROOT='{self.root}'\n")
        self.assertEqual(self.calls(), [])
        self.assertFalse(self.installer_log.exists())

    def test_setup_mailbox_without_an_absolute_initialized_root_has_no_side_effects(self):
        for root, message in (
            ('', 'Set MAILBOX_ROOT to the absolute path of the additional mailbox.'),
            ('relative', 'Set MAILBOX_ROOT to the absolute path of the additional mailbox.'),
            (str(self.home), 'The selected mailbox directory must contain projects.json.'),
        ):
            with self.subTest(root=root):
                result = self.run_workflow('setup-mailbox', MAILBOX_ROOT=root)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stderr, f'ERROR: {message}\n')
        self.assertFalse((self.root / 'team').exists())
        self.assertFalse((self.home / 'team').exists())
        self.assertEqual(self.calls(), [])
        self.assertFalse(self.installer_log.exists())

    def test_setup_mailbox_conflict_reports_the_fixed_preparation_error(self):
        additional = self.root.parent / 'private conflicting mailbox'
        additional.mkdir()
        (additional / 'projects.json').write_text('{"projects": []}')
        dashboard = additional / 'dashboard'
        dashboard.mkdir()
        result = self.run_workflow('setup-mailbox', MAILBOX_ROOT=str(additional))
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stderr,
                         'ERROR: Could not prepare the selected mailbox. Check its permissions and dashboard path.\n')
        self.assertTrue(dashboard.is_dir())
        self.assertFalse((additional / 'team').exists())
        self.assertEqual(self.calls(), [])

    def test_team_dashboard_is_scoped_and_only_starts_when_absent_or_stopped(self):
        state = self.app / 'state'
        for status in ('missing', 'stopped', 'running'):
            with self.subTest(status=status):
                self.log.unlink(missing_ok=True)
                if status != 'missing':
                    state.write_text(status)
                result = self.run_workflow('ensure-dashboard', PROJECT_NAME='test-dashboard',
                                           DASHBOARD_STATE=str(state), ONEOFF='1')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(state.read_text(), 'running')
                calls = [call['args'] for call in self.calls() if call['args'][0] == 'compose']
                prefix = ['compose', '--project-name', 'test-dashboard', '--project-directory', str(self.app),
                          '--file', str(self.app / 'compose.yaml')]
                self.assertTrue(all(call[:7] == prefix for call in calls), calls)
                statuses = [c['args'] for c in self.calls() if c['args'][0] == 'ps']
                self.assertTrue(statuses)
                for status_call in statuses:
                    self.assertIn('label=com.docker.compose.project=test-dashboard', status_call)
                    self.assertIn('label=com.docker.compose.service=dashboard', status_call)
                    self.assertIn('label=com.docker.compose.oneoff=False', status_call)
                starts = [call[7:] for call in calls if call[7] == 'up']
                if status == 'running':
                    self.assertFalse(starts)
                else:
                    start, = starts
                    self.assertEqual(start[0], 'up')
                    self.assertEqual(start[-2:], ['dashboard', 'managed-reader'])
                    self.assertTrue({'-d', '--no-deps', '--no-recreate'} <= set(start))
                    self.assertNotIn('--build', start)

    def dedicated_mailbox(self, name='private mailbox'):
        mailbox = Path(self.temp.name).resolve() / name
        mailbox.mkdir(mode=0o700)
        if os.geteuid() == 0:
            os.chown(mailbox, 42421, 42422)
        (mailbox / 'projects.json').write_text('{"projects":[]}')
        return mailbox

    def launched_identity(self, mailbox, action='up'):
        self.log.unlink(missing_ok=True)
        result = self.run_workflow(action, MAILBOX_ROOT=str(mailbox), DASHBOARD_USER='0:0')
        self.assertEqual(result.returncode, 0, result.stderr)
        starts = [c for c in self.calls() if 'up' in c['args'] and '--help' not in c['args']]
        self.assertEqual(len(starts), 1)
        return starts[0]['user']

    def test_up_and_restart_use_private_mailbox_owner_despite_exported_root_identity(self):
        mailbox = self.dedicated_mailbox()
        owner = mailbox.stat()
        for action in ('up', 'restart'):
            with self.subTest(action=action):
                self.assertEqual(self.launched_identity(mailbox, action), f'{owner.st_uid}:{owner.st_gid}')
        if os.geteuid() == 0:
            os.chown(mailbox, 0, 0)
            self.assertEqual(self.launched_identity(mailbox), '65534:65534')

    def test_real_checkout_and_internal_credentials_keep_unprivileged_fallback(self):
        for marker in ('.git', 'dashboard', 'internal dashboard link', '.env', '.env.local',
                       'internal credential link'):
            with self.subTest(marker=marker):
                mailbox = self.dedicated_mailbox('mailbox with ' + marker)
                if marker == '.git':
                    (mailbox / marker).mkdir()
                elif marker in ('dashboard', 'internal dashboard link'):
                    checkout = mailbox / ('dashboard' if marker == 'dashboard' else 'embedded checkout')
                    shutil.copytree(self.app, checkout)
                    (checkout / '.git').mkdir()
                    if marker == 'internal dashboard link':
                        (mailbox / 'dashboard').symlink_to(checkout.name, target_is_directory=True)
                elif marker == 'internal credential link':
                    (mailbox / 'private').touch()
                    (mailbox / '.env.local').symlink_to('private')
                else:
                    (mailbox / marker).touch(mode=0o600)
                self.assertEqual(self.launched_identity(mailbox), '65534:65534')

    def test_dotenv_link_to_parent_credential_keeps_unprivileged_fallback(self):
        mailbox = self.dedicated_mailbox()
        (mailbox.parent / '.env.local').touch(mode=0o600)
        (mailbox / '.env').symlink_to('../.env.local')
        self.assertEqual(self.launched_identity(mailbox), '65534:65534')

    def test_inaccessible_dashboard_directory_uses_fallback_without_printing_its_path(self):
        mailbox = self.dedicated_mailbox()
        checkout = mailbox / 'dashboard'
        checkout.mkdir(mode=0)
        self.addCleanup(checkout.chmod, 0o700)
        result = self.run_workflow('up', MAILBOX_ROOT=str(mailbox))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(str(checkout), result.stdout + result.stderr)
        starts = [c for c in self.calls() if 'up' in c['args'] and '--help' not in c['args']]
        self.assertEqual([c['user'] for c in starts], ['65534:65534'])

    def test_team_recreates_owned_service_with_stale_user_once(self):
        state = self.app / 'state'
        mailbox = self.dedicated_mailbox()
        owner = mailbox.stat()
        (mailbox / 'dashboard').symlink_to(self.app, target_is_directory=True)
        (mailbox.parent / '.env.local').touch(mode=0o600)
        (mailbox / '.env.local').symlink_to('../.env.local')
        for status in ('running', 'exited'):
            with self.subTest(status=status):
                self.log.unlink(missing_ok=True)
                state.write_text(status)
                state.with_suffix('.user').write_text(f'{owner.st_uid}:{owner.st_gid + 1}')
                with patch.dict(os.environ, dict(self.env, DASHBOARD_STATE=str(state)), clear=True):
                    self.assertTrue(self.open_team_dashboard(mailbox))
                    self.assertTrue(self.open_team_dashboard(mailbox))
                starts = [c for c in self.calls() if 'up' in c['args'] and '--help' not in c['args']]
                self.assertEqual(len(starts), 1)
                start = starts[0]
                self.assertIn('--force-recreate', start['args'])
                self.assertIn('--no-deps', start['args'])
                self.assertNotIn('--no-recreate', start['args'])
                self.assertEqual(start['user'], f'{owner.st_uid}:{owner.st_gid}')

    def test_failed_dashboard_user_inspection_is_private_and_leaves_service_alone(self):
        state = self.app / 'state'
        state.write_text('running')
        result = self.run_workflow('ensure-dashboard', DASHBOARD_STATE=str(state), FAIL_USER_INSPECT='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('synthetic-private-detail', result.stdout + result.stderr)
        self.assertFalse(any('up' in c['args'] and '--help' not in c['args'] for c in self.calls()))

    def test_dashboard_with_same_compose_name_from_different_checkout_is_left_alone(self):
        state = self.app / 'state'
        foreign = self.root / 'another checkout'
        foreign.mkdir()
        for status in ('running', 'exited'):
            with self.subTest(status=status):
                self.log.unlink(missing_ok=True)
                state.write_text(status)
                result = self.run_workflow('ensure-dashboard', DASHBOARD_STATE=str(state),
                                           SERVICE_OWNER=str(foreign), SERVICE_USER='0:0')
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(state.read_text(), status)
                self.assertFalse(any('up' in call['args'] for call in self.calls()))

    def open_team_dashboard(self, mailbox):
        plugin = Path(__file__).resolve().parents[1] / 'workspace/copilot-mailbox'
        with patch.object(sys, 'path', [str(plugin), *sys.path]):
            import team_ui_data
        return team_ui_data.ensure_dashboard(mailbox)

    def test_team_dashboard_uses_its_mailbox_despite_a_different_saved_or_exported_root(self):
        selected = self.root / 'selected'
        selected.mkdir()
        (selected / 'dashboard').symlink_to(self.app, target_is_directory=True)
        (selected / 'projects.json').write_text('[]')
        config = f"MAILBOX_ROOT='{self.root}'\n"
        (self.app / '.env').write_text(config)
        for previous in ({}, {'MAILBOX_ROOT': str(self.root)}):
            with self.subTest(previous=previous):
                state = self.app / 'state'
                state.unlink(missing_ok=True)
                self.log.unlink(missing_ok=True)
                with patch.dict(os.environ, dict(self.env, DASHBOARD_STATE=str(state), **previous), clear=True):
                    self.assertTrue(self.open_team_dashboard(selected))
                start, = [c for c in self.calls() if 'up' in c['args']]
                self.assertEqual(start['root'], str(selected))
                self.assertEqual((self.app / '.env').read_text(), config)

    def test_team_does_not_adopt_or_restart_a_service_displaying_another_mailbox(self):
        state = self.app / 'state'
        foreign = self.root / 'different mailbox'
        foreign.mkdir()
        for status in ('running', 'exited'):
            with self.subTest(status=status):
                state.write_text(status)
                self.log.unlink(missing_ok=True)
                with patch.dict(os.environ, dict(self.env, DASHBOARD_STATE=str(state),
                                                 SERVICE_DATA=str(foreign), SERVICE_USER='0:0'), clear=True):
                    self.assertFalse(self.open_team_dashboard(self.root))
                self.assertFalse(any('up' in c['args'] for c in self.calls()))
                self.assertEqual(state.read_text(), status)

    def test_saved_mailbox_prevents_replacing_foreign_service_without_team_argument(self):
        configured = self.dedicated_mailbox()
        (self.app / '.env').write_text(f"MAILBOX_ROOT='{configured}'\n")
        state = self.app / 'state'
        for status in ('running', 'exited'):
            with self.subTest(status=status):
                self.log.unlink(missing_ok=True)
                state.write_text(status)
                result = self.run_workflow('ensure-dashboard', DASHBOARD_STATE=str(state),
                                           SERVICE_DATA=str(self.root), SERVICE_USER='0:0')
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('another mailbox', result.stderr)
                self.assertFalse(any('up' in c['args'] for c in self.calls()))
                self.assertEqual(state.read_text(), status)

    def test_team_recognizes_the_client_mailbox_label_for_a_desktop_bind_mount(self):
        state = self.app / 'state'
        state.write_text('running')
        settings = dict(self.env, DASHBOARD_STATE=str(state), SERVICE_DATA='/vm/private/mount',
                        SERVICE_LABEL=str(self.root))
        with patch.dict(os.environ, settings, clear=True):
            self.assertTrue(self.open_team_dashboard(self.root))
        self.assertFalse(any('up' in c['args'] for c in self.calls()))

    def test_unknown_dashboard_status_cannot_start_a_container(self):
        result = self.run_workflow('ensure-dashboard', DASHBOARD_STATE=str(self.app / 'state'), FAIL_STATUS='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(any(call['args'][0] == 'ps' for call in self.calls()))
        self.assertFalse(any('up' in call['args'] for call in self.calls()))

    def test_team_dashboard_respects_existing_configuration_and_reports_failed_start(self):
        configured = self.root / 'configured mailbox'
        configured.mkdir()
        (configured / 'projects.json').write_text('[]')
        content = f"MAILBOX_ROOT='{configured}'\n"
        env_file = self.app / '.env'
        env_file.write_text(content)
        state = self.app / 'state'
        result = self.run_workflow('ensure-dashboard', DASHBOARD_STATE=str(state), FAIL_START='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(state.exists())
        self.assertTrue(any('up' in c['args'] for c in self.calls()))
        start, = [c for c in self.calls() if 'up' in c['args']]
        self.assertEqual(start['root'], str(configured))
        self.assertEqual(env_file.read_text(), content)

    def test_concurrent_menu_openings_share_one_dashboard_start(self):
        plugin = Path(__file__).resolve().parents[1] / 'workspace/copilot-mailbox'
        with patch.object(sys, 'path', [str(plugin), *sys.path]):
            import team_ui_data
        begin = threading.Barrier(2)

        def open_dashboard():
            begin.wait(timeout=5)
            return team_ui_data.ensure_dashboard(self.root)

        with (patch.dict(os.environ, dict(self.env, DASHBOARD_STATE=str(self.app / 'state'), SLOW_START='1'),
                         clear=True), ThreadPoolExecutor(max_workers=2) as executor):
            futures = [executor.submit(open_dashboard) for _ in range(2)]
            self.assertTrue(all(future.result(timeout=10) for future in futures))
        self.assertEqual((self.app / 'state').read_text(), 'running')
        self.assertEqual(sum('up' in call['args'] for call in self.calls()), 1)

    def test_setup_and_doctor_reject_an_unreadable_project_registry_without_replacing_it(self):
        self.assertEqual(self.run_workflow('setup').returncode, 0)
        registry = self.root / 'projects.json'
        path = f"{self.bin}:{self.env['PATH']}"
        for invalid in ('{"private-fixture-detail"', 'null', '{"projects":7}'):
            registry.write_text(invalid)
            for action in ('doctor', 'setup'):
                with self.subTest(invalid=invalid, action=action):
                    result = self.run_workflow(action, PATH=path)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertNotIn('private-fixture-detail', result.stdout + result.stderr)
                    self.assertEqual(registry.read_text(), invalid)

    def test_doctor_is_read_only_and_reports_dependencies(self):
        result = self.run_workflow('setup')
        self.assertEqual(0, result.returncode, result.stderr)
        self.log.unlink()
        self.installer_log.unlink()
        before = {p: p.read_bytes() for p in (self.app / '.env', self.root / 'Makefile', self.home / '.profile')}
        result = self.run_workflow('doctor', PATH=f"{self.bin}:{self.env['PATH']}")
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn('OK: Compose configuration', result.stdout)
        self.assertIn('team', result.stdout.lower())
        self.assertEqual(before, {p: p.read_bytes() for p in before})
        self.assertFalse(self.installer_log.exists())
        self.assertTrue(all(c['args'][0] in ('--version', 'info', 'compose') for c in self.calls()))
        self.assertTrue(all(c['args'][7] == 'config' or '--help' in c['args']
                            for c in self.calls() if c['args'][0] == 'compose' and len(c['args']) > 2))

    def test_missing_dependencies_have_actionable_nonzero_failures(self):
        for changes, message in [({'DOCKER': str(self.root / 'missing')}, 'Docker CLI is missing'),
                                 ({'FAIL_CLI': '1'}, 'Docker CLI cannot execute'),
                                 ({'FAIL_COMPOSE': '1'}, 'Compose plugin is missing'),
                                 ({'FAIL_DAEMON': '1'}, 'daemon is unavailable'),
                                 ({'OLD_CONFIG': '1'}, 'config --environment is required'),
                                 ({'OLD_UP': '1'}, 'up --wait is required')]:
            with self.subTest(changes=changes):
                result = self.run_workflow('doctor', **changes)
                self.assertNotEqual(0, result.returncode)
                self.assertIn(message, result.stderr)
                self.assertFalse((self.app / '.env').exists())

    def test_setup_creates_configuration_and_workspace_entrypoint_once(self):
        result = self.run_workflow('setup')
        self.assertEqual(0, result.returncode, result.stderr)
        config = (self.app / '.env').read_bytes()
        self.assertIn(str(self.root), config.decode())
        self.assertTrue(self.installer_log.exists())
        self.assertEqual((self.app / 'workspace.Makefile').read_bytes(), (self.root / 'Makefile').read_bytes())
        calls = [c['args'] for c in self.calls()]
        config_index = next(i for i, c in enumerate(calls) if c[-2:] == ['config', '--environment'])
        build_index = next(i for i, c in enumerate(calls) if c[0] == 'build')
        self.assertLess(config_index, build_index)
        self.assertIn(['pull', 'node:22-alpine'], calls)
        (self.root / 'Makefile').write_text('# existing custom workspace Makefile\n')
        result = self.run_workflow('setup')
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(config, (self.app / '.env').read_bytes())
        self.assertEqual('# existing custom workspace Makefile\n', (self.root / 'Makefile').read_text())

    def test_setup_detects_a_mailbox_living_in_the_app_directory(self):
        (self.root / 'projects.json').unlink()
        (self.app / 'projects.json').write_text('{"projects": []}')
        result = self.run_workflow('setup')
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("MAILBOX_ROOT='" + str(self.app) + "'\n", (self.app / '.env').read_text())
        self.assertFalse((self.root / 'Makefile').exists())

    def test_setup_prefers_the_app_directory_mailbox_over_the_parent(self):
        (self.app / 'projects.json').write_text('{"projects": []}')
        result = self.run_workflow('setup')
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("MAILBOX_ROOT='" + str(self.app) + "'\n", (self.app / '.env').read_text())

    def test_existing_config_and_override_are_preserved(self):
        config = b"# retained comment\nMAILBOX_ROOT='/does/not/exist'\n"
        (self.app / '.env').write_bytes(config)
        result = self.run_workflow('setup', MAILBOX_ROOT=str(self.root))
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(config, (self.app / '.env').read_bytes())
        self.assertTrue(all(c['root'] == str(self.root) for c in self.calls()))

    def test_invalid_configuration_stops_before_build_or_pull(self):
        for root, message in [('/does/not/exist', 'existing directory'), ('relative', 'absolute directory'),
                              (str(self.app), 'no projects.json')]:
            with self.subTest(root=root):
                result = self.run_workflow('doctor', MAILBOX_ROOT=root)
                self.assertNotEqual(0, result.returncode)
                self.assertIn(message, result.stderr)
        result = self.run_workflow('setup', MAILBOX_ROOT=str(self.root), FAIL_CONFIG='1')
        self.assertNotEqual(0, result.returncode)
        self.assertFalse(any(c['args'][0] in ('build', 'pull') for c in self.calls()))
        self.assertNotEqual(0, self.run_workflow('setup', MAILBOX_ROOT='relative').returncode)

    def test_doctor_identifies_a_missing_team_with_a_working_dashboard(self):
        (self.app / '.env').write_text(f"MAILBOX_ROOT='{self.root}'\n")
        result = self.run_workflow('doctor')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('team', result.stderr.lower())
        self.assertIn('make setup', result.stderr)
        self.assertFalse(self.installer_log.exists())

    def test_doctor_reports_both_missing_team_and_unavailable_docker_on_fresh_checkout(self):
        (self.root / 'projects.json').unlink()
        result = self.run_workflow('doctor', FAIL_DAEMON='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('daemon is unavailable', result.stderr)
        self.assertIn('team', result.stderr.lower())
        self.assertIn('make setup', result.stderr)
        for path in (self.app / '.env', self.app / 'mailbox-data', self.bin, self.home / '.profile'):
            self.assertFalse(path.exists(), path)
        self.assertFalse(self.installer_log.exists())

    def test_fresh_checkout_setup_installs_team(self):
        (self.root / 'projects.json').unlink()
        profile = self.home / '.profile'
        profile.write_text('# existing profile\n')
        result = self.run_workflow('setup')
        self.assertEqual(result.returncode, 0, result.stderr)
        mailbox = self.app / 'mailbox-data'
        registry = mailbox / 'projects.json'
        self.assertEqual(json.loads(registry.read_text()), {'projects': []})
        self.assertEqual((self.app / '.env').read_text(), f"MAILBOX_ROOT='{mailbox}'\n")
        self.assertTrue((self.bin / 'team').samefile(mailbox / 'team'))
        self.assertTrue((mailbox / 'dashboard/scripts/workflow.sh').samefile(self.app / 'scripts/workflow.sh'))
        for name in ('README.md', 'AGENTS.md', 'copilot-mailbox/extensions/mailbox/extension.mjs'):
            self.assertTrue((mailbox / name).is_file(), name)
        self.assertIn('# existing profile', profile.read_text())
        doctor = subprocess.run(['sh', '-c', '. "$HOME/.profile" && exec make doctor'], env=self.env,
                                cwd=self.app, text=True, capture_output=True, timeout=20)
        self.assertEqual(doctor.returncode, 0, doctor.stderr)
        self.assertIn('team', doctor.stdout.lower())
        launch = subprocess.run(['sh', '-c', '. "$HOME/.profile" && exec team'], env=self.env,
                                cwd=self.temp.name, text=True, capture_output=True, timeout=10)
        self.assertEqual(launch.stderr.strip(), 'Run team in an interactive terminal.')
        registry.write_text('{"projects":[{"project_id":"fixture"}]}')
        (mailbox / 'AGENTS.md').write_text('# Custom mailbox instructions\n')
        before = {p: p.read_bytes() for p in (registry, profile, mailbox / 'AGENTS.md', self.app / '.env')}
        result = self.run_workflow('setup')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(before, {p: p.read_bytes() for p in before})

    def test_doctor_diagnoses_a_shadowed_team_without_executing_it(self):
        result = self.run_workflow('setup')
        self.assertEqual(result.returncode, 0, result.stderr)
        foreign = self.home / 'test-tools/team'
        foreign.write_text('#!/bin/sh\nprintf "synthetic-private-detail" > "$HOME/foreign-called"\n')
        foreign.chmod(0o755)
        result = self.run_workflow('doctor', PATH=f"{self.env['PATH']}:{self.bin}")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('team', result.stderr.lower())
        self.assertNotIn('synthetic-private-detail', result.stderr)
        self.assertFalse((self.home / 'foreign-called').exists())

    def test_setup_does_not_deploy_through_a_symlinked_plugin_directory(self):
        external = self.home / 'project'
        external.mkdir()
        sentinel = external / 'start'
        sentinel.write_text('original project file')
        (self.root / 'copilot-mailbox').symlink_to(external, target_is_directory=True)
        result = self.run_workflow('setup')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(list(external.iterdir()), [sentinel])
        self.assertEqual(sentinel.read_text(), 'original project file')

    def test_fresh_setup_does_not_create_a_registry_through_a_symlinked_mailbox_data(self):
        (self.root / 'projects.json').unlink()
        external = self.home / 'external'
        external.mkdir()
        (self.app / 'mailbox-data').symlink_to(external, target_is_directory=True)
        result = self.run_workflow('setup')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(list(external.iterdir()), [])
        self.assertFalse((self.app / '.env').exists())

    def test_setup_rejects_an_explicit_directory_without_a_registry(self):
        (self.root / 'projects.json').unlink()
        result = self.run_workflow('setup', MAILBOX_ROOT=str(self.root))
        self.assertNotEqual(0, result.returncode)
        self.assertFalse((self.app / '.env').exists())
        self.assertFalse((self.root / 'Makefile').exists())

    def test_demo_uses_temporary_override_and_fresh_image(self):
        (self.app / 'demo').mkdir()
        (self.app / 'demo/projects.json').write_text('{}')
        config = b"MAILBOX_ROOT='/original/config'\n"
        (self.app / '.env').write_bytes(config)
        result = self.run_workflow('demo', MAILBOX_ROOT='/caller/override')
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(config, (self.app / '.env').read_bytes())
        up = next(c for c in self.calls() if c['args'][-4:] == ['up', '-d', '--build', '--wait'])
        self.assertEqual(str(self.app / 'demo'), up['root'])
        self.assertEqual(['--project-name', 'mailbox-dashboard'], up['args'][1:3])

    def test_service_and_check_commands_use_intended_flags(self):
        for command in ('up', 'restart', 'down', 'status', 'logs', 'health', 'build', 'tools', 'test', 'lint', 'coverage'):
            result = self.run_workflow(command, MAILBOX_ROOT=str(self.root))
            self.assertEqual(0, result.returncode, (command, result.stderr))
        calls = [c['args'] for c in self.calls()]
        self.assertTrue(any(c[-5:] == ['up', '-d', '--build', '--force-recreate', '--wait'] for c in calls))
        runs = [c for c in calls if c[0] == 'run']
        self.assertTrue(all('--read-only' in c and ['--network', 'none'] == c[c.index('--network'):c.index('--network')+2] for c in runs))
        self.assertTrue(all(any('target=/workspace,readonly' in a for a in c) for c in runs))
        self.assertTrue(any('COVERAGE_FILE=/coverage/.coverage' in c for c in runs))
        self.assertNotEqual(0, self.run_workflow('invalid').returncode)

    def test_failed_health_probe_reports_one_fixed_line_without_probe_output(self):
        result = self.run_workflow('health', MAILBOX_ROOT=str(self.root), FAIL_PROBE='1')
        self.assertNotEqual(0, result.returncode)
        self.assertIn('Dashboard health check failed.', result.stderr)
        output = result.stdout + result.stderr
        for leaked in ('Traceback', 'urllib', '127.0.0.1:8080'):
            self.assertNotIn(leaked, output)

    def test_answering_health_probe_still_succeeds(self):
        result = self.run_workflow('health', MAILBOX_ROOT=str(self.root))
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertNotIn('Dashboard health check failed.', result.stdout + result.stderr)

    def test_dockerignore_lists_every_mailbox_record_directory_that_gitignore_lists(self):
        source = Path(__file__).resolve().parents[1]
        block = (source / '.gitignore').read_text().split('# Mailbox data belongs outside', 1)[1]
        block = block.split('\n\n', 1)[0]
        directories = {line[1:-1] for line in block.splitlines() if line.startswith('/') and line.endswith('/')}
        self.assertTrue({'archive', 'discovery', 'dispatch-gates', 'decisions', 'deliveries',
                         'jira-sync', 'reports'} <= directories)
        ignored = {line.strip().strip('/') for line in (source / '.dockerignore').read_text().splitlines()}
        self.assertEqual(set(), directories - ignored)

    def test_codex_stop_hook_runs_the_run_close_hook_next_to_the_spec_review_hook(self):
        source = Path(__file__).resolve().parents[1]
        hooks = json.loads((source / '.codex/hooks.json').read_text())['hooks']
        commands = [hook['command'] for group in hooks['Stop'] for hook in group['hooks']]
        self.assertTrue(any('g1-spec-review-hook.mjs' in command for command in commands), commands)
        self.assertTrue(any('run-close-hook.mjs' in command for command in commands), commands)

    def test_real_make_forwards_from_workspace_with_dollar_in_path(self):
        special = Path(self.temp.name) / 'mailbox $UNSET_REVIEW_PATH # quote\''
        special.mkdir()
        (special / 'dashboard').symlink_to(self.app, target_is_directory=True)
        shutil.copyfile(self.app / 'workspace.Makefile', special / 'Makefile')
        setup = self.run_workflow('setup')
        self.assertEqual(0, setup.returncode, setup.stderr)
        result = subprocess.run(['make', 'doctor'], cwd=special,
                                env=dict(self.env, MAILBOX_ROOT=str(self.root), PATH=f"{self.bin}:{self.env['PATH']}"),
                                text=True, capture_output=True, timeout=20)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn('OK: Compose configuration', result.stdout)

    def test_env_is_not_executed_as_shell(self):
        marker = self.root / 'must-not-exist'
        (self.app / '.env').write_text('MAILBOX_ROOT=$(touch "' + str(marker) + '")\n')
        result = self.run_workflow('doctor')
        self.assertNotEqual(0, result.returncode)
        self.assertFalse(marker.exists())



RUNNER_DIR = Path('.agents/skills/mailbox-orchestrator/scripts')
RAW_MARKERS = ('RAW-RUNNER-DETAIL', 'Traceback', '/srv/private', 'synthetic-private-detail', 'docker.sock',
               'Recreated', 'RAW-SWEEP-DETAIL', 'PARTIAL-SWEEP-OUTPUT')
RUNNER_UNREADABLE = ('Cannot check or stop the status round runner. Stop the orchestrator (its runner ends at '
                     'the next 15-minute boundary), then run make setup again.')
RUNNER_STOPPED = ('The status round runner was stopped for the update and is not running. '
                  'Start it from the orchestrator.')
RUNNER_NOT_RESTARTED = 'The status round runner could not be restarted. Start it from the orchestrator.'
SWEEP_INCOMPLETE = 'The orphan sweep did not complete. Run reconcile_sessions.py sweep from the orchestrator.'
DASHBOARD_NOT_RECREATED = 'The dashboard could not be recreated. Run make restart.'
ENDPOINT = 'endpoint-fixture'

FAKE_RUNNER = r'''
import json, os, sys
args = sys.argv[1:]
command = args[2]
docker_log = os.environ['DOCKER_LOG']
docker_before = [json.loads(line)['args'][0] for line in open(docker_log)] if os.path.exists(docker_log) else []
with open(os.environ['EVENT_LOG'], 'a') as events:
    events.write(json.dumps({'step': 'runner-LABEL ' + command, 'args': args,
                             'path': __file__, 'docker_before': docker_before}) + '\n')
noise = ('Traceback (most recent call last):\n  File "/srv/private/status_round_runner.py", line 9\n'
         'RuntimeError: RAW-RUNNER-DETAIL')
print(noise, file=sys.stderr)
if command == 'status':
    print(os.environ.get('RUNNER_STATUS', ''), end='')
    sys.exit(int(os.environ.get('RUNNER_STATUS_EXIT', '0')))
print(noise)
sys.exit(int(os.environ.get('RUNNER_' + command.upper() + '_EXIT', '0')))
'''
FAKE_SWEEP = r'''
import json, os, sys
with open(os.environ['EVENT_LOG'], 'a') as events:
    events.write(json.dumps({'step': 'sweep', 'args': sys.argv[1:]}) + '\n')
if os.environ.get('SWEEP_EXIT'):
    print('PARTIAL-SWEEP-OUTPUT')
    print('Traceback (most recent call last):\nRuntimeError: RAW-SWEEP-DETAIL /srv/private/x', file=sys.stderr)
    sys.exit(int(os.environ['SWEEP_EXIT']))
print(os.environ.get('SWEEP_OUT', '{"swept": 0}'))
'''
FAKE_INSTALL_TEAM = '''#!/bin/sh
printf '{"step": "install-team"}\\n' >> "$EVENT_LOG"
if [ -n "$INSTALL_MARKER" ]; then : > "$INSTALL_MARKER"; sleep 30; fi
exit "$(( INSTALL_EXIT + 0 ))"
'''


class SetupUpgradeTests(WorkflowFixture):
    """What make setup does around prepare-team.sh when it updates an existing mailbox."""

    dedicated_mailbox = WorkflowTests.dedicated_mailbox

    def setUp(self):
        super().setUp()
        self.events_log = Path(self.temp.name) / 'events.jsonl'
        self.env['EVENT_LOG'] = str(self.events_log)
        self.template_dir = self.app / 'workspace' / RUNNER_DIR
        self.mailbox_dir = self.root / RUNNER_DIR

    def install_fakes(self, installed_runner=True, install_team=True):
        """Fake runner and sweep in the template, the pre-update runner in the mailbox."""
        self.write_runner(self.template_dir / 'status_round_runner.py', 'new')
        (self.template_dir / 'reconcile_sessions.py').write_text(FAKE_SWEEP)
        if installed_runner:
            self.mailbox_dir.mkdir(parents=True, exist_ok=True)
            self.write_runner(self.mailbox_dir / 'status_round_runner.py', 'old')
        if install_team:
            (self.app / 'workspace/install-team.sh').write_text(FAKE_INSTALL_TEAM)

    @staticmethod
    def write_runner(path, label):
        path.write_text(FAKE_RUNNER.replace('LABEL', label))

    def reset_scenario(self):
        self.events_log.unlink(missing_ok=True)
        self.log.unlink(missing_ok=True)
        self.install_fakes()

    def events(self):
        if not self.events_log.exists():
            return []
        return [json.loads(line) for line in self.events_log.read_text().splitlines()]

    def steps(self):
        return [event['step'] for event in self.events()]

    def event(self, step):
        [found] = [event for event in self.events() if event['step'] == step]
        return found

    @staticmethod
    def running(endpoint=ENDPOINT):
        return json.dumps({'running': True, 'endpoint': endpoint})

    def docker_commands(self):
        return [call['args'][0] for call in self.calls()]

    def recreations(self):
        return [call for call in self.calls()
                if call['args'][0] == 'compose' and 'up' in call['args'] and '--help' not in call['args']]

    @staticmethod
    def output(result):
        return result.stdout + result.stderr

    def assert_no_raw_text(self, result):
        for marker in RAW_MARKERS:
            self.assertNotIn(marker, self.output(result))

    def assert_prepare_team_not_reached(self):
        self.assertFalse((self.root / 'team').exists())
        self.assertFalse((self.root / 'install-team.sh').exists())
        self.assertNotIn('install-team', self.steps())
        self.assertNotIn('build', self.docker_commands())

    def test_setup_mailbox_rejects_an_invalid_registry_before_runner_or_deployment(self):
        registry = self.root / 'projects.json'
        for content in ('synthetic-private-detail', '{"projects": null}',
                        '{"projects": [{"id": "duplicate"}, {"id": "DUPLICATE"}]}'):
            with self.subTest(content=content):
                self.reset_scenario()
                before = set(self.root.rglob('*'))
                registry.write_text(content)
                result = self.run_workflow('setup-mailbox', MAILBOX_ROOT=str(self.root),
                                           RUNNER_STATUS=self.running())
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stderr, 'ERROR: Cannot read projects.json as a team registry. '
                                                'Check its format and project IDs.\n')
                self.assertEqual(result.stdout, '')
                self.assertEqual(set(self.root.rglob('*')), before)
                self.assertEqual(registry.read_text(), content)
                self.assertEqual(self.events(), [])
                self.assertEqual(self.calls(), [])
                self.assertFalse(self.installer_log.exists())

    def test_setup_mailbox_restarts_only_the_selected_runner_around_deployment(self):
        self.install_fakes()
        selected = self.root.parent / 'selected mailbox $ #'
        runner = selected / RUNNER_DIR / 'status_round_runner.py'
        runner.parent.mkdir(parents=True)
        self.write_runner(runner, 'selected-old')
        (selected / 'projects.json').write_text('{"projects": []}')
        result = self.run_workflow('setup-mailbox', MAILBOX_ROOT=str(selected),
                                   RUNNER_STATUS=self.running())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.steps(), ['runner-new status', 'runner-new stop', 'runner-new start'])
        for command in ('status', 'stop'):
            event = self.event('runner-new ' + command)
            self.assertEqual(event['args'], ['--root', str(selected), command])
            self.assertEqual(Path(event['path']), self.template_dir / runner.name)
        start = self.event('runner-new start')
        self.assertEqual(start['args'], ['--root', str(selected), 'start', '--endpoint', ENDPOINT])
        self.assertEqual(Path(start['path']), runner)
        self.assertEqual(runner.read_bytes(), (self.template_dir / runner.name).read_bytes())
        self.assertTrue((selected / 'team').is_file())
        self.assertFalse((self.root / 'team').exists())
        self.assertFalse(self.installer_log.exists())
        self.assertEqual(self.calls(), [])
        self.assertIn('Mailbox prepared.', result.stdout)
        self.assert_no_raw_text(result)

    def test_setup_mailbox_preserves_the_runtime_when_runner_status_or_stop_fails(self):
        for failure, expected in (
            ({'RUNNER_STATUS_EXIT': '1'}, ['runner-new status']),
            ({'RUNNER_STOP_EXIT': '1'}, ['runner-new status', 'runner-new stop']),
        ):
            with self.subTest(failure=failure):
                self.reset_scenario()
                runner = self.mailbox_dir / 'status_round_runner.py'
                installed = runner.read_bytes()
                result = self.run_workflow('setup-mailbox', MAILBOX_ROOT=str(self.root),
                                           RUNNER_STATUS=self.running(), **failure)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(RUNNER_UNREADABLE.replace('make setup', 'make setup-mailbox'), result.stderr)
                self.assertNotIn('Mailbox prepared.', result.stdout)
                self.assertEqual(self.steps(), expected)
                self.assertEqual(runner.read_bytes(), installed)
                self.assert_prepare_team_not_reached()
                self.assertEqual(self.calls(), [])
                self.assert_no_raw_text(result)

    def test_setup_mailbox_recovers_a_running_runner_with_a_missing_installed_script(self):
        self.install_fakes(installed_runner=False)
        runner = self.mailbox_dir / 'status_round_runner.py'
        self.assertFalse(runner.exists())
        result = self.run_workflow('setup-mailbox', MAILBOX_ROOT=str(self.root),
                                   RUNNER_STATUS=self.running())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.steps(), ['runner-new status', 'runner-new stop', 'runner-new start'])
        start = self.event('runner-new start')
        self.assertEqual(start['args'], ['--root', str(self.root), 'start', '--endpoint', ENDPOINT])
        self.assertEqual(Path(start['path']), runner)
        self.assertEqual(self.calls(), [])

    def test_setup_mailbox_refuses_a_symlinked_runner_before_probing_or_deploying(self):
        self.install_fakes(installed_runner=False)
        outside = self.home / 'outside runtime'
        outside.mkdir()
        external_runner = outside / 'status_round_runner.py'
        self.write_runner(external_runner, 'external')
        before = external_runner.read_bytes()
        for symlink in ('runner', 'ancestor'):
            with self.subTest(symlink=symlink):
                selected = self.root.parent / f'symlinked {symlink} mailbox'
                scripts = selected / RUNNER_DIR
                if symlink == 'runner':
                    scripts.mkdir(parents=True)
                    (scripts / external_runner.name).symlink_to(external_runner)
                else:
                    scripts.parent.mkdir(parents=True)
                    scripts.symlink_to(outside, target_is_directory=True)
                (selected / 'projects.json').write_text('{"projects": []}')
                self.assert_symlinked_setup_mailbox_runner_refused(selected)
        self.assertEqual(external_runner.read_bytes(), before)

    def assert_symlinked_setup_mailbox_runner_refused(self, selected):
        result = self.run_workflow('setup-mailbox', MAILBOX_ROOT=str(selected),
                                   RUNNER_STATUS=self.running())
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(RUNNER_UNREADABLE.replace('make setup', 'make setup-mailbox'), result.stderr)
        self.assertNotIn('Mailbox prepared.', result.stdout)
        self.assertEqual(self.events(), [])
        self.assertFalse((selected / 'team').exists())
        self.assertFalse((selected / 'install-team.sh').exists())
        self.assertEqual(self.calls(), [])
        self.assert_no_raw_text(result)

    def test_running_runner_is_stopped_then_restarted_with_its_endpoint_before_the_image_build(self):
        self.install_fakes()
        result = self.run_workflow('setup', RUNNER_STATUS=self.running())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.steps(), ['runner-old status', 'runner-old stop', 'install-team', 'sweep',
                                        'runner-new start'])
        root = str(self.root)
        self.assertEqual(self.event('runner-old status')['args'], ['--root', root, 'status'])
        self.assertEqual(self.event('runner-old stop')['args'], ['--root', root, 'stop'])
        start = self.event('runner-new start')
        self.assertEqual(start['args'], ['--root', root, 'start', '--endpoint', ENDPOINT])
        self.assertNotIn('build', start['docker_before'])
        self.assertNotIn('pull', start['docker_before'])
        self.assertIn('Setup complete', result.stdout)
        self.assertNotIn(RUNNER_STOPPED, result.stderr)

    def test_missing_runner_script_runs_no_status_stop_or_start(self):
        self.install_fakes(installed_runner=False)
        result = self.run_workflow('setup', RUNNER_STATUS=self.running())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.steps(), ['install-team', 'sweep'])
        self.assertTrue((self.mailbox_dir / 'status_round_runner.py').is_file())

    def test_runner_that_is_not_running_is_neither_stopped_nor_started(self):
        for status in ('{"running": false}', '{"running": false, "endpoint": "endpoint-fixture"}'):
            with self.subTest(status=status):
                self.reset_scenario()
                result = self.run_workflow('setup', RUNNER_STATUS=status)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.steps(), ['runner-old status', 'install-team', 'sweep'])

    def test_unreadable_runner_status_ends_setup_before_prepare_team(self):
        cases = [
            ('non-zero exit', self.running(), '1'),
            ('empty output', '', '0'),
            ('invalid JSON', 'not json at all', '0'),
            ('not an object', '[]', '0'),
            ('running missing', '{"endpoint": "endpoint-fixture"}', '0'),
            ('running not a bool: string', '{"running": "yes", "endpoint": "e"}', '0'),
            ('running not a bool: number', '{"running": 1, "endpoint": "e"}', '0'),
            ('running null', '{"running": null}', '0'),
            ('endpoint missing', '{"running": true}', '0'),
            ('endpoint empty', '{"running": true, "endpoint": ""}', '0'),
            ('endpoint not a string', '{"running": true, "endpoint": 7}', '0'),
        ]
        for name, status, exit_code in cases:
            with self.subTest(name):
                self.reset_scenario()
                result = self.run_workflow('setup', RUNNER_STATUS=status, RUNNER_STATUS_EXIT=exit_code)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(RUNNER_UNREADABLE, result.stderr)
                self.assertEqual(self.steps(), ['runner-old status'])
                self.assert_prepare_team_not_reached()
                self.assertNotIn('Setup complete', result.stdout)
                self.assertNotIn(RUNNER_STOPPED, result.stderr)
                self.assert_no_raw_text(result)

    def test_failed_stop_ends_setup_before_prepare_team_with_the_fixed_line(self):
        self.install_fakes()
        result = self.run_workflow('setup', RUNNER_STATUS=self.running(), RUNNER_STOP_EXIT='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(RUNNER_UNREADABLE, result.stderr)
        self.assertEqual(self.steps(), ['runner-old status', 'runner-old stop'])
        self.assert_prepare_team_not_reached()
        self.assertNotIn(RUNNER_STOPPED, result.stderr)
        self.assert_no_raw_text(result)

    def test_refused_restart_warns_and_setup_completes(self):
        self.install_fakes()
        result = self.run_workflow('setup', RUNNER_STATUS=self.running(), RUNNER_START_EXIT='1')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('WARNING: ' + RUNNER_NOT_RESTARTED, result.stderr)
        self.assertEqual(self.steps()[-1], 'runner-new start')
        self.assertIn('build', self.docker_commands())
        self.assertIn('Setup complete', result.stdout)
        self.assertNotIn(RUNNER_STOPPED, result.stderr)
        self.assert_no_raw_text(result)

    def test_failure_between_stop_and_start_reports_the_stopped_runner(self):
        def fail_install_team():
            return self.run_workflow('setup', RUNNER_STATUS=self.running(), INSTALL_EXIT='1')

        def fail_prepare_team():
            external = self.home / 'project'
            external.mkdir(exist_ok=True)
            shutil.rmtree(self.root / 'copilot-mailbox', ignore_errors=True)
            (self.root / 'copilot-mailbox').symlink_to(external, target_is_directory=True)
            return self.run_workflow('setup', RUNNER_STATUS=self.running())

        for name, run in (('prepare-team fails', fail_prepare_team), ('install-team fails', fail_install_team)):
            with self.subTest(name):
                (self.root / 'copilot-mailbox').unlink(missing_ok=True)
                self.reset_scenario()
                result = run()
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stderr.count(RUNNER_STOPPED), 1)
                self.assertIn('runner-old stop', self.steps())
                self.assertNotIn('runner-new start', self.steps())
                self.assertNotIn('Setup complete', result.stdout)

    def test_failure_after_the_restart_does_not_report_a_stopped_runner(self):
        self.install_fakes()
        state = self.app / 'state'
        state.write_text('running')
        result = self.run_workflow('setup', RUNNER_STATUS=self.running(), DASHBOARD_STATE=str(state),
                                   FAIL_START='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('runner-new start', self.steps())
        self.assertNotIn(RUNNER_STOPPED, result.stderr)

    def test_interrupt_between_stop_and_start_reports_the_stopped_runner_and_exits_non_zero(self):
        for signal_number in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
            with self.subTest(signal=signal_number.name):
                self.reset_scenario()
                marker = Path(self.temp.name) / 'install-started'
                marker.unlink(missing_ok=True)
                process = subprocess.Popen(
                    ['sh', str(self.app / 'scripts/workflow.sh'), 'setup'], cwd=self.temp.name,
                    env=dict(self.env, RUNNER_STATUS=self.running(), INSTALL_MARKER=str(marker)),
                    text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
                self.addCleanup(self.stop_group, process)
                self.wait_for(marker)
                os.killpg(process.pid, signal_number)
                stdout, stderr = process.communicate(timeout=20)
                self.assertNotEqual(process.returncode, 0)
                self.assertEqual(stderr.count(RUNNER_STOPPED), 1, stderr)
                self.assertNotIn('runner-new start', self.steps())
                self.assertNotIn('Setup complete', stdout)

    @staticmethod
    def stop_group(process):
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate()

    @staticmethod
    def wait_for(path, seconds=10):
        deadline = time.monotonic() + seconds
        while not path.exists():
            if time.monotonic() > deadline:
                raise AssertionError('The blocked setup step never started.')
            time.sleep(0.02)

    def test_runner_output_is_not_shown_when_the_runner_works(self):
        self.install_fakes()
        result = self.run_workflow('setup', RUNNER_STATUS=self.running())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_no_raw_text(result)

    def test_sweep_runs_once_by_setup_after_install_team_and_prints_its_json(self):
        self.install_fakes(installed_runner=False)
        sweep_json = '{"swept": 2, "orphans": ["TASK-1"]}'
        result = self.run_workflow('setup', SWEEP_OUT=sweep_json)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.steps(), ['install-team', 'sweep'])
        self.assertEqual(self.event('sweep')['args'], ['--root', str(self.root), 'sweep', '--by', 'setup'])
        self.assertIn(sweep_json + '\n', result.stdout)

    def test_failed_sweep_discards_its_output_warns_and_setup_continues(self):
        self.install_fakes()
        result = self.run_workflow('setup', RUNNER_STATUS=self.running(), SWEEP_EXIT='1')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('WARNING: ' + SWEEP_INCOMPLETE, result.stderr)
        self.assertEqual(self.steps()[-2:], ['sweep', 'runner-new start'])
        self.assertIn('Setup complete', result.stdout)
        self.assert_no_raw_text(result)

    def test_running_dashboard_is_recreated_after_the_build_with_the_selected_reader(self):
        owned = self.dedicated_mailbox()
        owner = f'{owned.stat().st_uid}:{owned.stat().st_gid}'
        cases = [('running', 'default mailbox', self.root, '65534:65534', None),
                 ('running', 'owned mailbox', owned, owner, owner),
                 ('replace-reader', 'owned mailbox', owned, owner, '1:1')]
        for state_name, label, mailbox, reader, stored_user in cases:
            with self.subTest(state=state_name, mailbox=label):
                self.log.unlink(missing_ok=True)
                (self.bin / 'team').unlink(missing_ok=True)
                state = self.app / 'state'
                state.write_text('running')
                if stored_user:
                    state.with_suffix('.user').write_text(stored_user)
                result = self.run_workflow('setup', MAILBOX_ROOT=str(mailbox), DASHBOARD_STATE=str(state),
                                           UP_NOISE='1')
                self.assertEqual(result.returncode, 0, result.stderr)
                [recreate] = self.recreations()
                self.assertEqual(recreate['args'][7:], ['up', '-d', '--force-recreate', '--no-deps', '--wait',
                                                        'dashboard', 'managed-reader'])
                self.assertEqual(recreate['user'], reader)
                calls = self.calls()
                build_index = next(i for i, call in enumerate(calls) if call['args'][7:8] == ['build'])
                self.assertLess(build_index, calls.index(recreate))
                self.assertNotIn('Recreated', self.output(result))
                self.assertNotIn('Healthy', self.output(result))
                self.assertIn('Setup complete', result.stdout)

    def test_missing_or_stopped_dashboard_is_not_started_by_setup(self):
        for status in ('missing', 'exited', 'created'):
            with self.subTest(status=status):
                self.log.unlink(missing_ok=True)
                state = self.app / 'state'
                state.unlink(missing_ok=True)
                if status != 'missing':
                    state.write_text(status)
                result = self.run_workflow('setup', DASHBOARD_STATE=str(state))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.recreations(), [])
                self.assertEqual(state.read_text() if state.exists() else 'missing', status)

    def test_failed_recreation_reports_only_the_fixed_line(self):
        state = self.app / 'state'
        state.write_text('running')
        result = self.run_workflow('setup', DASHBOARD_STATE=str(state), FAIL_START='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(DASHBOARD_NOT_RECREATED, result.stderr)
        self.assertNotIn('Setup complete', result.stdout)
        self.assert_no_raw_text(result)

    def test_failed_dashboard_state_check_reports_the_fixed_line_without_docker_text(self):
        state = self.app / 'state'
        result = self.run_workflow('setup', DASHBOARD_STATE=str(state), FAIL_STATUS='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(DASHBOARD_NOT_RECREATED, result.stderr)
        self.assertEqual(self.recreations(), [])
        self.assertNotIn('Setup complete', result.stdout)
        self.assert_no_raw_text(result)

    def test_dashboard_of_another_checkout_keeps_its_fixed_line_and_is_not_recreated(self):
        state = self.app / 'state'
        state.write_text('running')
        foreign = self.root / 'another checkout'
        foreign.mkdir()
        result = self.run_workflow('setup', DASHBOARD_STATE=str(state), SERVICE_OWNER=str(foreign))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Dashboard container belongs to another Compose directory.', result.stderr)
        self.assertIn(DASHBOARD_NOT_RECREATED, result.stderr)
        self.assertEqual(self.recreations(), [])

    def test_fresh_mailbox_installs_without_backup_runner_or_recreation(self):
        self.install_fakes(installed_runner=False, install_team=False)
        result = self.run_workflow('setup', RUNNER_STATUS=self.running())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.root / '.team-runtime-backups').exists())
        self.assertEqual([step for step in self.steps() if step.startswith('runner')], [])
        self.assertEqual(self.recreations(), [])
        for name in ('team', 'install-team.sh', RUNNER_DIR / 'status_round_runner.py',
                     '.agents/skills/mailbox-orchestrator/SKILL.md'):
            self.assertTrue((self.root / name).is_file(), name)
        self.assertEqual((self.root / '.agents/skills/mailbox-orchestrator/SKILL.md').read_bytes(),
                         (self.app / 'workspace/.agents/skills/mailbox-orchestrator/SKILL.md').read_bytes())

    def mailbox_files(self):
        """Bytes, mode and mtime of every mailbox file outside the dashboard checkout."""
        files = {}
        for path in sorted(self.root.rglob('*')):
            relative = path.relative_to(self.root)
            if relative.parts[0] == 'dashboard' or path.is_dir():
                continue
            status = path.lstat()
            files[str(relative)] = (path.read_bytes() if path.is_file() else os.readlink(path),
                                    status.st_mode, status.st_mtime_ns)
        return files

    def test_repeated_setup_on_an_up_to_date_mailbox_changes_nothing(self):
        first = self.run_workflow('setup')
        self.assertEqual(first.returncode, 0, first.stderr)
        before = self.mailbox_files()
        second = self.run_workflow('setup')
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(self.mailbox_files(), before)
        self.assertFalse((self.root / '.team-runtime-backups').exists())
        self.assertFalse((self.root / 'decisions').exists())
        self.assertNotIn('NOTE', self.output(second))

    def test_every_new_failure_path_prints_only_its_fixed_line(self):
        state = self.app / 'state'
        cases = [
            ('status exits non-zero', {'RUNNER_STATUS': self.running(), 'RUNNER_STATUS_EXIT': '1'},
             RUNNER_UNREADABLE),
            ('status is not JSON', {'RUNNER_STATUS': 'Traceback RAW-RUNNER-DETAIL'}, RUNNER_UNREADABLE),
            ('stop fails', {'RUNNER_STATUS': self.running(), 'RUNNER_STOP_EXIT': '3'}, RUNNER_UNREADABLE),
            ('start fails', {'RUNNER_STATUS': self.running(), 'RUNNER_START_EXIT': '3'}, RUNNER_NOT_RESTARTED),
            ('sweep fails', {'SWEEP_EXIT': '2'}, SWEEP_INCOMPLETE),
            ('recreation fails', {'DASHBOARD_STATE': str(state), 'FAIL_START': '1'}, DASHBOARD_NOT_RECREATED),
            ('state check fails', {'DASHBOARD_STATE': str(state), 'FAIL_STATUS': '1'}, DASHBOARD_NOT_RECREATED),
            ('install fails after stop', {'RUNNER_STATUS': self.running(), 'INSTALL_EXIT': '1'}, RUNNER_STOPPED),
        ]
        for name, changes, fixed_line in cases:
            with self.subTest(name):
                state.write_text('running')
                self.reset_scenario()
                result = self.run_workflow('setup', **dict({'RUNNER_STATUS': '{"running": false}'}, **changes))
                self.assertIn(fixed_line, result.stderr)
                self.assert_no_raw_text(result)
                for line in result.stderr.splitlines():
                    self.assertRegex(line, r'^(ERROR|WARNING): [A-Z][^/]*\.$')
