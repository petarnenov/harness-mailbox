"""Per-harness telemetry opt-in of the mailbox launcher, without network or live mailbox."""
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
    'OTEL_SERVICE_NAME': 'claude-code',
    'OTEL_METRICS_EXPORTER': 'otlp',
    'OTEL_LOGS_EXPORTER': 'otlp',
    'OTEL_EXPORTER_OTLP_PROTOCOL': 'http/json',
    'OTEL_EXPORTER_OTLP_ENDPOINT': 'http://127.0.0.1:4318',
    'OTEL_METRICS_INCLUDE_ACCOUNT_UUID': 'false',
    'OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE': 'delta',
}


CODEX_CONFIG_EXPECTED = (
    'otel={exporter={otlp-http={endpoint="http://127.0.0.1:4318/v1/logs",protocol="json"}},'
    'trace_exporter="none",metrics_exporter="none",log_user_prompt=false,'
    'log_agent_responses=false,log_guardian_assessments=false,log_sse_deltas=false,tool_result={max_bytes=0}}'
)
COPILOT_SETTINGS_EXPECTED = {
    'COPILOT_OTEL_ENABLED': 'true',
    'COPILOT_OTEL_EXPORTER_TYPE': 'otlp-http',
    'OTEL_EXPORTER_OTLP_ENDPOINT': 'http://127.0.0.1:4318',
    'OTEL_EXPORTER_OTLP_PROTOCOL': 'http/json',
    'OTEL_INSTRUMENTATION_GENAI_CAPTURE_CONTENT': 'NO_CONTENT',
    'OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT': 'false',
    'OTEL_SERVICE_NAME': 'github-copilot',
}
INHERITED_TELEMETRY = {
    'OTEL_EXPORTER_OTLP_ENDPOINT': 'http://example.invalid:4318',
    'OTEL_EXPORTER_OTLP_PROTOCOL': 'grpc',
    'OTEL_EXPORTER_OTLP_HEADERS': 'authorization=synthetic',
    'OTEL_LOG_USER_PROMPTS': '1',
    'OTEL_LOG_ASSISTANT_RESPONSES': '1',
    'OTEL_LOG_TOOL_CONTENT': '1',
    'OTEL_INSTRUMENTATION_GENAI_CAPTURE_CONTENT': 'ALL',
    'OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT': 'true',
    'OTEL_RESOURCE_ATTRIBUTES': 'foo=bar',
    'OTEL_SERVICE_NAME': 'inherited',
    'OTEL_TRACES_EXPORTER': 'otlp',
    'OTEL_METRICS_EXPORTER': 'otlp',
    'OTEL_LOGS_EXPORTER': 'otlp',
    'COPILOT_OTEL_ENABLED': 'false',
    'COPILOT_OTEL_EXPORTER_TYPE': 'file',
    'COPILOT_OTEL_FILE_EXPORTER_PATH': '/synthetic/export.jsonl',
    **{f'OTEL_EXPORTER_OTLP_{signal}_{setting}': 'inherited'
       for signal in ('LOGS', 'METRICS', 'TRACES') for setting in ('ENDPOINT', 'HEADERS', 'PROTOCOL')},
}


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

    def test_unrelated_inherited_variables_are_kept_but_local_service_identity_is_fixed(self):
        self.opt_in()
        result = self.environment({'PATH': '/bin', 'OTEL_SERVICE_NAME': 'svc', 'HOME': '/h'})
        self.assertEqual(result['PATH'], '/bin')
        self.assertEqual(result['OTEL_SERVICE_NAME'], 'claude-code')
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
        descriptors = []

        def execvp(command, argv):
            captured.update(env=dict(os.environ), command=command, argv=list(argv))

        def wake(plugin, command, root, route, cwd):
            captured['wake'] = (list(command), root, route, cwd)

        environ = {'PATH': os.defpath, 'OTEL_LOG_USER_PROMPTS': '1',
                   'OTEL_RESOURCE_ATTRIBUTES': 'foo=bar', **(inherited or {})}
        argv = ['start', *role, '--harness', harness]
        original = os.getcwd()
        try:
            with (patch.dict(os.environ, environ, clear=True), patch.object(sys, 'argv', argv),
                  patch.object(socket, 'create_connection', refuse_network),
                  patch.object(socket.socket, 'connect', refuse_network),
                  patch.dict(namespace['main'].__globals__, {'mark_agent_pane': lambda root: None,
                                                            'launch_wakeable_codex': wake}),
                  patch('os.set_inheritable', side_effect=lambda fd, _: descriptors.append(fd)),
                  patch('os.execvp', execvp)):
                namespace['main']()
        finally:
            os.chdir(original)
            for fd in descriptors:
                os.close(fd)
        self.assertIn('argv', captured)
        self.assertEqual(captured['command'], captured['argv'][0])
        return captured

    def telemetry_vars(self, env):
        return {name: value for name, value in env.items()
                if name.startswith(('OTEL_', 'COPILOT_OTEL_', 'CLAUDE_CODE_ENABLE_TELEMETRY'))}

    def test_claude_worker_applies_telemetry_without_network(self):
        env = self.launch('claude', 'worker', 'sample', '--worker-number', '3')['env']
        for name, value in TELEMETRY_SETTINGS_EXPECTED.items():
            self.assertEqual(env[name], value, name)
        self.assertNotIn('OTEL_LOG_USER_PROMPTS', env)
        self.assertEqual(env['OTEL_RESOURCE_ATTRIBUTES'],
                         'mailbox.project=sample,mailbox.role=worker,mailbox.worker=3')

    def test_claude_orchestrator_applies_telemetry_without_worker_attribute(self):
        env = self.launch('claude', 'orchestrator')['env']
        self.assertEqual(env['CLAUDE_CODE_ENABLE_TELEMETRY'], '1')
        self.assertEqual(env['OTEL_RESOURCE_ATTRIBUTES'],
                         'mailbox.project=orchestrator,mailbox.role=orchestrator')

    def test_claude_without_telemetry_directory_keeps_environment(self):
        env = self.launch('claude', 'worker', 'sample', telemetry=False)['env']
        self.assertEqual(env['OTEL_LOG_USER_PROMPTS'], '1')
        self.assertEqual(env['OTEL_RESOURCE_ATTRIBUTES'], 'foo=bar')
        self.assertNotIn('CLAUDE_CODE_ENABLE_TELEMETRY', env)

    def test_codex_worker_uses_complete_local_otel_table_and_sanitized_environment(self):
        result = self.launch('codex', 'worker', 'sample', '--worker-number', '3',
                             '--model', 'synthetic-model', '--reasoning-effort', 'high',
                             inherited={**INHERITED_TELEMETRY, 'KEEP': 'yes'})
        env, argv = result['env'], result['argv']
        self.assertEqual(self.telemetry_vars(env), {
            'OTEL_RESOURCE_ATTRIBUTES': 'mailbox.project=sample,mailbox.role=worker,mailbox.worker=3',
        })
        self.assertEqual(env['KEEP'], 'yes')
        self.assertEqual(argv[:-1], ['codex', '--no-daemon', '-c', CODEX_CONFIG_EXPECTED,
                                    '--model', 'synthetic-model', '-c', 'model_reasoning_effort="high"', '--'])
        self.assertIn('HARNESS_MAILBOX_ROUTE', argv[-1])
        self.assertEqual(result['wake'], (argv, self.root, 'sample', self.project))

    def test_copilot_worker_uses_local_exporter_without_content_or_inherited_settings(self):
        result = self.launch('copilot', 'worker', 'sample', '--worker-number', '3',
                             '--model', 'synthetic-model', '--reasoning-effort', 'low',
                             inherited={**INHERITED_TELEMETRY, 'KEEP': 'yes'})
        env = result['env']
        self.assertEqual(self.telemetry_vars(env), {
            **COPILOT_SETTINGS_EXPECTED,
            'OTEL_RESOURCE_ATTRIBUTES': 'mailbox.project=sample,mailbox.role=worker,mailbox.worker=3',
        })
        self.assertEqual(env['KEEP'], 'yes')
        self.assertEqual(result['argv'], [
            'copilot', '-C', str(self.project), '--experimental', '--plugin-dir',
            str(self.script.parent), '--agent', 'mailbox-worker', '--add-dir', str(self.root),
            '--model', 'synthetic-model', '--reasoning-effort', 'low',
        ])
        self.assertNotIn('wake', result)

    def test_non_claude_orchestrator_has_no_worker_attribute(self):
        for harness in ('codex', 'copilot'):
            with self.subTest(harness=harness):
                result = self.launch(harness, 'orchestrator', inherited=INHERITED_TELEMETRY)
                expected = COPILOT_SETTINGS_EXPECTED if harness == 'copilot' else {}
                self.assertEqual(self.telemetry_vars(result['env']), {
                    **expected, 'OTEL_RESOURCE_ATTRIBUTES': 'mailbox.project=orchestrator,mailbox.role=orchestrator',
                })
                if harness == 'codex':
                    self.assertEqual(result['argv'][:-1], ['codex', '--no-daemon', '-c', CODEX_CONFIG_EXPECTED, '--'])
                    self.assertEqual(result['wake'], (result['argv'], self.root, 'orchestrator', self.root))
                else:
                    self.assertIn('mailbox-orchestrator', result['argv'])

    def test_non_claude_without_opt_in_keeps_inherited_settings_and_normal_argv(self):
        for harness in ('codex', 'copilot'):
            with self.subTest(harness=harness):
                result = self.launch(harness, 'worker', 'sample', telemetry=False, inherited=INHERITED_TELEMETRY)
                self.assertEqual(self.telemetry_vars(result['env']), INHERITED_TELEMETRY)
                if harness == 'codex':
                    self.assertEqual(result['argv'][:-1], ['codex', '--no-daemon', '--'])
                    self.assertEqual(result['wake'], (result['argv'], self.root, 'sample', self.project))
                else:
                    self.assertEqual(result['argv'], [
                        'copilot', '-C', str(self.project), '--experimental', '--plugin-dir',
                        str(self.script.parent), '--agent', 'mailbox-worker', '--add-dir', str(self.root),
                    ])

    def test_non_claude_file_or_symlink_does_not_enable_telemetry(self):
        marker = self.root / 'telemetry'
        target = self.root / 'elsewhere'
        target.mkdir()
        for kind in ('file', 'symlink'):
            if kind == 'file':
                marker.write_text('synthetic marker', encoding='utf-8')
            else:
                marker.symlink_to(target, target_is_directory=True)
            try:
                for harness in ('codex', 'copilot'):
                    with self.subTest(kind=kind, harness=harness):
                        result = self.launch(harness, 'orchestrator', telemetry=False,
                                             inherited=INHERITED_TELEMETRY)
                        self.assertEqual(self.telemetry_vars(result['env']), INHERITED_TELEMETRY)
                        if harness == 'codex':
                            self.assertEqual(result['argv'][:-1], ['codex', '--no-daemon', '--'])
            finally:
                marker.unlink()

    def test_non_claude_reporter_is_not_a_telemetry_enabled_agent(self):
        for harness in ('codex', 'copilot'):
            with self.subTest(harness=harness):
                result = self.launch(harness, 'watcher', inherited=INHERITED_TELEMETRY)
                self.assertEqual(self.telemetry_vars(result['env']), INHERITED_TELEMETRY)
                reporter = self.script.with_name('watcher_reporter.py')
                self.assertTrue(reporter.is_file())
                self.assertEqual(result['argv'], [sys.executable, '-u', str(reporter), str(self.root)])
                self.assertNotIn('wake', result)

    def test_claude_watcher_keeps_native_telemetry_role(self):
        result = self.launch('claude', 'watcher')
        self.assertEqual(self.telemetry_vars(result['env']), {
            **TELEMETRY_SETTINGS_EXPECTED,
            'OTEL_RESOURCE_ATTRIBUTES': 'mailbox.project=watcher,mailbox.role=watcher',
        })
        self.assertEqual(result['argv'][0], 'claude')
        self.assertEqual(result['argv'][-2:], ['--', '/loop 15m /mailbox-watcher'])


if __name__ == '__main__':
    unittest.main()
