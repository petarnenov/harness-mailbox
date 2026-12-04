"""Static and behavioral checks of the telemetry collector deployment: compose service, collector config, Make targets and workflow refusals."""
import re
import unittest
from pathlib import Path

import server
from test_workflow import WorkflowFixture

SOURCE = Path(__file__).resolve().parents[1]
PINNED_IMAGE = 'otel/opentelemetry-collector-contrib:0.166.0@sha256:3e18fe04181de50bdd72e23ad4a4d6214b54351e63d496f1c58127cc4541ad7f'
MOUNT_PREFIX = '${MAILBOX_ROOT:?Set MAILBOX_ROOT to an existing mailbox data directory}'
EVENTS = ('api_request', 'api_error', 'tool_result')
METRIC = 'claude_code.active_time.total'
IDENTITY_KEYS = {'service.name', 'mailbox.project', 'mailbox.role', 'mailbox.worker'}
RECORD_KEYS = {'event.name', 'event.timestamp', 'session.id', 'cost_usd', 'input_tokens', 'output_tokens', 'cache_read_tokens', 'success'}
POINT_KEYS = {'session.id', 'type'}
CONTENT_KEYS = ('user.email', 'user.id', 'user.account_uuid', 'user.account_id', 'organization.id', 'prompt', 'response', 'tool_parameters',
                'tool_input', 'error')
SYMLINK_REFUSAL = 'The telemetry path is a symbolic link; remove it and run make telemetry-up again.'
FALLBACK_REFUSAL = 'Telemetry needs a mailbox the dashboard can run as your user for; see README.'


def read(relative):
    return (SOURCE / relative).read_text()


def service_block(compose, name):
    """The indented lines of one service of compose.yaml."""
    lines = compose.splitlines()
    start = lines.index(f'  {name}:')
    block = []
    for line in lines[start + 1:]:
        if re.match(r'^  \S', line):
            break
        block.append(line)
    return block


def list_under(block, key):
    """The items of a block-style YAML list below a key of a service."""
    lines = iter(block)
    for line in lines:
        if line == f'    {key}:':
            break
    items = []
    for line in lines:
        item = re.match(r'^      - (.*)$', line)
        if not item:
            break
        items.append(item.group(1).strip('"'))
    return items


def scalar(block, key):
    values = [line.split(':', 1)[1].strip() for line in block if line.startswith(f'    {key}:')]
    return values[0] if values else None


def keep_keys(collector):
    return [set(re.findall(r'"([^"]+)"', group)) for group in re.findall(r'keep_keys\(attributes, \[(.*?)\]\)', collector)]


class ComposeTelemetryServiceTests(unittest.TestCase):
    def setUp(self):
        self.compose = read('compose.yaml')
        self.block = service_block(self.compose, 'telemetry')

    def test_the_image_is_pinned_by_version_and_digest(self):
        self.assertEqual(PINNED_IMAGE, scalar(self.block, 'image'))
        self.assertEqual(1, self.compose.count('image:'))

    def test_the_collector_starts_only_with_the_telemetry_profile(self):
        self.assertEqual('["telemetry"]', scalar(self.block, 'profiles'))
        self.assertIsNone(scalar(service_block(self.compose, 'dashboard'), 'profiles'))

    def test_the_only_published_port_is_the_loopback_collector_port(self):
        self.assertEqual(['127.0.0.1:4318:4318'], list_under(self.block, 'ports'))
        self.assertNotIn('0.0.0.0:', self.compose)

    def test_the_container_is_hardened_like_the_dashboard(self):
        self.assertEqual('true', scalar(self.block, 'read_only'))
        self.assertEqual(['/tmp'], list_under(self.block, 'tmpfs'))
        self.assertEqual(['ALL'], list_under(self.block, 'cap_drop'))
        self.assertEqual(['no-new-privileges:true'], list_under(self.block, 'security_opt'))
        self.assertEqual('unless-stopped', scalar(self.block, 'restart'))

    def test_the_collector_runs_as_the_selected_user_with_an_unprivileged_default(self):
        self.assertEqual('"${TELEMETRY_USER:-10001:10001}"', scalar(self.block, 'user'))

    def test_the_only_writable_mount_is_the_telemetry_directory(self):
        mounts = list_under(self.block, 'volumes')
        writable = [mount for mount in mounts if mount.endswith(':rw')]
        self.assertEqual([MOUNT_PREFIX + '/telemetry:/telemetry:rw'], writable)
        self.assertEqual(['./otel/collector.yaml:/etc/otelcol-contrib/config.yaml:ro'], [m for m in mounts if m not in writable])

    def test_no_mount_gives_the_collector_the_whole_mailbox_or_a_socket(self):
        for mount in list_under(self.block, 'volumes'):
            with self.subTest(mount):
                self.assertNotIn('docker.sock', mount)
                self.assertNotEqual(MOUNT_PREFIX, mount.split(':/')[0])

    def test_the_dashboard_service_still_mounts_the_mailbox_read_only_and_is_unchanged(self):
        dashboard = service_block(self.compose, 'dashboard')
        self.assertEqual([MOUNT_PREFIX + ':/data:ro'], list_under(dashboard, 'volumes'))
        self.assertEqual(['127.0.0.1:17171:8080'], list_under(dashboard, 'ports'))
        self.assertEqual('true', scalar(dashboard, 'read_only'))
        self.assertEqual(['ALL'], list_under(dashboard, 'cap_drop'))
        self.assertEqual(['no-new-privileges:true'], list_under(dashboard, 'security_opt'))
        self.assertEqual('"${DASHBOARD_USER:-65534:65534}"', scalar(dashboard, 'user'))
        self.assertNotIn(':rw', ' '.join(dashboard))
        self.assertNotIn('telemetry', ' '.join(dashboard))

    def test_the_collector_is_started_with_the_mounted_configuration(self):
        self.assertEqual('["--config", "/etc/otelcol-contrib/config.yaml"]', scalar(self.block, 'command'))


class CollectorConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.config = read('otel/collector.yaml')

    def test_the_filter_keeps_only_the_three_events_and_the_active_time_metric(self):
        for name in EVENTS:
            with self.subTest(name):
                self.assertIn(f'attributes["event.name"] != "{name}"', self.config)
        self.assertEqual(3, self.config.count('attributes["event.name"] != '))
        self.assertIn(f'name != "{METRIC}"', self.config)
        self.assertEqual(1, self.config.count("- 'name != "))
        for name in ('user_prompt', 'assistant_response', 'tool_decision'):
            self.assertNotIn(name, self.config)

    def test_the_filter_drops_what_matches_none_of_the_three_events(self):
        condition, = re.findall(r"- '(attributes\[\"event.name\"\] != .*)'", self.config)
        self.assertEqual(2, condition.count(' and '))
        self.assertNotIn(' or ', condition)

    def test_attribute_allowlists_hold_only_identity_event_and_usage_keys(self):
        self.assertEqual([IDENTITY_KEYS, set(), RECORD_KEYS, IDENTITY_KEYS, set(), POINT_KEYS,
                          IDENTITY_KEYS, set(), {'conversation.id', 'event.name', 'event.timestamp', 'event.kind', 'success',
                                              'input_token_count', 'output_token_count', 'cached_token_count', 'usage.estimated_usd',
                                              'http.response.status_code'},
                          IDENTITY_KEYS, set(), {'gen_ai.conversation.id', 'gen_ai.usage.input_tokens', 'gen_ai.usage.output_tokens',
                                              'gen_ai.usage.cache_read.input_tokens', 'status.code', 'process.exit.code'}],
                         keep_keys(self.config))

    def test_no_identity_or_content_attribute_is_named_anywhere_in_the_configuration(self):
        for key in CONTENT_KEYS:
            with self.subTest(key):
                self.assertNotIn(f'"{key}"', self.config)

    def test_a_failing_statement_stops_the_pipeline_instead_of_exporting_unfiltered_data(self):
        self.assertEqual(['propagate'] * 6, re.findall(r'error_mode: (\w+)', self.config))

    def test_rotation_keeps_files_below_the_reader_limit_with_bounded_backups_and_days(self):
        self.assertEqual(['3'] * 3, re.findall(r'max_megabytes: (\d+)', self.config))
        self.assertLess(3 * 1024 * 1024, server.TELEMETRY_FILE_BYTES)
        self.assertEqual(['40'] * 3, re.findall(r'max_backups: (\d+)', self.config))
        self.assertEqual(['7'] * 3, re.findall(r'max_days: (\d+)', self.config))
        self.assertEqual(3, self.config.count('localtime: false'))

    def test_exporters_write_separate_json_files_into_the_mounted_directory(self):
        self.assertEqual(['claude-code', 'codex', 'copilot'], re.findall(r'path: /telemetry/([\w-]+)\.jsonl', self.config))
        self.assertEqual(3, self.config.count('format: json'))
        self.assertEqual(2, self.config.count('exporters: [file/claude]'))

    def test_only_four_pipelines_exist_with_filtering_before_export(self):
        pipelines = self.config.split('pipelines:')[1]
        expected = [('logs', 'claude'), ('metrics', 'claude'), ('logs/codex', 'codex'), ('traces/copilot', 'copilot')]
        self.assertEqual([name for name, _ in expected], re.findall(r'^    ([\w/]+):$', pipelines, re.M))
        for name, host in expected:
            with self.subTest(name=name):
                self.assertIn(f'    {name}:\n      receivers: [otlp]\n      processors: [filter/{host}, transform/{host}, batch]\n'
                              f'      exporters: [file/{host}]', pipelines)

    def test_new_host_filters_require_conversation_and_provider_operations(self):
        codex = '\n'.join(service_block(self.config, 'filter/codex'))
        copilot = '\n'.join(service_block(self.config, 'filter/copilot'))
        self.assertIn('not IsString(attributes["conversation.id"]) or attributes["conversation.id"] == ""', codex)
        self.assertIn('not IsString(attributes["gen_ai.conversation.id"]) or attributes["gen_ai.conversation.id"] == ""', copilot)
        self.assertEqual({'codex.websocket_request', 'codex.api_request', 'codex.sse_event', 'codex.tool_result', 'codex.turn_cost'},
                         set(re.findall(r'attributes\["event.name"\] == "([^"]+)"', codex)))
        self.assertIn('attributes["event.name"] == "codex.sse_event" and attributes["event.kind"] == "response.completed"', codex)
        self.assertIn('not (attributes["gen_ai.operation.name"] == "chat" or attributes["gen_ai.operation.name"] == "execute_tool")', copilot)

    def test_host_transforms_scrub_non_attribute_content_and_canonicalize_dynamic_names(self):
        claude = '\n'.join(service_block(self.config, 'transform/claude'))
        codex = '\n'.join(service_block(self.config, 'transform/codex'))
        copilot = '\n'.join(service_block(self.config, 'transform/copilot'))
        for block in (claude, codex, copilot):
            for statement in ('set(resource.schema_url, "")', 'set(scope.schema_url, "")', 'set(name, "")',
                              'set(version, "")', 'keep_keys(attributes, [])'):
                self.assertIn(statement, block)
        self.assertEqual(2, claude.count('set(scope.schema_url, "")'))
        for statement in ('set(body, attributes["event.name"])', 'set(event_name, "")', 'set(severity_text, "")'):
            self.assertIn(statement, claude)
        for statement in ('set(body, "event")', 'set(event_name, "")', 'set(severity_text, "")'):
            self.assertIn(statement, codex)
        for statement in ('set(status.message, "")', 'set(trace_state, "")', 'set(events, nil)', 'set(links, nil)'):
            self.assertIn(statement, copilot)
        for operation in ('chat', 'execute_tool'):
            statement = f'set(name, "{operation}") where attributes["gen_ai.operation.name"] == "{operation}"'
            self.assertIn(statement, copilot)
            self.assertLess(copilot.index(statement), copilot.index('keep_keys(attributes, ["gen_ai.conversation.id"'))

    def test_the_receiver_listens_only_for_otlp_http_and_batches_stay_small(self):
        self.assertIn('http:\n        endpoint: 0.0.0.0:4318', self.config)
        self.assertNotIn('grpc', self.config)
        self.assertEqual(['100', '200'], re.findall(r'send_batch(?:_max)?_size: (\d+)', self.config))

    def test_the_collector_reports_no_own_metrics(self):
        self.assertIn('level: none', self.config)


