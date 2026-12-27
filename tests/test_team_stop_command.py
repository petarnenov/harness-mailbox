"""Orchestrator command that stops the whole team from its own prompt, detached from the panes it closes."""
import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, call, patch


PLUGIN = Path(__file__).resolve().parents[1] / 'workspace' / 'copilot-mailbox'
SKILLS = Path(__file__).resolve().parents[1] / 'workspace' / '.agents' / 'skills'
RAW_TMUX_ERROR = 'no server running on /home/private/tmux-1000/default'
UID = os.getuid()


def load_modules():
    with patch.object(sys, 'path', [str(PLUGIN), *sys.path]):
        import team_control
        import team_stop
    return team_control, team_stop


control, stop_command = load_modules()


HOSTILE_LABEL = 'rm -rf /home/private; <b>x</b>'


def fake_team(workers=('alpha', 'beta'), agents=0, can_stop=True, watcher=False):
    panes = {role: '%' + str(index) for index, role in enumerate(('orchestrator', *workers))}
    labels = {'%%9%d' % index: HOSTILE_LABEL for index in range(agents)}
    if watcher:
        labels['%98'] = stop_command.WATCHER_WINDOW
    return {'panes': panes, 'agents': {pane: 'identity' for pane in labels}, 'agent_windows': labels,
            'can_stop': can_stop}


def fake_snapshot(team):
    return 'snapshot:' + ','.join(sorted(team['panes']))


