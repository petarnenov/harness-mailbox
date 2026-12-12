"""Claude Code telemetry opt-in of the mailbox launcher (Contract A), without network or live mailbox."""
import json
import os
from pathlib import Path
import runpy
import shutil
import socket
import sys
import tempfile
import unittest
from unittest.mock import patch


LAUNCHER = Path(__file__).resolve().parents[1] / 'workspace' / 'copilot-mailbox' / 'start'
TELEMETRY_SETTINGS_EXPECTED = {
    'CLAUDE_CODE_ENABLE_TELEMETRY': '1',
    'OTEL_METRICS_EXPORTER': 'otlp',
    'OTEL_LOGS_EXPORTER': 'otlp',
    'OTEL_EXPORTER_OTLP_PROTOCOL': 'http/json',
    'OTEL_EXPORTER_OTLP_ENDPOINT': 'http://127.0.0.1:4318',
    'OTEL_METRICS_INCLUDE_ACCOUNT_UUID': 'false',
    'OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE': 'delta',
}


CODE_MODE = 'CLAUDE_CODE_EXPERIMENTAL_CODE_MODE'


def refuse_network(*args, **kwargs):
    raise AssertionError('the launcher opened a network connection')


class TelemetryEnvironmentTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.launcher = runpy.run_path(str(LAUNCHER))

    def environment(self, environ, route='sample', worker=True, number='2'):
        return self.launcher['telemetry_environment'](environ, self.root, route, worker, number)

    def test_telemetry_environment_itself_carries_no_code_mode_variable(self):
        (self.root / 'telemetry').mkdir()
        self.assertNotIn(CODE_MODE, self.environment({'PATH': '/bin'}))

    def opt_in(self):
        (self.root / 'telemetry').mkdir()

    def test_without_telemetry_directory_returns_unchanged_copy(self):
        environ = {'OTEL_LOG_USER_PROMPTS': '1', 'KEEP': 'x'}
        result = self.environment(environ)
        self.assertEqual(result, environ)
        self.assertIsNot(result, environ)

    def test_symlinked_telemetry_directory_returns_unchanged_copy(self):
        target = self.root / 'elsewhere'
        target.mkdir()
        (self.root / 'telemetry').symlink_to(target)
        environ = {'OTEL_LOG_USER_PROMPTS': '1'}
        result = self.environment(environ)
        self.assertEqual(result, environ)
        self.assertIsNot(result, environ)
        self.assertFalse(self.launcher['telemetry_requested'](self.root))

    def test_regular_file_named_telemetry_returns_unchanged_copy(self):
        (self.root / 'telemetry').write_text('x', encoding='utf-8')
        environ = {'OTEL_TRACES_EXPORTER': 'otlp'}
        result = self.environment(environ)
        self.assertEqual(result, environ)
        self.assertIsNot(result, environ)
        self.assertFalse(self.launcher['telemetry_requested'](self.root))

    def test_real_directory_requests_telemetry(self):
        self.opt_in()
        self.assertTrue(self.launcher['telemetry_requested'](self.root))

    def test_real_directory_sets_exactly_the_seven_settings(self):
        self.opt_in()
        self.assertEqual(self.launcher['TELEMETRY_SETTINGS'], TELEMETRY_SETTINGS_EXPECTED)
        result = self.environment({})
        for name, value in TELEMETRY_SETTINGS_EXPECTED.items():
            self.assertEqual(result[name], value, name)
        self.assertEqual(set(result), set(TELEMETRY_SETTINGS_EXPECTED) | {'OTEL_RESOURCE_ATTRIBUTES'})

    def test_seven_settings_override_inherited_values(self):
        self.opt_in()
        inherited = {name: 'inherited' for name in TELEMETRY_SETTINGS_EXPECTED}
        result = self.environment(inherited)
        for name, value in TELEMETRY_SETTINGS_EXPECTED.items():
            self.assertEqual(result[name], value, name)

    def test_inherited_cumulative_temporality_is_overridden_with_delta(self):
        self.opt_in()
        result = self.environment({'OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE': 'cumulative'})
        self.assertEqual(result['OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE'], 'delta')

    def test_there_are_nineteen_dropped_names(self):
        self.assertEqual(len(self.launcher['TELEMETRY_DROPPED']), 19)

    def test_each_dropped_name_is_removed_when_inherited(self):
        self.opt_in()
        for name in sorted(self.launcher['TELEMETRY_DROPPED']):
            with self.subTest(name=name):
                result = self.environment({name: 'inherited'})
                self.assertNotIn(name, result)

    def test_inherited_resource_attributes_are_replaced(self):
        self.opt_in()
        result = self.environment({'OTEL_RESOURCE_ATTRIBUTES': 'foo=bar'})
        self.assertEqual(result['OTEL_RESOURCE_ATTRIBUTES'],
                         'mailbox.project=sample,mailbox.role=worker,mailbox.worker=2')

    def test_orchestrator_has_no_worker_attribute(self):
        self.opt_in()
        result = self.environment({}, route='orchestrator', worker=False, number='1')
        self.assertEqual(result['OTEL_RESOURCE_ATTRIBUTES'],
                         'mailbox.project=orchestrator,mailbox.role=orchestrator')

    def test_worker_has_worker_attribute(self):
        self.opt_in()
        result = self.environment({}, number='7')
        self.assertIn('mailbox.worker=7', result['OTEL_RESOURCE_ATTRIBUTES'].split(','))

    def test_route_with_special_characters_is_percent_encoded(self):
        self.opt_in()
        result = self.environment({}, route='a b,c=d/é')
        self.assertEqual(result['OTEL_RESOURCE_ATTRIBUTES'],
                         'mailbox.project=a%20b%2Cc%3Dd%2F%C3%A9,mailbox.role=worker,mailbox.worker=2')

    def test_input_environment_is_not_mutated(self):
        self.opt_in()
        environ = {'OTEL_LOG_USER_PROMPTS': '1', 'OTEL_RESOURCE_ATTRIBUTES': 'foo=bar', 'KEEP': 'x'}
        snapshot = dict(environ)
        self.environment(environ)
        self.assertEqual(environ, snapshot)

    def test_unrelated_inherited_variables_are_kept(self):
        self.opt_in()
        result = self.environment({'PATH': '/bin', 'OTEL_SERVICE_NAME': 'svc', 'HOME': '/h'})
        self.assertEqual(result['PATH'], '/bin')
        self.assertEqual(result['OTEL_SERVICE_NAME'], 'svc')
        self.assertEqual(result['HOME'], '/h')

    def test_building_the_environment_opens_no_socket(self):
        self.opt_in()
        with patch.object(socket, 'create_connection', refuse_network), \
                patch.object(socket.socket, 'connect', refuse_network):
            self.environment({})


class MainTelemetryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        base = Path(directory.name).resolve()
        self.root = base / 'mailbox'
        self.project = base / 'project'
        self.project.mkdir()
        plugin = self.root / 'copilot-mailbox'
        shutil.copytree(LAUNCHER.parent, plugin)
        (self.root / 'projects.json').write_text(json.dumps({'projects': [
            {'id': 'sample', 'working_directory': str(self.project)}]}), encoding='utf-8')
        self.script = plugin / 'start'
        original = os.getcwd()
        self.addCleanup(os.chdir, original)

    def launch(self, harness, *role, telemetry=True, inherited=None):
        """Run main() to the exec point and return the environment it would exec with."""
        if telemetry:
            (self.root / 'telemetry').mkdir(exist_ok=True)
        namespace = runpy.run_path(str(self.script))
        captured = {}

        def execvp(command, argv):
            captured.update(os.environ)

        environ = {'PATH': os.environ.get('PATH', ''), 'OTEL_LOG_USER_PROMPTS': '1',
                   'OTEL_RESOURCE_ATTRIBUTES': 'foo=bar', **(inherited or {})}
        argv = ['start', *role, '--harness', harness]
        with patch.dict(os.environ, environ, clear=True), patch.object(sys, 'argv', argv), \
                patch.object(socket, 'create_connection', refuse_network), \
                patch.object(socket.socket, 'connect', refuse_network), \
                patch.dict(namespace['main'].__globals__, {'mark_agent_pane': lambda root: None,
                                       'launch_wakeable_codex': lambda *a: None}), \
                patch('os.execvp', execvp):
            namespace['main']()
        return captured

    def test_claude_worker_applies_telemetry_without_network(self):
        env = self.launch('claude', 'worker', 'sample', '--worker-number', '3')
        for name, value in TELEMETRY_SETTINGS_EXPECTED.items():
            self.assertEqual(env[name], value, name)
        self.assertNotIn('OTEL_LOG_USER_PROMPTS', env)
        self.assertEqual(env['OTEL_RESOURCE_ATTRIBUTES'],
                         'mailbox.project=sample,mailbox.role=worker,mailbox.worker=3')

    def test_claude_orchestrator_applies_telemetry_without_worker_attribute(self):
        env = self.launch('claude', 'orchestrator')
        self.assertEqual(env['CLAUDE_CODE_ENABLE_TELEMETRY'], '1')
        self.assertEqual(env['OTEL_RESOURCE_ATTRIBUTES'],
                         'mailbox.project=orchestrator,mailbox.role=orchestrator')

    def test_claude_without_telemetry_directory_keeps_environment(self):
        env = self.launch('claude', 'worker', 'sample', telemetry=False)
        self.assertEqual(env['OTEL_LOG_USER_PROMPTS'], '1')
        self.assertEqual(env['OTEL_RESOURCE_ATTRIBUTES'], 'foo=bar')
        self.assertNotIn('CLAUDE_CODE_ENABLE_TELEMETRY', env)

    def test_claude_worker_runs_in_code_mode_with_and_without_telemetry(self):
        for telemetry in (True, False):
            with self.subTest(telemetry=telemetry):
                self.assertEqual(self.launch('claude', 'worker', 'sample', telemetry=telemetry)[CODE_MODE], '1')

    def test_claude_orchestrator_runs_in_code_mode_with_telemetry(self):
        self.assertEqual(self.launch('claude', 'orchestrator')[CODE_MODE], '1')

    def test_claude_orchestrator_runs_in_code_mode_without_telemetry(self):
        self.assertEqual(self.launch('claude', 'orchestrator', telemetry=False)[CODE_MODE], '1')

    def test_claude_code_mode_overrides_an_inherited_value(self):
        for telemetry in (True, False):
            with self.subTest(telemetry=telemetry):
                env = self.launch('claude', 'worker', 'sample', telemetry=telemetry, inherited={CODE_MODE: '0'})
                self.assertEqual(env[CODE_MODE], '1')

    def test_claude_code_mode_keeps_telemetry_and_other_inherited_variables(self):
        env = self.launch('claude', 'worker', 'sample', inherited={'EXAMPLE_KEPT': 'yes'})
        self.assertEqual(env['EXAMPLE_KEPT'], 'yes')
        self.assertNotIn('OTEL_LOG_USER_PROMPTS', env)
        for name, value in TELEMETRY_SETTINGS_EXPECTED.items():
            self.assertEqual(env[name], value, name)

    def test_other_harnesses_add_no_code_mode_variable(self):
        for harness in ('codex', 'copilot'):
            with self.subTest(harness=harness):
                self.assertNotIn(CODE_MODE, self.launch(harness, 'worker', 'sample'))

    def test_other_harnesses_keep_an_inherited_code_mode_value(self):
        for harness in ('codex', 'copilot'):
            with self.subTest(harness=harness):
                self.assertEqual(self.launch(harness, 'worker', 'sample', inherited={CODE_MODE: '0'})[CODE_MODE], '0')

    def test_other_harnesses_leave_otel_environment_untouched(self):
        for harness in ('codex', 'copilot'):
            with self.subTest(harness=harness):
                env = self.launch(harness, 'worker', 'sample')
                self.assertEqual(env['OTEL_LOG_USER_PROMPTS'], '1')
                self.assertEqual(env['OTEL_RESOURCE_ATTRIBUTES'], 'foo=bar')
                for name in TELEMETRY_SETTINGS_EXPECTED:
                    self.assertNotIn(name, env)


if __name__ == '__main__':
    unittest.main()