class MakeAndIgnoreTests(unittest.TestCase):
    def test_make_has_telemetry_targets_that_call_the_workflow_script(self):
        makefile = read('Makefile')
        phony = next(line for line in makefile.splitlines() if line.startswith('.PHONY'))
        for target in ('telemetry-up', 'telemetry-down'):
            with self.subTest(target):
                self.assertIn(f' {target} ', phony)
                self.assertRegex(makefile, rf'(?m)^{target}: ## .+\n\t@sh scripts/workflow\.sh {target}$')

    def test_the_default_up_and_restart_do_not_start_the_collector(self):
        workflow = read('scripts/workflow.sh')
        for command in ('up) ', 'restart) '):
            with self.subTest(command):
                line = next(line for line in workflow.splitlines() if line.strip().startswith(command))
                self.assertNotIn('telemetry', line)
        self.assertNotIn('--profile', next(line for line in workflow.splitlines() if line.strip().startswith('down)')))

    def test_the_telemetry_directory_stays_out_of_git_and_the_image_context(self):
        self.assertIn('/telemetry/', read('.gitignore').splitlines())
        self.assertIn('telemetry', read('.dockerignore').splitlines())

    def test_the_collector_runs_as_the_dashboard_user(self):
        self.assertIn('TELEMETRY_USER=$DASHBOARD_USER', read('scripts/workflow.sh'))