class CommandFixture(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        patcher = patch.object(control, 'verified_snapshot', side_effect=fake_snapshot)
        patcher.start()
        self.addCleanup(patcher.stop)

    def orchestrator_environment(self):
        return {'HARNESS_MAILBOX_ROUTE': 'orchestrator', 'HARNESS_MAILBOX_ROOT': str(self.root)}


class InvocationTests(CommandFixture):
    def test_orchestrator_in_this_mailbox_may_run_the_command(self):
        self.assertIsNone(stop_command.check_invocation(self.root, self.orchestrator_environment()))

    def test_every_other_caller_gets_the_orchestrator_only_line(self):
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        cases = {
            'worker route': {**self.orchestrator_environment(), 'HARNESS_MAILBOX_ROUTE': 'alpha'},
            'no route': {'HARNESS_MAILBOX_ROOT': str(self.root)},
            'missing root': {'HARNESS_MAILBOX_ROUTE': 'orchestrator'},
            'foreign root': {**self.orchestrator_environment(), 'HARNESS_MAILBOX_ROOT': other.name},
            'unresolvable root': {**self.orchestrator_environment(), 'HARNESS_MAILBOX_ROOT': 'a\0b'},
        }
        for name, environment in cases.items():
            with self.subTest(name):
                self.assertEqual(stop_command.check_invocation(self.root, environment), stop_command.ORCHESTRATOR_ONLY)

    def test_empty_root_is_not_read_as_the_current_directory(self):
        environment = {**self.orchestrator_environment(), 'HARNESS_MAILBOX_ROOT': ''}
        current = Path.cwd().resolve()
        self.assertEqual(stop_command.check_invocation(current, environment), stop_command.ORCHESTRATOR_ONLY)

    def test_missing_team_and_reconnect_only_team_have_their_own_lines(self):
        self.assertEqual(stop_command.check_team(None), stop_command.NO_TEAM)
        self.assertEqual(stop_command.check_team(fake_team(can_stop=False)), stop_command.RECONNECT_ONLY)
        self.assertIsNone(stop_command.check_team(fake_team()))


class AnnouncementTests(CommandFixture):
    def test_announcement_names_workers_sorted_added_agents_and_orchestrator_last_without_a_watcher(self):
        text = stop_command.announcement(fake_team(workers=('beta', 'alpha'), agents=2))
        self.assertEqual(text, 'Stopping the team: alpha, beta, 2 added agent pane(s), orchestrator. '
                               'This session ends now.')

    def test_announcement_names_the_watcher_only_when_a_watcher_pane_exists(self):
        text = stop_command.announcement(fake_team(workers=('alpha',), watcher=True))
        self.assertEqual(text, 'Stopping the team: watcher, alpha, orchestrator. This session ends now.')

    def test_announcement_counts_only_agent_panes_other_than_the_watcher(self):
        text = stop_command.announcement(fake_team(workers=('alpha',), agents=1, watcher=True))
        self.assertEqual(text, 'Stopping the team: watcher, alpha, 1 added agent pane(s), orchestrator. '
                               'This session ends now.')

    def test_announcement_never_prints_a_window_label(self):
        text = stop_command.announcement(fake_team(agents=2, watcher=True))
        self.assertNotIn(HOSTILE_LABEL, text)
        self.assertNotIn('rm -rf', text)

    def test_announcement_without_added_agents_omits_that_entry(self):
        text = stop_command.announcement(fake_team(workers=('alpha',)))
        self.assertEqual(text, 'Stopping the team: alpha, orchestrator. This session ends now.')

    def test_serialize_snapshot_is_the_json_of_the_verified_snapshot(self):
        with patch.object(control, 'verified_snapshot', return_value={'b': 1, 'a': [2]}):
            self.assertEqual(stop_command.serialize_snapshot(fake_team()), '{"a": [2], "b": 1}')


class BackgroundStopTests(CommandFixture):
    def scripts(self):
        return self.root / '.agents' / 'skills' / 'mailbox-orchestrator' / 'scripts'

    def test_commands_stop_runner_watcher_and_arguslog_hook_under_this_interpreter(self):
        self.assertEqual(stop_command.background_commands(self.root), [
            [sys.executable, str(self.scripts() / 'status_round_runner.py'), '--root', str(self.root), 'stop'],
            [sys.executable, str(self.scripts() / 'watch_factory.py'), '--root', str(self.root), 'stop'],
            [sys.executable, str(self.scripts() / 'arguslog_hook.py'), '--root', str(self.root), 'stop']])

    def test_all_commands_run_without_stdin_and_with_captured_output(self):
        run = MagicMock(return_value=MagicMock(returncode=0, stdout=RAW_TMUX_ERROR))
        self.assertTrue(stop_command.run_background_stops(self.root, run=run))
        self.assertEqual([c.args[0] for c in run.call_args_list], stop_command.background_commands(self.root))
        for invocation in run.call_args_list:
            self.assertEqual(invocation.kwargs['stdin'], subprocess.DEVNULL)
            self.assertTrue(invocation.kwargs['capture_output'])
            self.assertEqual(invocation.kwargs['timeout'], stop_command.BACKGROUND_TIMEOUT)

    def test_failure_of_one_command_is_unconfirmed_and_the_others_still_run(self):
        ok = MagicMock(returncode=0)
        failures = {
            'non-zero exit': MagicMock(side_effect=[MagicMock(returncode=2), ok, ok]),
            'missing script': MagicMock(side_effect=[FileNotFoundError(RAW_TMUX_ERROR), ok, ok]),
            'timeout': MagicMock(side_effect=[subprocess.TimeoutExpired('x', 1), ok, ok]),
            'hook fails last': MagicMock(side_effect=[ok, ok, MagicMock(returncode=1)]),
        }
        for name, run in failures.items():
            with self.subTest(name):
                self.assertFalse(stop_command.run_background_stops(self.root, run=run))
                self.assertEqual(run.call_count, 3)

    def test_raw_output_and_error_text_never_reach_the_terminal(self):
        run = MagicMock(side_effect=OSError(RAW_TMUX_ERROR))
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            stop_command.run_background_stops(self.root, run=run)
        self.assertEqual((out.getvalue(), err.getvalue()), ('', ''))


class StopperDecisionTests(CommandFixture):
    def setUp(self):
        super().setUp()
        self.team = fake_team()
        self.announced = stop_command.serialize_snapshot(self.team)
        self.calls = []
        self.managed = MagicMock(return_value=self.team)
        self.stop = MagicMock(side_effect=lambda *a, **k: self.calls.append('stop'))
        self.background = MagicMock(side_effect=lambda *a, **k: self.calls.append('background') or True)

    def run_stopper(self):
        return stop_command.run_stopper(self.root, self.announced, managed=self.managed, stop=self.stop,
                                        background=self.background)

    def assert_nothing_stopped(self):
        self.background.assert_not_called()
        self.stop.assert_not_called()

    def test_matching_team_stops_background_first_then_panes_with_the_current_team(self):
        self.assertEqual(self.run_stopper(), stop_command.RESULT_OK)
        self.assertEqual(self.calls, ['background', 'stop'])
        self.background.assert_called_once_with(self.root)
        self.stop.assert_called_once_with(self.root, self.team)

    def test_unconfirmed_background_still_stops_panes_and_says_so(self):
        self.background.side_effect = lambda *a, **k: self.calls.append('background') or False
        self.assertEqual(self.run_stopper(), stop_command.RESULT_OK_UNCONFIRMED)
        self.assertEqual(self.calls, ['background', 'stop'])

    def test_changed_team_is_refused_before_anything_stops(self):
        self.announced = stop_command.serialize_snapshot(fake_team(workers=('alpha',)))
        self.assertEqual(self.run_stopper(), stop_command.TEAM_CHANGED)
        self.assert_nothing_stopped()

    def test_vanished_team_is_refused_before_anything_stops(self):
        self.managed.return_value = None
        self.assertEqual(self.run_stopper(), stop_command.TEAM_CHANGED)
        self.assert_nothing_stopped()

    def test_team_that_can_only_reconnect_is_refused_before_anything_stops(self):
        self.team['can_stop'] = False
        self.assertEqual(self.run_stopper(), stop_command.RECONNECT_ONLY)
        self.assert_nothing_stopped()

    def test_team_change_during_the_stop_returns_the_fixed_refusal_after_background_stops_ran(self):
        self.stop.side_effect = ValueError(stop_command.TEAM_CHANGED)
        self.assertEqual(self.run_stopper(), stop_command.TEAM_CHANGED)
        self.background.assert_called_once_with(self.root)

    def test_value_error_without_text_becomes_the_fixed_failure_line(self):
        self.stop.side_effect = ValueError()
        self.assertEqual(self.run_stopper(), stop_command.STOP_FAILED)

    def test_raw_errors_from_the_team_layer_become_only_the_fixed_failure_line(self):
        raisers = {'stop RuntimeError': ('stop', RuntimeError(RAW_TMUX_ERROR)),
                   'stop OSError': ('stop', OSError(RAW_TMUX_ERROR)),
                   'managed OSError': ('managed', OSError(RAW_TMUX_ERROR)),
                   'background RuntimeError': ('background', RuntimeError(RAW_TMUX_ERROR))}
        for name, (target, error) in raisers.items():
            with self.subTest(name):
                mock = getattr(self, target)
                mock.side_effect = error
                line = self.run_stopper()
                self.assertEqual(line, stop_command.STOP_FAILED)
                self.assertNotIn('tmux', line)
                mock.side_effect = None

    def test_unicode_decode_error_from_the_stop_becomes_the_fixed_failure_line(self):
        self.stop.side_effect = UnicodeDecodeError('utf-8', b'\xff', 0, 1, RAW_TMUX_ERROR)
        self.assertEqual(self.run_stopper(), stop_command.STOP_FAILED)

    def test_value_error_with_raw_text_becomes_the_fixed_failure_line(self):
        self.stop.side_effect = ValueError(RAW_TMUX_ERROR)
        line = self.run_stopper()
        self.assertEqual(line, stop_command.STOP_FAILED)
        self.assertNotIn('tmux', line)

    def test_every_fixed_team_control_refusal_is_relayed_unchanged(self):
        fixed = (control.PROCESS_FAILURE, control.PROCESSES_UNCHECKED, control.CHANGED_DURING_SHUTDOWN,
                 control.SHUTDOWN_UNFINISHED, stop_command.TEAM_CHANGED, stop_command.RECONNECT_ONLY,
                 stop_command.SESSION_RELEASE_CHANGED)
        for text in fixed:
            with self.subTest(text):
                self.stop.side_effect = ValueError(text)
                self.assertEqual(self.run_stopper(), text)

    def test_defaults_resolve_team_control_functions_at_call_time(self):
        with patch.object(control, 'managed_team', return_value=self.team) as managed, \
                patch.object(control, 'stop_managed',
                             side_effect=lambda *args, before_stop: before_stop()) as stop, \
                patch.object(stop_command, 'run_background_stops', return_value=True) as background:
            self.assertEqual(stop_command.run_stopper(self.root, self.announced), stop_command.RESULT_OK)
        managed.assert_called_once_with(self.root)
        self.assertEqual(stop.call_args.args, (self.root, self.team))
        background.assert_called_once_with(self.root)


class RealSnapshotTests(unittest.TestCase):
    def team(self):
        return {'projects': ('alpha', 'beta'), 'panes': {'orchestrator': '%0', 'alpha': '%1'}, 'session': '$1',
                'token': 'a' * 32, 'socket': None, 'session_identity': '$1|1|2|name|' + 'a' * 32,
                'owned': {'orchestrator': '%0', 'alpha': '%1'},
                'identities': {'%0': '$1|1|2|10|t|t|orchestrator|10', '%1': '$1|1|2|11|t|t|alpha|11'},
                'foreign': False, 'agents': {'%5': '$1|1|2|15|t|t|agent|15'}, 'agent_windows': {'%5': 'watcher'},
                'can_stop': True}

    def test_serializing_a_managed_team_shaped_dict_is_stable_and_detects_a_changed_identity(self):
        team = self.team()
        first = stop_command.serialize_snapshot(team)
        self.assertEqual(stop_command.serialize_snapshot(self.team()), first)
        team['identities']['%1'] = '$1|1|2|99|t|t|alpha|99'
        self.assertNotEqual(stop_command.serialize_snapshot(team), first)

    def test_a_window_rename_does_not_change_the_serialized_snapshot(self):
        team = self.team()
        first = stop_command.serialize_snapshot(team)
        team['agent_windows']['%5'] = 'renamed'
        self.assertEqual(stop_command.serialize_snapshot(team), first)


class CallerMessageTests(unittest.TestCase):
    def test_unknown_or_raw_result_line_is_replaced_by_the_fixed_failure_line(self):
        for line in (RAW_TMUX_ERROR, 'something else', ''):
            with self.subTest(line):
                self.assertEqual(stop_command.caller_message(line), (stop_command.STOP_FAILED, 1))

    def test_every_allow_listed_refusal_is_shown_with_exit_one(self):
        for line in stop_command.STOPPER_REFUSALS:
            with self.subTest(line):
                self.assertEqual(stop_command.caller_message(line), (line, 1))

    def test_result_lines_map_to_fixed_text_and_exit_code(self):
        unconfirmed = stop_command.STOPPED + ' ' + stop_command.BACKGROUND_UNCONFIRMED
        for line, expected in ((stop_command.RESULT_OK, (stop_command.STOPPED, 0)),
                               (stop_command.RESULT_OK_UNCONFIRMED, (unconfirmed, 0)),
                               (stop_command.TEAM_CHANGED, (stop_command.TEAM_CHANGED, 1)),
                               (stop_command.STOP_FAILED, (stop_command.STOP_FAILED, 1))):
            with self.subTest(line):
                self.assertEqual(stop_command.caller_message(line), expected)


class PipeHelperTests(unittest.TestCase):
    def pipe(self):
        read, write = os.pipe()
        self.addCleanup(self.close_quietly, read)
        self.addCleanup(self.close_quietly, write)
        return read, write

    @staticmethod
    def close_quietly(fd):
        try:
            os.close(fd)
        except OSError:
            pass

    def test_read_all_joins_chunks_until_end_of_file(self):
        read, write = self.pipe()
        os.write(write, b'one ')
        os.write(write, 'two é'.encode())
        os.close(write)
        self.assertEqual(stop_command.read_all(read), 'one two é')

    def test_write_result_sends_one_line(self):
        read, write = self.pipe()
        stop_command.write_result(write, 'ok')
        self.assertEqual(os.read(read, 64), b'ok\n')

    def test_write_result_ignores_a_closed_reader_and_a_failing_write(self):
        read, write = self.pipe()
        os.close(read)
        stop_command.write_result(write, 'ok')
        with patch.object(os, 'write', side_effect=BrokenPipeError(RAW_TMUX_ERROR)):
            stop_command.write_result(write, 'ok')

    def test_hand_over_snapshot_delivers_the_text_and_closes_the_pipe(self):
        read, write = self.pipe()
        self.assertTrue(stop_command.hand_over_snapshot(write, 'snap é'))
        self.assertEqual(stop_command.read_all(read), 'snap é')
        with self.assertRaises(OSError):
            os.fstat(write)

    def test_hand_over_snapshot_reports_a_stopper_that_is_gone(self):
        read, write = self.pipe()
        os.close(read)
        self.assertFalse(stop_command.hand_over_snapshot(write, 'snap'))

    def test_read_result_line_returns_the_stripped_line_and_closes_the_pipe(self):
        read, write = self.pipe()
        os.write(write, b'  ok  \n')
        self.assertEqual(stop_command.read_result_line(read, timeout=1), 'ok')
        with self.assertRaises(OSError):
            os.fstat(read)

    def test_read_result_line_is_none_on_timeout(self):
        read, _ = self.pipe()
        self.assertIsNone(stop_command.read_result_line(read, timeout=0.01))

    def test_read_result_line_is_none_when_the_pipe_closes_empty_or_blank(self):
        read, write = self.pipe()
        os.close(write)
        self.assertIsNone(stop_command.read_result_line(read, timeout=1))
        read, write = self.pipe()
        os.write(write, b' \n')
        self.assertIsNone(stop_command.read_result_line(read, timeout=1))

    def test_read_result_line_is_none_when_waiting_fails(self):
        read, _ = self.pipe()
        with patch.object(stop_command.select, 'select', side_effect=OSError(RAW_TMUX_ERROR)):
            self.assertIsNone(stop_command.read_result_line(read, timeout=1))

    def test_read_result_line_limits_what_it_reads(self):
        read, write = self.pipe()
        os.write(write, b'x' * (stop_command.RESULT_LIMIT + 100))
        self.assertEqual(len(stop_command.read_result_line(read, timeout=1)), stop_command.RESULT_LIMIT)


class ReparentTests(unittest.TestCase):
    def test_returns_true_once_the_parent_is_no_longer_the_intermediate(self):
        parents = iter([42, 42, 1])
        sleeps = []
        self.assertTrue(stop_command.wait_until_reparented(42, getppid=lambda: next(parents), sleep=sleeps.append))
        self.assertEqual(len(sleeps), 2)

    def test_returns_true_at_once_when_already_reparented(self):
        self.assertTrue(stop_command.wait_until_reparented(42, getppid=lambda: 1, sleep=lambda _: self.fail()))

    def test_returns_false_when_the_intermediate_never_exits_within_the_limit(self):
        self.assertFalse(stop_command.wait_until_reparented(42, getppid=lambda: 42, sleep=lambda _: None, limit=-1))


class DescriptorTests(unittest.TestCase):
    def test_pipes_move_above_the_standard_range_and_everything_else_closes(self):
        with patch.object(stop_command.fcntl, 'fcntl', side_effect=[10, 11]) as duplicate, \
                patch.object(stop_command.os, 'closerange') as closerange, \
                patch.object(stop_command.os, 'open', return_value=5) as open_null, \
                patch.object(stop_command.os, 'dup2') as dup2, \
                patch.object(stop_command.os, 'close') as close, \
                patch.object(stop_command, 'open_descriptor_limit', return_value=100):
            moved = stop_command.detach_descriptors([3, 4])
        self.assertEqual(moved, [10, 11])
        self.assertEqual(duplicate.call_args_list, [call(3, stop_command.fcntl.F_DUPFD, 10),
                                                    call(4, stop_command.fcntl.F_DUPFD, 10)])
        self.assertEqual(closerange.call_args_list,
                         [call(0, 10), call(10, 10), call(11, 11), call(12, 100)])
        open_null.assert_called_once_with(os.devnull, os.O_RDWR)
        self.assertEqual(dup2.call_args_list, [call(5, 0), call(5, 1), call(5, 2)])
        close.assert_called_once_with(5)

    def test_null_device_on_a_standard_descriptor_is_kept_open(self):
        with patch.object(stop_command.fcntl, 'fcntl', return_value=10), \
                patch.object(stop_command.os, 'closerange'), \
                patch.object(stop_command.os, 'open', return_value=0), \
                patch.object(stop_command.os, 'dup2'), \
                patch.object(stop_command.os, 'close') as close, \
                patch.object(stop_command, 'open_descriptor_limit', return_value=100):
            stop_command.detach_descriptors([3])
        close.assert_not_called()

    def test_descriptor_limit_is_bounded_when_the_system_reports_none(self):
        import resource
        with patch.object(stop_command.resource, 'getrlimit', return_value=(resource.RLIM_INFINITY, 0)):
            self.assertEqual(stop_command.open_descriptor_limit(), 65536)
        with patch.object(stop_command.resource, 'getrlimit', return_value=(256, 1024)):
            self.assertEqual(stop_command.open_descriptor_limit(), 256)


class ServeStopperTests(CommandFixture):
    def setUp(self):
        super().setUp()
        self.snapshot_read, self.snapshot_write = os.pipe()
        self.result_read, self.result_write = os.pipe()
        for fd in (self.snapshot_read, self.snapshot_write, self.result_read, self.result_write):
            self.addCleanup(self.close_quietly, fd)
        for patcher in (patch.object(stop_command.signal, 'signal'),
                        patch.object(stop_command, 'detach_descriptors',
                                     return_value=[self.snapshot_read, self.result_write])):
            patcher.start()
            self.addCleanup(patcher.stop)

    @staticmethod
    def close_quietly(fd):
        try:
            os.close(fd)
        except OSError:
            pass

    def result(self):
        os.close(self.result_write)
        return os.read(self.result_read, 512).decode()

    def test_reports_the_stoppers_line_for_the_announced_snapshot(self):
        os.write(self.snapshot_write, b'announced')
        os.close(self.snapshot_write)
        with patch.object(stop_command, 'wait_until_reparented', return_value=True), \
                patch.object(stop_command, 'run_stopper', return_value='ok') as run:
            stop_command.serve_stopper(self.root, self.snapshot_read, self.result_write, 42)
        run.assert_called_once_with(self.root, 'announced')
        self.assertEqual(self.result(), 'ok\n')

    def test_hangup_and_broken_pipe_are_ignored(self):
        os.close(self.snapshot_write)
        with patch.object(stop_command, 'wait_until_reparented', return_value=True), \
                patch.object(stop_command, 'run_stopper', return_value='ok'):
            stop_command.serve_stopper(self.root, self.snapshot_read, self.result_write, 42)
        stop_command.signal.signal.assert_has_calls([call(stop_command.signal.SIGHUP, stop_command.signal.SIG_IGN),
                                                     call(stop_command.signal.SIGPIPE, stop_command.signal.SIG_IGN)])

    def test_stopper_that_is_not_reparented_stops_nothing_and_reports_failure(self):
        with patch.object(stop_command, 'wait_until_reparented', return_value=False), \
                patch.object(stop_command, 'run_stopper') as run:
            stop_command.serve_stopper(self.root, self.snapshot_read, self.result_write, 42)
        run.assert_not_called()
        self.assertEqual(self.result(), stop_command.STOP_FAILED + '\n')

    def test_unreadable_snapshot_stops_nothing_and_reports_failure(self):
        with patch.object(stop_command, 'wait_until_reparented', return_value=True), \
                patch.object(stop_command, 'read_all', side_effect=OSError(RAW_TMUX_ERROR)), \
                patch.object(stop_command, 'run_stopper') as run:
            stop_command.serve_stopper(self.root, self.snapshot_read, self.result_write, 42)
        run.assert_not_called()
        self.assertEqual(self.result(), stop_command.STOP_FAILED + '\n')


class SpawnTests(unittest.TestCase):
    def test_caller_keeps_the_snapshot_writer_and_result_reader_and_the_intermediate_pid(self):
        pipes = [(10, 11), (12, 13)]
        with patch.object(stop_command.os, 'pipe', side_effect=pipes), \
                patch.object(stop_command.os, 'fork', return_value=77), \
                patch.object(stop_command.os, 'close') as close:
            self.assertEqual(stop_command.spawn_stopper(Path('/x')), (11, 12, 77))
        self.assertEqual(close.call_args_list, [call(10), call(13)])

    def test_reap_waits_for_the_intermediate_and_ignores_a_missing_child(self):
        with patch.object(stop_command.os, 'waitpid', side_effect=ChildProcessError) as wait:
            stop_command.reap(5)
        wait.assert_called_once_with(5, 0)


class MainTests(CommandFixture):
    def setUp(self):
        super().setUp()
        self.team = fake_team()
        self.environment = self.orchestrator_environment()
        self.result_line = stop_command.RESULT_OK
        self.handed = []
        for patcher in (patch.object(control, 'managed_team', side_effect=lambda root: self.team),
                        patch.object(stop_command, 'spawn_stopper', return_value=(20, 21, 22)),
                        patch.object(stop_command, 'reap'),
                        patch.object(stop_command, 'hand_over_snapshot',
                                     side_effect=lambda fd, text: self.handed.append((fd, text)) or True),
                        patch.object(stop_command, 'read_result_line',
                                     side_effect=lambda fd: self.result_line)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_main(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = stop_command.main(self.root, self.environment)
        return status, out.getvalue()

    def test_stopped_team_prints_the_fixed_line_and_exits_zero(self):
        status, output = self.run_main()
        self.assertEqual(status, 0)
        self.assertEqual(output, stop_command.announcement(self.team) + '\n' + stop_command.STOPPED + '\n')
        self.assertEqual(self.handed, [(20, stop_command.serialize_snapshot(self.team))])
        stop_command.reap.assert_called_once_with(22)

    def test_unconfirmed_background_still_exits_zero_with_the_extra_sentence(self):
        self.result_line = stop_command.RESULT_OK_UNCONFIRMED
        status, output = self.run_main()
        self.assertEqual(status, 0)
        self.assertTrue(output.endswith(stop_command.STOPPED + ' ' + stop_command.BACKGROUND_UNCONFIRMED + '\n'))

    def test_refusal_line_from_the_stopper_exits_one(self):
        self.result_line = stop_command.TEAM_CHANGED
        status, output = self.run_main()
        self.assertEqual(status, 1)
        self.assertTrue(output.endswith(stop_command.TEAM_CHANGED + '\n'))

    def test_silent_stopper_continues_in_the_background_and_exits_zero(self):
        self.result_line = None
        status, output = self.run_main()
        self.assertEqual(status, 0)
        self.assertTrue(output.endswith(stop_command.CONTINUES + '\n'))

    def test_failure_to_fork_is_reported_with_the_fixed_line_and_never_the_raw_text(self):
        stop_command.spawn_stopper.side_effect = OSError(RAW_TMUX_ERROR)
        status, output = self.run_main()
        self.assertEqual((status, output), (1, stop_command.announcement(self.team) + '\n' + stop_command.NOT_STARTED + '\n'))
        self.assertNotIn('tmux', output)

    def test_stopper_that_is_gone_before_the_snapshot_arrives_closes_the_result_pipe(self):
        stop_command.hand_over_snapshot.side_effect = None
        stop_command.hand_over_snapshot.return_value = False
        with patch.object(stop_command.os, 'close') as close:
            status, output = self.run_main()
        self.assertEqual(status, 1)
        self.assertTrue(output.endswith(stop_command.NOT_STARTED + '\n'))
        close.assert_called_once_with(21)
        stop_command.read_result_line.assert_not_called()

    def test_refusals_before_the_announcement_start_nothing(self):
        cases = {'worker': ({**self.environment, 'HARNESS_MAILBOX_ROUTE': 'alpha'}, self.team,
                            stop_command.ORCHESTRATOR_ONLY),
                 'no team': (self.environment, None, stop_command.NO_TEAM),
                 'reconnect only': (self.environment, fake_team(can_stop=False), stop_command.RECONNECT_ONLY)}
        for name, (environment, team, line) in cases.items():
            with self.subTest(name):
                self.environment, self.team = environment, team
                self.assertEqual(self.run_main(), (1, line + '\n'))
                stop_command.spawn_stopper.assert_not_called()

    def test_default_environment_is_the_process_environment(self):
        out = io.StringIO()
        with patch.dict(os.environ, {'HARNESS_MAILBOX_ROUTE': 'alpha'}), contextlib.redirect_stdout(out):
            self.assertEqual(stop_command.main(self.root), 1)
        self.assertEqual(out.getvalue(), stop_command.ORCHESTRATOR_ONLY + '\n')


class DetachedStopTests(CommandFixture):
    """The real double fork, with the team layer replaced inside the forked processes."""

    def test_forked_stopper_runs_background_then_stop_and_reports_ok_to_the_caller(self):
        team = fake_team()
        marker = self.root / 'order.txt'

        def record(name):
            def write(*args, before_stop=None, **kwargs):
                if before_stop is not None:
                    before_stop()
                with open(marker, 'a') as stream:
                    stream.write(name + '\n')
                return True
            return write

        out = io.StringIO()
        with patch.object(control, 'managed_team', return_value=team), \
                patch.object(control, 'stop_managed', side_effect=record('stop')), \
                patch.object(stop_command, 'run_background_stops', side_effect=record('background')), \
                contextlib.redirect_stdout(out):
            status = stop_command.main(self.root, self.orchestrator_environment())
        self.assertEqual((status, out.getvalue().splitlines()[-1]), (0, stop_command.STOPPED))
        self.assertEqual(marker.read_text().split(), ['background', 'stop'])

    def test_forked_stopper_refuses_a_team_that_changed_after_the_announcement(self):
        teams = iter([fake_team(), fake_team(workers=('alpha',))])
        stops = self.root / 'stops.txt'
        out = io.StringIO()
        with patch.object(control, 'managed_team', side_effect=lambda root: next(teams)), \
                patch.object(control, 'stop_managed', side_effect=lambda *a: stops.write_text('stopped')), \
                contextlib.redirect_stdout(out):
            status = stop_command.main(self.root, self.orchestrator_environment())
        self.assertEqual((status, out.getvalue().splitlines()[-1]), (1, stop_command.TEAM_CHANGED))
        self.assertFalse(stops.exists())

    def test_raw_error_inside_the_forked_stopper_reaches_the_caller_only_as_the_fixed_line(self):
        out = io.StringIO()
        with patch.object(control, 'managed_team', return_value=fake_team()), \
                patch.object(control, 'stop_managed', side_effect=RuntimeError(RAW_TMUX_ERROR)), \
                patch.object(stop_command, 'run_background_stops', return_value=True), \
                contextlib.redirect_stdout(out):
            status = stop_command.main(self.root, self.orchestrator_environment())
        self.assertEqual(status, 1)
        self.assertEqual(out.getvalue().splitlines()[-1], stop_command.STOP_FAILED)
        self.assertNotIn('tmux', out.getvalue())


class ReparentedStopperProtectionTests(unittest.TestCase):
    """F1: a stopper that outlived its former panes must not shield the orchestrator pane it came from."""
    SERVER, ORCHESTRATOR_PANE, ORCHESTRATOR_SHELL, WORKER_PANE = 700, 900, 901, 902

    def table(self, stopper_parent):
        def proc(ppid):
            return control.Process(ppid, UID, 't0', False)
        return {self.SERVER: proc(1), self.ORCHESTRATOR_PANE: proc(self.SERVER), self.WORKER_PANE: proc(self.SERVER),
                self.ORCHESTRATOR_SHELL: proc(self.ORCHESTRATOR_PANE), os.getpid(): proc(stopper_parent)}

    def targets(self, table):
        with patch.object(control, 'read_environment', return_value={}):
            return control.TeamProcesses('/mailbox', self.SERVER, {self.ORCHESTRATOR_PANE, self.WORKER_PANE},
                                         table).targets

    def test_reparented_stopper_leaves_the_orchestrator_pane_tree_open_to_sigterm(self):
        targets = self.targets(self.table(stopper_parent=1))
        self.assertEqual(set(targets), {self.ORCHESTRATOR_PANE, self.ORCHESTRATOR_SHELL, self.WORKER_PANE})

    def test_stopper_still_below_the_orchestrator_pane_protects_that_pane_chain(self):
        targets = self.targets(self.table(stopper_parent=self.ORCHESTRATOR_SHELL))
        self.assertEqual(set(targets), {self.WORKER_PANE})


class SkillFilesTests(unittest.TestCase):
    def test_skill_is_user_invoked_only_and_named_for_the_command(self):
        text = (SKILLS / 'mailbox-team-stop' / 'SKILL.md').read_text()
        frontmatter = text.split('---')[1].splitlines()
        self.assertIn('name: mailbox-team-stop', frontmatter)
        self.assertIn('disable-model-invocation: true', frontmatter)
        self.assertTrue(any(line.startswith('description: ') for line in frontmatter))

    def test_host_skill_links_resolve_to_the_shared_skill(self):
        for host in ('.claude', '.github'):
            with self.subTest(host):
                link = SKILLS.parents[1] / host / 'skills' / 'mailbox-team-stop'
                self.assertTrue(link.is_symlink())
                self.assertEqual(os.readlink(link), '../../.agents/skills/mailbox-team-stop')
                self.assertEqual(link.resolve(), (SKILLS / 'mailbox-team-stop').resolve())


if __name__ == '__main__':
    unittest.main()