class TelemetryWorkflowTests(WorkflowFixture):
    OWNER = '4242:4243'

    def setUp(self):
        super().setUp()
        # A fixed owner keeps these cases independent of the user that runs the tests (the tools image runs as 65534).
        stat = self.home / 'test-tools' / 'stat'
        stat.write_text(f'#!/bin/sh\nprintf "%s\\n" {self.OWNER}\n')
        stat.chmod(0o755)

    def mailbox(self, name='telemetry mailbox'):
        mailbox = Path(self.temp.name).resolve() / name
        mailbox.mkdir(mode=0o700)
        (mailbox / 'projects.json').write_text('{"projects":[]}')
        return mailbox

    def compose_commands(self):
        return [call['args'][7:] for call in self.calls() if call['args'][0] == 'compose' and '--help' not in call['args']]

    def starts(self):
        return [command for command in self.compose_commands() if 'up' in command]

    def test_the_fallback_identity_is_refused_with_the_fixed_line_and_nothing_is_started(self):
        mailbox = self.mailbox()
        (mailbox / '.env').touch(mode=0o600)
        result = self.run_workflow('telemetry-up', MAILBOX_ROOT=str(mailbox))
        self.assertNotEqual(0, result.returncode)
        self.assertIn(FALLBACK_REFUSAL, result.stdout + result.stderr)
        self.assertEqual([], self.starts())
        self.assertFalse((mailbox / 'telemetry').exists())

    def test_every_fallback_cause_refuses_telemetry(self):
        for marker in ('.git', '.env', '.env.local'):
            with self.subTest(marker=marker):
                self.log.unlink(missing_ok=True)
                mailbox = self.mailbox('mailbox with ' + marker)
                if marker == '.git':
                    (mailbox / marker).mkdir()
                else:
                    (mailbox / marker).touch(mode=0o600)
                result = self.run_workflow('telemetry-up', MAILBOX_ROOT=str(mailbox))
                self.assertNotEqual(0, result.returncode)
                self.assertIn(FALLBACK_REFUSAL, result.stdout + result.stderr)
                self.assertEqual([], self.starts())

    def test_a_symlinked_telemetry_path_is_refused_without_following_or_starting(self):
        mailbox = self.mailbox()
        target = Path(self.temp.name).resolve() / 'elsewhere'
        target.mkdir()
        (mailbox / 'telemetry').symlink_to(target, target_is_directory=True)
        result = self.run_workflow('telemetry-up', MAILBOX_ROOT=str(mailbox))
        self.assertNotEqual(0, result.returncode)
        self.assertIn(SYMLINK_REFUSAL, result.stdout + result.stderr)
        self.assertEqual([], self.starts())
        self.assertEqual([], list(target.iterdir()))

    def test_a_mailbox_owned_by_the_user_gets_the_directory_and_only_the_collector_service_starts(self):
        mailbox = self.mailbox()
        result = self.run_workflow('telemetry-up', MAILBOX_ROOT=str(mailbox))
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertTrue((mailbox / 'telemetry').is_dir())
        self.assertFalse((mailbox / 'telemetry').is_symlink())
        start, = self.starts()
        self.assertEqual(['--profile', 'telemetry', 'up', '-d', '--wait', 'telemetry'], start)
        started, = [call for call in self.calls() if call['args'][7:9] == ['--profile', 'telemetry'] and 'up' in call['args']]
        self.assertEqual(self.OWNER, started['user'])

    def test_an_existing_telemetry_directory_keeps_its_files(self):
        mailbox = self.mailbox()
        (mailbox / 'telemetry').mkdir()
        (mailbox / 'telemetry' / 'claude-code.jsonl').write_text('kept\n')
        self.assertEqual(0, self.run_workflow('telemetry-up', MAILBOX_ROOT=str(mailbox)).returncode)
        self.assertEqual('kept\n', (mailbox / 'telemetry' / 'claude-code.jsonl').read_text())

    def test_telemetry_down_stops_and_removes_only_the_collector(self):
        mailbox = self.mailbox()
        result = self.run_workflow('telemetry-down', MAILBOX_ROOT=str(mailbox))
        self.assertEqual(0, result.returncode, result.stderr)
        commands = [command for command in self.compose_commands() if command[:2] == ['--profile', 'telemetry']]
        self.assertEqual([['--profile', 'telemetry', 'stop', 'telemetry'], ['--profile', 'telemetry', 'rm', '--force', 'telemetry']], commands)
        self.assertFalse([command for command in self.compose_commands() if 'down' in command or 'dashboard' in command])
        self.assertFalse((mailbox / 'telemetry').exists())


if __name__ == '__main__':
    unittest.main()
