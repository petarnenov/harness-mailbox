import contextlib
import fcntl
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from reconcile_sessions import archived_worker, is_plain_name, main, publish_decision, publish_new

OLD, NEW, OTHER = 'old-session', 'new-session', 'other-session'
FIXTURE_MESSAGE = 'inbox/proj/87654321-4321-4321-8321-000000000003.json'


def run_unit_takeover(root, *args):
    with mock.patch('reconcile_sessions.validate_takeover_message'):
        return main(['--root', str(root), *args, '--message', FIXTURE_MESSAGE])



class ReconcileSessionsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.register(OLD, 'proj')
        self.lock = self.task('t1', OLD)

    def tearDown(self):
        self.temp.cleanup()

    def write(self, relative, value):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value))
        return path

    def register(self, session_id, project):
        return self.write(f'sessions/{project}--{session_id}.json',
                          {'role': 'worker', 'project': project, 'session_id': session_id})

    def task(self, task_id, owner, **fields):
        self.write(f'tasks/proj/{task_id}.json', {'id': task_id, 'status': 'in_progress', **fields})
        return self.write(f'tasks/proj/{task_id}.lock/owner.json', {'owner_session_id': owner}).parent

    def run_command(self, *args):
        if args[0] == 'takeover' and '--message' not in args:
            return run_unit_takeover(self.root, *args)
        return main(['--root', str(self.root), *args])

    def test_inventory_lists_locks_and_unread_messages_and_requires_a_probe(self):
        self.write('inbox/proj/m1.json', {'id': 'm1', 'intended_endpoint': OLD})
        self.write('inbox/proj/m2.json', {'id': 'm2', 'intended_endpoint': OTHER})
        (entry,) = self.run_command('inventory')
        self.assertEqual(entry['locks'], ['tasks/proj/t1.lock'])
        self.assertEqual(entry['unread_messages'], ['inbox/proj/m1.json'])
        self.assertEqual(entry['liveness'], 'probe required')

    def test_inventory_ignores_a_registration_whose_ids_are_not_strings(self):
        self.write('sessions/x--list.json', {'role': 'worker', 'project': 'proj', 'session_id': ['a'],
                                            'agent_id': {'b': 1}})
        entry = next(e for e in self.run_command('inventory') if e['registration'] == 'sessions/x--list.json')
        self.assertEqual((entry['locks'], entry['unread_messages'], entry['liveness']),
                         ([], [], 'malformed registration'))

    def test_inventory_flags_a_registration_without_project_instead_of_failing(self):
        self.write('sessions/x--broken.json', {'role': 'worker', 'session_id': 'broken'})
        broken = next(e for e in self.run_command('inventory') if e['session_id'] == 'broken')
        self.assertEqual(broken['liveness'], 'malformed registration')

    def test_retire_archives_registration_and_messages_and_orphans_tasks_without_releasing_locks(self):
        self.write('inbox/proj/m1.json', {'id': 'm1', 'to_endpoint': OLD})
        result = self.run_command('retire', '--session', OLD, '--evidence', 'not listed; PING unanswered 60s')
        self.assertFalse((self.root / 'sessions/proj--old-session.json').exists())
        self.assertTrue((self.root / 'archive/sessions-removed/proj--old-session.json').exists())
        self.assertTrue((self.root / 'archive/proj/m1.json').exists())
        self.assertTrue((self.lock / 'owner.json').exists())
        orphan = json.loads((self.root / 'orphans/t1.json').read_text())
        self.assertEqual(orphan['previous_owner'], {'owner_session_id': OLD})
        self.assertEqual(result['orphaned_tasks'], ['t1'])
        self.assertTrue(list((self.root / 'decisions/sessions').glob('*.json')))

    def test_retire_reports_uncommitted_changes_in_a_named_worktree(self):
        worktree = self.root / 'wt'
        worktree.mkdir()
        subprocess.run(['git', 'init', '-q', str(worktree)], check=True)
        (worktree / 'dirty.txt').write_text('x')
        self.task('t1', OLD, evidence=[f'implementation in {worktree}'])
        self.run_command('retire', '--session', OLD, '--evidence', 'unreachable')
        orphan = json.loads((self.root / 'orphans/t1.json').read_text())
        self.assertEqual(orphan['worktrees'], [{'path': str(worktree), 'uncommitted_changes': 1}])

    def test_retire_refuses_empty_evidence_or_an_unknown_session(self):
        with self.assertRaisesRegex(ValueError, 'evidence'):
            self.run_command('retire', '--session', OLD, '--evidence', ' ')
        with self.assertRaisesRegex(ValueError, 'found 0'):
            self.run_command('retire', '--session', 'ghost', '--evidence', 'x')

    def test_takeover_moves_the_lock_with_succession_and_clears_the_orphan(self):
        self.run_command('retire', '--session', OLD, '--evidence', 'unreachable')
        self.register(NEW, 'proj')
        result = self.run_command('takeover', '--task', 't1', '--to', NEW, '--evidence', 'worktree clean, continuing T3')
        owner = json.loads((self.lock / 'owner.json').read_text())
        self.assertEqual(owner['owner_session_id'], NEW)
        self.assertEqual(owner['succession'][0]['from'], OLD)
        self.assertEqual(result['succession'][0]['to'], NEW)
        self.assertFalse((self.root / 'orphans/t1.json').exists())
        self.assertTrue((self.root / 'archive/orphans-resolved/t1.json').exists())

    def test_takeover_refuses_unorphaned_tasks_other_projects_and_a_returned_owner(self):
        self.register(NEW, 'proj')
        with self.assertRaisesRegex(ValueError, 'not orphaned'):
            self.run_command('takeover', '--task', 't1', '--to', NEW, '--evidence', 'x')
        self.run_command('retire', '--session', OLD, '--evidence', 'unreachable')
        self.register(OTHER, 'elsewhere')
        with self.assertRaisesRegex(ValueError, 'not proj'):
            self.run_command('takeover', '--task', 't1', '--to', OTHER, '--evidence', 'x')
        self.register(OLD, 'proj')
        with self.assertRaisesRegex(ValueError, 'registered again'):
            self.run_command('takeover', '--task', 't1', '--to', NEW, '--evidence', 'x')

    def test_retire_by_the_alternate_id_orphans_the_tasks_locked_under_the_other_id(self):
        for held_id, retired_by in (('sess-1', 'agent-1'), ('agent-1', 'sess-1')):
            with self.subTest(held=held_id, retired_by=retired_by):
                self.write('sessions/proj--dual.json', {'role': 'worker', 'project': 'proj',
                                                       'session_id': 'sess-1', 'agent_id': 'agent-1'})
                self.task('t2', held_id)
                result = self.run_command('retire', '--session', retired_by, '--evidence', 'unreachable')
                self.assertEqual(result['orphaned_tasks'], ['t2'])
                orphan = json.loads((self.root / 'orphans/t2.json').read_text())
                self.assertEqual(orphan['previous_owner'], {'owner_session_id': held_id})
                self.assertTrue((self.root / 'tasks/proj/t2.lock/owner.json').exists())
                (self.root / 'archive/sessions-removed/proj--dual.json').unlink()
                (self.root / 'orphans/t2.json').unlink()

    def test_retire_by_either_id_archives_the_messages_addressed_to_both_ids(self):
        for retired_by in ('sess-1', 'agent-1'):
            with self.subTest(retired_by=retired_by):
                self.write('sessions/proj--dual.json', {'role': 'worker', 'project': 'proj',
                                                       'session_id': 'sess-1', 'agent_id': 'agent-1'})
                self.write('inbox/proj/to-session.json', {'id': 'a', 'to_session_id': 'sess-1'})
                self.write('inbox/proj/to-agent.json', {'id': 'b', 'intended_endpoint': 'agent-1'})
                self.write('inbox/proj/to-other.json', {'id': 'c', 'to_endpoint': OTHER})
                self.write('archive/proj/earlier.json', {'id': 'earlier'})
                result = self.run_command('retire', '--session', retired_by, '--evidence', 'unreachable')
                self.assertEqual(sorted(result['archived_messages']),
                                 ['archive/proj/to-agent.json', 'archive/proj/to-session.json'])
                self.assertEqual(sorted(p.name for p in (self.root / 'inbox/proj').glob('*.json')),
                                 ['to-other.json'])
                self.assertEqual(json.loads((self.root / 'archive/proj/to-session.json').read_text())['id'], 'a')
                self.assertEqual(json.loads((self.root / 'archive/proj/to-agent.json').read_text())['id'], 'b')
                self.assertEqual(json.loads((self.root / 'archive/proj/earlier.json').read_text())['id'], 'earlier')
                for leftover in ('archive/sessions-removed/proj--dual.json', 'inbox/proj/to-other.json',
                                 'archive/proj/to-session.json', 'archive/proj/to-agent.json'):
                    (self.root / leftover).unlink()

    def test_retire_by_the_given_id_still_orphans_its_own_locks(self):
        result = self.run_command('retire', '--session', OLD, '--evidence', 'unreachable')
        self.assertEqual(result['orphaned_tasks'], ['t1'])

    def retire_and_take_over(self, task_id, retired, successor):
        self.run_command('retire', '--session', retired, '--evidence', 'unreachable')
        self.register(successor, 'proj')
        return self.run_command('takeover', '--task', task_id, '--to', successor, '--evidence', 'continuing')

    def test_a_second_takeover_keeps_the_first_archived_orphan_record(self):
        first = self.retire_and_take_over('t1', OLD, NEW)
        second = self.retire_and_take_over('t1', NEW, OTHER)
        archive = self.root / 'archive/orphans-resolved'
        records = sorted(archive.glob('*.json'))
        self.assertEqual(len(records), 2)
        retired_sessions = {json.loads(path.read_text())['retired_session'] for path in records}
        self.assertEqual(retired_sessions, {OLD, NEW})
        first_entry, = first['succession']
        self.assertEqual(first_entry['orphan_archive'], 'archive/orphans-resolved/t1.json')
        self.assertEqual(json.loads((archive / 't1.json').read_text())['retired_session'], OLD)
        used = second['succession'][-1]['orphan_archive']
        self.assertNotEqual(used, 'archive/orphans-resolved/t1.json')
        self.assertEqual(json.loads((self.root / used).read_text())['retired_session'], NEW)
        self.assertEqual(second['succession'][-1]['orphan_record'], 'orphans/t1.json')
        self.assertEqual(second['succession'][0], first_entry)
        owner = json.loads((self.lock / 'owner.json').read_text())
        self.assertEqual(owner['succession'], second['succession'])
        self.assertFalse((self.root / 'orphans/t1.json').exists())

    def test_first_takeover_uses_the_task_named_archive_file(self):
        result = self.retire_and_take_over('t1', OLD, NEW)
        entry, = result['succession']
        self.assertEqual(entry['orphan_archive'], 'archive/orphans-resolved/t1.json')
        self.assertEqual(entry['orphan_record'], 'orphans/t1.json')
        self.assertEqual([p.name for p in (self.root / 'archive/orphans-resolved').iterdir()], ['t1.json'])

    def test_takeover_tolerates_a_succession_entry_without_an_archive_name(self):
        self.run_command('retire', '--session', OLD, '--evidence', 'unreachable')
        owner_file = self.lock / 'owner.json'
        legacy = {'from': 'x', 'to': OLD, 'at': 't', 'evidence': 'e', 'orphan_record': 'orphans/t1.json'}
        owner = json.loads(owner_file.read_text())
        owner['succession'] = [legacy]
        owner_file.write_text(json.dumps(owner))
        self.register(NEW, 'proj')
        result = self.run_command('takeover', '--task', 't1', '--to', NEW, '--evidence', 'continuing')
        self.assertEqual(result['succession'][0], legacy)
        self.assertIn('orphan_archive', result['succession'][1])


class CommandLineRefusalTest(unittest.TestCase):
    SCRIPT = Path(__file__).with_name('reconcile_sessions.py')
    LEAK_MARKERS = ('Traceback', 'Expecting', 'Errno', 'codec', 'Unterminated', 'File "')

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.write('sessions/proj--old-session.json', {'role': 'worker', 'project': 'proj', 'session_id': OLD})
        self.write('tasks/proj/t1.json', {'id': 't1', 'status': 'in_progress'})
        self.write('tasks/proj/t1.lock/owner.json', {'owner_session_id': OLD})

    def tearDown(self):
        self.temp.cleanup()

    def write(self, relative, value):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value if isinstance(value, str) else json.dumps(value))
        return path

    def run_cli(self, *args, path=None):
        environment = {key: value for key, value in os.environ.items() if key != 'PYTHONPATH'}
        if path is not None:
            environment['PATH'] = path
        return subprocess.run([sys.executable, str(self.SCRIPT), '--root', str(self.root), *args],
                              capture_output=True, text=True, env=environment)

    def assert_refused(self, completed):
        self.assertNotEqual(completed.returncode, 0)
        report = completed.stdout + completed.stderr
        self.assertEqual(len(report.strip().splitlines()), 1, report)
        for marker in (*self.LEAK_MARKERS, self.temp.name, str(self.root)):
            self.assertNotIn(marker, report)

    def test_malformed_registration_refuses_the_inventory(self):
        for name, content in {'invalid json': '{bad', 'not an object': '[]', 'not utf-8': b'\xff\xfe'}.items():
            with self.subTest(name):
                broken = self.root / 'sessions/x--broken.json'
                if isinstance(content, bytes):
                    broken.write_bytes(content)
                else:
                    broken.write_text(content)
                self.assert_refused(self.run_cli('inventory'))

    def test_malformed_lock_owner_refuses_the_inventory(self):
        self.write('tasks/proj/t1.lock/owner.json', '{bad')
        self.assert_refused(self.run_cli('inventory'))

    def test_malformed_task_record_of_the_retired_project_is_skipped_not_refused(self):
        self.write('tasks/proj/t1.json', '{bad')
        completed = self.run_cli('retire', '--session', OLD, '--evidence', 'unreachable')
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stderr, '')
        result = json.loads(completed.stdout)
        (entry,) = result['skipped']
        self.assertEqual(entry['reason'], 'unreadable record')
        self.assertEqual(entry['record'], 'tasks/proj/t1.json')
        self.assertEqual(result['orphaned_tasks'], [])
        self.assertFalse((self.root / 'orphans/t1.json').exists())
        self.assertTrue((self.root / 'archive/sessions-removed/proj--old-session.json').exists())
        self.assertTrue((self.root / 'tasks/proj/t1.lock/owner.json').exists())

    def test_malformed_lockless_task_record_is_skipped_with_its_own_path(self):
        (self.root / 'tasks/proj/t1.lock/owner.json').unlink()
        (self.root / 'tasks/proj/t1.lock').rmdir()
        self.write('tasks/proj/t1.json', '{bad')
        completed = self.run_cli('retire', '--session', OLD, '--evidence', 'unreachable')
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(json.loads(completed.stdout)['skipped'],
                         [{'record': 'tasks/proj/t1.json', 'reason': 'unreadable record'}])

    def test_malformed_lock_owner_in_another_project_still_refuses_the_retirement(self):
        self.write('tasks/elsewhere/t9.lock/owner.json', '{bad')
        self.assert_refused(self.run_cli('retire', '--session', OLD, '--evidence', 'unreachable'))
        self.assertTrue((self.root / 'sessions/proj--old-session.json').exists())
        self.assertFalse((self.root / 'orphans').exists())

    def test_a_lock_owner_id_that_is_not_a_string_in_another_project_refuses_retire_and_sweep(self):
        self.write('archive/sessions-removed/proj--gone.json', {'role': 'worker', 'project': 'proj', 'session_id': 'gone'})
        for owner_id in (['x'], {'id': 'x'}):
            with self.subTest(owner_id=owner_id):
                self.write('tasks/elsewhere/t9.lock/owner.json', {'owner_session_id': owner_id})
                for command in (('retire', '--session', OLD, '--evidence', 'unreachable'), ('sweep',)):
                    self.assert_refused(self.run_cli(*command))
                self.assertTrue((self.root / 'sessions/proj--old-session.json').exists())
                self.assertFalse((self.root / 'orphans').exists())

    def test_malformed_lock_owner_in_another_project_still_refuses_the_sweep(self):
        self.write('archive/sessions-removed/proj--gone.json', {'role': 'worker', 'project': 'proj', 'session_id': 'gone'})
        self.write('tasks/elsewhere/t9.lock/owner.json', '{bad')
        self.assert_refused(self.run_cli('sweep'))

    def test_an_unwritable_decision_directory_ends_the_sweep_with_the_fixed_line(self):
        self.write('archive/sessions-removed/proj--gone.json', {'role': 'worker', 'project': 'proj', 'session_id': 'gone'})
        self.write('tasks/proj/t2.json', {'id': 't2', 'status': 'in_progress', 'owner': 'gone'})
        self.write('decisions/sessions', 'not a directory')
        completed = self.run_cli('sweep')
        self.assert_refused(completed)
        self.assertEqual(completed.stderr.strip(),
                         'reconcile_sessions: a mailbox record could not be read or written')

    def test_a_non_string_project_is_skipped_by_retire_and_sweep_without_a_traceback(self):
        self.write('sessions/x--num.json', {'role': 'worker', 'project': 123, 'session_id': 'num'})
        self.write('archive/sessions-removed/y--num2.json', {'role': 'worker', 'project': 123, 'session_id': 'num2'})
        for command in (('sweep',), ('retire', '--session', 'num', '--evidence', 'unreachable')):
            with self.subTest(command=command[0]):
                completed = self.run_cli(*command)
                self.assertEqual(completed.returncode, 0, completed.stderr)
                self.assertEqual(completed.stderr, '')
                self.assertEqual([s['reason'] for s in json.loads(completed.stdout)['skipped']],
                                 ['invalid project name'])

    def test_sweep_prints_the_result_as_json_and_exits_zero(self):
        self.write('archive/sessions-removed/proj--gone.json', {'role': 'worker', 'project': 'proj', 'session_id': 'gone'})
        self.write('tasks/proj/t2.json', {'id': 't2', 'status': 'in_progress', 'owner': 'gone'})
        completed = self.run_cli('sweep', '--by', 'tester')
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads(completed.stdout)
        self.assertEqual((result['orphaned_tasks'], result['by'], result['type']), (['t2'], 'tester', 'orphan_sweep'))
        self.assertTrue((self.root / result['decision']).exists())

    def test_unknown_session_refuses_the_retirement(self):
        self.assert_refused(self.run_cli('retire', '--session', 'ghost', '--evidence', 'unreachable'))

    def test_empty_evidence_refuses_the_retirement(self):
        self.assert_refused(self.run_cli('retire', '--session', OLD, '--evidence', ' '))

    def test_an_occupied_archive_refuses_the_retirement_without_naming_its_path(self):
        self.write('archive/sessions-removed/proj--old-session.json', {})
        self.assert_refused(self.run_cli('retire', '--session', OLD, '--evidence', 'unreachable'))
        self.assertTrue((self.root / 'sessions/proj--old-session.json').exists())

    def test_takeover_without_message_refuses_before_changing_owner(self):
        completed = self.run_cli('retire', '--session', OLD, '--evidence', 'unreachable')
        self.assertEqual(completed.returncode, 0)
        self.write('sessions/proj--new-session.json', {'role': 'worker', 'project': 'proj', 'session_id': NEW})
        owner = self.root / 'tasks/proj/t1.lock/owner.json'
        before = owner.read_bytes()
        self.assert_refused(self.run_cli('takeover', '--task', 't1', '--to', NEW, '--evidence', 'x'))
        self.assertEqual(owner.read_bytes(), before)
        self.assertTrue((self.root / 'orphans/t1.json').exists())

    def test_malformed_takeover_arguments_omit_secret_input(self):
        result = self.run_cli('takeover', '--token=private-fixture')
        self.assert_refused(result)
        self.assertEqual(result.stderr, 'reconcile_sessions: invalid arguments; see --help\n')

    def test_unregistered_takeover_destination_is_not_echoed(self):
        self.run_cli('retire', '--session', OLD, '--evidence', 'unreachable')
        result = self.run_cli('takeover', '--task', 't1', '--to', 'token=private-fixture',
                              '--evidence', 'x', '--message', FIXTURE_MESSAGE)
        self.assert_refused(result)
        self.assertEqual(result.stderr, 'reconcile_sessions: Takeover requires exactly one readable worker registration\n')

    def test_unknown_task_refuses_the_takeover(self):
        self.write('sessions/proj--new-session.json', {'role': 'worker', 'project': 'proj', 'session_id': NEW})
        self.assert_refused(self.run_cli('takeover', '--task', 'ghost', '--to', NEW, '--evidence', 'x', '--message', FIXTURE_MESSAGE))

    def test_malformed_orphan_record_refuses_the_takeover(self):
        self.write('sessions/proj--new-session.json', {'role': 'worker', 'project': 'proj', 'session_id': NEW})
        for name, content in {'invalid json': '{bad', 'missing fields': {'task_id': 't1'}, 'not an object': []}.items():
            with self.subTest(name):
                self.write('orphans/t1.json', content)
                self.assert_refused(self.run_cli('takeover', '--task', 't1', '--to', NEW, '--evidence', 'x', '--message', FIXTURE_MESSAGE))

    def test_unknown_new_session_refuses_the_takeover(self):
        completed = self.run_cli('retire', '--session', OLD, '--evidence', 'unreachable')
        self.assertEqual(completed.returncode, 0)
        self.assert_refused(self.run_cli('takeover', '--task', 't1', '--to', 'ghost', '--evidence', 'x', '--message', FIXTURE_MESSAGE))

    def test_missing_git_refuses_the_retirement_of_a_session_with_a_worktree(self):
        worktree = self.root / 'wt'
        (worktree / '.git').mkdir(parents=True)
        self.write('tasks/proj/t1.json', {'id': 't1', 'evidence': [f'work in {worktree}']})
        empty_path = self.root / 'no-binaries'
        empty_path.mkdir()
        self.assert_refused(self.run_cli('retire', '--session', OLD, '--evidence', 'unreachable',
                                         path=str(empty_path)))

    def test_a_worktree_git_cannot_read_reports_unknown_changes(self):
        worktree = self.root / 'wt'
        (worktree / '.git').mkdir(parents=True)
        self.write('tasks/proj/t1.json', {'id': 't1', 'evidence': [f'work in {worktree}']})
        completed = self.run_cli('retire', '--session', OLD, '--evidence', 'unreachable')
        self.assertEqual(completed.returncode, 0, completed.stderr)
        orphan = json.loads((self.root / 'orphans/t1.json').read_text())
        self.assertEqual(orphan['worktrees'], [{'path': str(worktree), 'uncommitted_changes': None}])

    def test_successful_commands_exit_zero_with_the_json_report(self):
        completed = self.run_cli('inventory')
        self.assertEqual(completed.returncode, 0)
        self.assertEqual(json.loads(completed.stdout)[0]['session_id'], OLD)


def instant(text):
    return datetime.fromisoformat(text.replace('Z', '+00:00'))


LOCKLESS_STATUSES = ('done', 'completed', 'cancelled', 'canceled', 'stopped', 'closed', 'retired', 'verified_done')


class MailboxCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def write(self, relative, value):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value if isinstance(value, str) else json.dumps(value))
        return path

    def register(self, session_id, project='proj', **fields):
        return self.write(f'sessions/{project}--{session_id}.json',
                          {'role': 'worker', 'project': project, 'session_id': session_id, **fields})

    def archive_worker(self, session_id, project='proj', **fields):
        record = {'role': 'worker', 'project': project, 'session_id': session_id, **fields}
        return self.write(f'archive/sessions-removed/{project}--{session_id}.json', record)

    def lockless(self, task_id, owner, status='in_progress', field='owner_session_id', project='proj'):
        return self.write(f'tasks/{project}/{task_id}.json', {'id': task_id, 'status': status, field: owner})

    def locked(self, task_id, owner, project='proj'):
        self.write(f'tasks/{project}/{task_id}.json', {'id': task_id, 'status': 'in_progress'})
        return self.write(f'tasks/{project}/{task_id}.lock/owner.json', {'owner_session_id': owner}).parent

    def run_command(self, *args):
        if args[0] == 'takeover' and '--message' not in args:
            return run_unit_takeover(self.root, *args)
        return main(['--root', str(self.root), *args])

    def json_at(self, relative):
        return json.loads((self.root / relative).read_text())

    def names_in(self, relative):
        directory = self.root / relative
        return sorted(p.name for p in directory.iterdir()) if directory.exists() else []

    def link_refused_into(self, directory_name):
        real_link = os.link

        def refusing(source, target, *args, **kwargs):
            if directory_name in str(target):
                raise PermissionError('refused')
            return real_link(source, target, *args, **kwargs)
        return mock.patch('reconcile_sessions.os.link', side_effect=refusing)


class GatedTakeoverTest(MailboxCase):
    TASK = '87654321-4321-4321-8321-000000000001'
    MESSAGE = '87654321-4321-4321-8321-000000000002'

    def prepare(self, source='claude', destination='codex'):
        from dispatch_task import load_gate_main

        self.root = self.root.resolve()

        self.project_path = self.root / 'project'
        self.project_path.mkdir()
        loop = self.write('project/loop/SKILL.md', 'Test project loop')
        directory = str(self.project_path)
        self.write('projects.json', {'projects': [{'id': 'proj', 'name': 'Project',
                    'working_directory': directory, 'repository_path': directory}]})
        self.register(OLD, host=source, working_directory=directory)
        self.register(NEW, host=destination, working_directory=directory)
        self.register(OTHER, host=destination, working_directory=directory)
        self.task_file = self.write(f'tasks/proj/{self.TASK}.json', {
            'id': self.TASK, 'project': 'proj', 'title': 'Transfer fixture',
            'status': 'in_progress', 'depends_on': [], 'blockers': [], 'owner_session_id': OLD,
            'required_loop_skill': 'fixture.loop', 'required_loop_path': str(loop),
            'worktree_path': directory, 'evidence': ['Checkpoint at acceptance criterion 2'],
        })
        self.owner_file = self.write(f'tasks/proj/{self.TASK}.lock/owner.json', {'owner_session_id': OLD})
        self.orphan = self.root / 'orphans' / f'{self.TASK}.json'
        self.run_command('retire', '--session', OLD, '--evidence', 'Observed process exit')
        self.assertIsNotNone(load_gate_main())
        from dispatch_gate import dispatch

        receipt = dispatch(self.root, self.task_file, NEW, self.MESSAGE)
        self.assertTrue(receipt['allowed'], receipt)
        self.message = self.root / receipt['message_path']

    def take(self, endpoint=NEW, message=None):
        return self.run_command('takeover', '--task', self.TASK, '--to', endpoint,
                                '--evidence', 'Inspected existing worktree',
                                '--message', str(message or self.message))

    def test_exact_dispatch_allows_each_cross_harness_pair_without_changing_task_record(self):
        for source in ('claude', 'codex', 'copilot'):
            for destination in ('claude', 'codex', 'copilot'):
                if source == destination:
                    continue
                with self.subTest(source=source, destination=destination), tempfile.TemporaryDirectory() as root:
                    self.root = Path(root).resolve()
                    self.prepare(source, destination)
                    before = self.task_file.read_bytes()
                    result = self.take()
                    self.assertTrue(result['execution_authorized'])
                    self.assertEqual(self.task_file.read_bytes(), before)
                    self.assertEqual(json.loads(self.owner_file.read_text())['owner_session_id'], NEW)

    def test_another_claim_holding_the_guard_cannot_be_interleaved(self):
        self.prepare()
        guard = self.root / 'orphans' / f'.{self.TASK}.takeover.lock'
        with guard.open('wb') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(ValueError):
                self.take()
            self.assertEqual(json.loads(self.owner_file.read_text())['owner_session_id'], OLD)
        self.assertTrue(self.take()['execution_authorized'])

    def test_wrong_recipient_is_denied_before_ownership_changes(self):
        self.prepare()
        with self.assertRaises(ValueError):
            self.take(OTHER)
        self.assertEqual(json.loads(self.owner_file.read_text())['owner_session_id'], OLD)
        self.assertTrue(self.orphan.exists())

    def test_stale_dispatch_is_denied_before_ownership_changes(self):
        self.prepare()
        task = json.loads(self.task_file.read_text())
        self.task_file.write_text(json.dumps({**task, 'evidence': ['New checkpoint']}))
        with self.assertRaises(ValueError):
            self.take()
        self.assertEqual(json.loads(self.owner_file.read_text())['owner_session_id'], OLD)
        self.assertTrue(self.orphan.exists())

    def test_archived_dispatch_cannot_authorize_initial_claim(self):
        self.prepare()
        archive = self.root / 'archive' / 'proj' / self.message.name
        archive.parent.mkdir(parents=True, exist_ok=True)
        self.message.rename(archive)
        with self.assertRaises(ValueError):
            self.take(message=archive)
        self.assertEqual(json.loads(self.owner_file.read_text())['owner_session_id'], OLD)
        self.assertTrue(self.orphan.exists())

    def test_retry_after_archive_publication_failure_preserves_one_successor(self):
        self.prepare()
        with self.link_refused_into('orphans-resolved'), self.assertRaises((ValueError, OSError)):
            self.take()
        owner = self.owner_file.read_bytes()
        self.assertEqual(json.loads(owner)['owner_session_id'], NEW)
        self.assertTrue(self.orphan.exists())
        self.assertTrue(self.take()['execution_authorized'])
        self.assertEqual(self.owner_file.read_bytes(), owner)
        self.assertFalse(self.orphan.exists())

    def test_raw_validation_failure_has_a_fixed_message(self):
        self.prepare()
        with mock.patch('dispatch_gate.validate', side_effect=RuntimeError('token=private-fixture')):
            with self.assertRaises(ValueError) as caught:
                self.take()
        self.assertEqual(str(caught.exception), 'Takeover could not validate the dispatch message')
        self.assertEqual(json.loads(self.owner_file.read_text())['owner_session_id'], OLD)
        self.assertTrue(self.orphan.exists())

    def test_retry_finishes_archive_linked_before_source_unlink_failed(self):
        self.prepare()
        unlink = Path.unlink

        def fail_for_orphan(path, *args, **kwargs):
            if path == self.orphan:
                raise PermissionError('synthetic unlink failure')
            return unlink(path, *args, **kwargs)

        with mock.patch.object(Path, 'unlink', fail_for_orphan), self.assertRaises((ValueError, OSError)):
            self.take()
        archived = self.root / 'archive' / 'orphans-resolved' / self.orphan.name
        self.assertTrue(archived.samefile(self.orphan))
        before = archived.read_bytes()
        self.assertTrue(self.take()['execution_authorized'])
        self.assertFalse(self.orphan.exists())
        self.assertEqual(archived.read_bytes(), before)

    def test_fresh_dispatch_recovers_only_the_same_pending_successor(self):
        self.prepare()
        from dispatch_gate import dispatch

        with self.link_refused_into('orphans-resolved'), self.assertRaises((ValueError, OSError)):
            self.take()
        task = json.loads(self.task_file.read_text())
        self.task_file.write_text(json.dumps({**task, 'evidence': ['Refreshed checkpoint']}))
        with self.assertRaises(ValueError):
            self.take()
        other_receipt = dispatch(self.root, self.task_file, OTHER)
        self.assertTrue(other_receipt['allowed'], other_receipt)
        other_message = self.root / other_receipt['message_path']
        with self.assertRaises(ValueError):
            self.take(OTHER, other_message)
        other_archive = self.root / 'archive' / 'proj' / other_message.name
        other_archive.parent.mkdir(parents=True, exist_ok=True)
        other_message.rename(other_archive)

        fresh = dispatch(self.root, self.task_file, NEW)
        self.assertTrue(fresh['allowed'], fresh)
        result = self.take(message=self.root / fresh['message_path'])
        self.assertTrue(result['execution_authorized'])
        record = json.loads(self.owner_file.read_text())
        self.assertEqual(record['owner_session_id'], NEW)
        (entry,) = record['succession']
        self.assertEqual(entry['message_path'], fresh['message_path'])
        self.assertEqual(entry['superseded_messages'], [str(self.message.relative_to(self.root))])
        with self.assertRaises(ValueError):
            self.take()

    def test_retry_after_task_update_is_reconciliation_only(self):
        self.prepare()
        self.assertTrue(self.take()['execution_authorized'])
        self.assertTrue(self.take()['execution_authorized'])
        task = json.loads(self.task_file.read_text())
        self.task_file.write_text(json.dumps({**task, 'owner_session_id': NEW}))
        owner = self.owner_file.read_bytes()
        archive = self.root / 'archive' / 'proj' / self.message.name
        archive.parent.mkdir(parents=True, exist_ok=True)
        self.message.rename(archive)
        result = self.take()
        self.assertFalse(result['execution_authorized'])
        self.assertEqual(self.owner_file.read_bytes(), owner)


class PublicationTest(MailboxCase):
    def test_publish_new_links_the_record_and_leaves_no_temporary_file(self):
        target = self.root / 'orphans' / 't.json'
        self.assertTrue(publish_new(target, {'a': 1}))
        self.assertEqual(json.loads(target.read_text()), {'a': 1})
        self.assertEqual(self.names_in('orphans'), ['t.json'])

    def test_publish_new_refuses_an_existing_file_and_leaves_it_unchanged(self):
        target = self.write('orphans/t.json', 'original bytes')
        self.assertFalse(publish_new(target, {'a': 1}))
        self.assertEqual(target.read_text(), 'original bytes')
        self.assertEqual(self.names_in('orphans'), ['t.json'])

    def test_publish_new_leaves_no_temporary_file_when_linking_fails(self):
        target = self.root / 'orphans' / 't.json'
        with mock.patch('reconcile_sessions.os.link', side_effect=PermissionError('refused')):
            with self.assertRaises(OSError):
                publish_new(target, {'a': 1})
        self.assertEqual(self.names_in('orphans'), [])

    def test_a_failed_orphan_publication_during_retire_leaves_orphans_without_temporary_files(self):
        self.register(OLD)
        self.locked('t1', OLD)
        with self.link_refused_into('orphans'):
            with self.assertRaises(OSError):
                self.run_command('retire', '--session', OLD, '--evidence', 'unreachable')
        self.assertEqual(self.names_in('orphans'), [])

    def test_publish_decision_refuses_an_existing_decision(self):
        self.write('decisions/sessions/fixed.json', 'original')
        with self.assertRaisesRegex(ValueError, 'already exists'):
            publish_decision(self.root, {'id': 'fixed'})
        self.assertEqual((self.root / 'decisions/sessions/fixed.json').read_text(), 'original')
        self.assertEqual(self.names_in('decisions/sessions'), ['fixed.json'])


class LocklessRetireTest(MailboxCase):
    def setUp(self):
        super().setUp()
        self.register(OLD)

    def retire(self):
        return self.run_command('retire', '--session', OLD, '--evidence', 'unreachable')

    def test_a_lockless_task_is_orphaned_for_each_ownership_field(self):
        for field in ('owner_session_id', 'owner'):
            with self.subTest(field=field):
                self.lockless('t1', OLD, field=field)
                self.assertEqual(self.retire()['orphaned_tasks'], ['t1'])
                self.assertEqual(self.json_at('orphans/t1.json')['previous_owner'], {'owner_session_id': OLD})
                self.write('sessions/proj--old-session.json', {'role': 'worker', 'project': 'proj', 'session_id': OLD})
                (self.root / 'orphans/t1.json').unlink()
                (self.root / 'archive/sessions-removed/proj--old-session.json').unlink()

    def test_a_lockless_task_owned_by_the_agent_id_is_orphaned_by_retiring_the_session_id(self):
        self.write('sessions/proj--old-session.json', {'role': 'worker', 'project': 'proj',
                                                      'session_id': OLD, 'agent_id': 'agent-1'})
        self.lockless('t1', 'agent-1')
        result = self.retire()
        self.assertEqual(result['orphaned_tasks'], ['t1'])
        self.assertEqual(self.json_at('orphans/t1.json')['previous_owner'], {'owner_session_id': 'agent-1'})

    def test_a_lockless_orphan_has_a_null_lock_the_task_record_as_source_and_the_standard_fields(self):
        self.lockless('t1', OLD, status='blocked')
        self.retire()
        orphan = self.json_at('orphans/t1.json')
        self.assertEqual({k: orphan[k] for k in ('task_id', 'project', 'task', 'lock', 'previous_owner',
                                                 'task_status', 'retired_session', 'owner_source', 'worktrees')},
                         {'task_id': 't1', 'project': 'proj', 'task': 'tasks/proj/t1.json', 'lock': None,
                          'previous_owner': {'owner_session_id': OLD}, 'task_status': 'blocked',
                          'retired_session': OLD, 'owner_source': 'task_record', 'worktrees': []})
        self.assertIn('orphaned_at', orphan)
        self.assertIn('takeover', orphan['resolution'])

    def test_a_locked_orphan_keeps_the_lock_path_and_has_no_owner_source(self):
        self.locked('t1', OLD)
        self.retire()
        orphan = self.json_at('orphans/t1.json')
        self.assertEqual(orphan['lock'], 'tasks/proj/t1.lock')
        self.assertNotIn('owner_source', orphan)

    def test_the_owner_session_id_field_wins_over_owner_when_both_match(self):
        self.write('tasks/proj/t1.json', {'status': 'in_progress', 'owner_session_id': OLD, 'owner': 'agent-x'})
        self.write('sessions/proj--old-session.json', {'role': 'worker', 'project': 'proj',
                                                      'session_id': OLD, 'agent_id': 'agent-x'})
        self.retire()
        self.assertEqual(self.json_at('orphans/t1.json')['previous_owner'], {'owner_session_id': OLD})

    def test_a_non_string_owner_value_is_not_an_owner(self):
        self.write('tasks/proj/t1.json', {'status': 'in_progress', 'owner': ['old-session']})
        self.assertEqual(self.retire()['orphaned_tasks'], [])

    def test_terminal_lockless_tasks_are_not_orphaned(self):
        for status in LOCKLESS_STATUSES:
            self.lockless(f't-{status}', OLD, status=status)
        self.lockless('t-open', OLD)
        self.assertEqual(self.retire()['orphaned_tasks'], ['t-open'])
        self.assertEqual(self.names_in('orphans'), ['t-open.json'])

    def test_a_lockless_task_of_another_owner_or_project_is_not_orphaned(self):
        self.lockless('t-other', OTHER)
        self.lockless('t-elsewhere', OLD, project='elsewhere')
        self.assertEqual(self.retire()['orphaned_tasks'], [])

    def test_a_task_locked_by_another_session_is_not_orphaned_even_if_its_record_names_the_retired_one(self):
        self.locked('t1', OTHER)
        self.write('tasks/proj/t1.json', {'status': 'in_progress', 'owner_session_id': OLD, 'owner': OLD})
        result = self.retire()
        self.assertEqual((result['orphaned_tasks'], result['already_orphaned']), ([], []))
        self.assertEqual(self.names_in('orphans'), [])

    def test_a_dangling_lock_symlink_still_counts_as_a_lock(self):
        self.lockless('t1', OLD)
        (self.root / 'tasks/proj/t1.lock').symlink_to(self.root / 'nowhere')
        self.assertEqual(self.retire()['orphaned_tasks'], [])

    def test_both_kinds_are_listed_in_the_decision(self):
        self.locked('t-locked', OLD)
        self.lockless('t-lockless', OLD)
        result = self.retire()
        self.assertEqual(sorted(result['orphaned_tasks']), ['t-locked', 't-lockless'])
        (decision,) = (self.root / 'decisions/sessions').glob('*.json')
        self.assertEqual(json.loads(decision.read_text()), result)
        self.assertTrue((self.root / 'tasks/proj/t-locked.lock/owner.json').exists())

    def test_an_existing_orphan_record_stays_byte_identical_and_is_listed_as_already_orphaned(self):
        self.lockless('t1', OLD)
        self.locked('t2', OLD)
        self.write('orphans/t1.json', '{"sentinel":   1}')
        self.write('orphans/t2.json', '{"sentinel":   2}')
        result = self.retire()
        self.assertEqual(result['orphaned_tasks'], [])
        self.assertEqual(sorted(result['already_orphaned']), ['t1', 't2'])
        self.assertEqual((self.root / 'orphans/t1.json').read_text(), '{"sentinel":   1}')
        self.assertEqual((self.root / 'orphans/t2.json').read_text(), '{"sentinel":   2}')
        self.assertEqual(self.names_in('orphans'), ['t1.json', 't2.json'])

    def test_an_unreadable_task_record_of_the_project_is_skipped_with_a_fixed_reason(self):
        self.write('tasks/proj/t1.json', '{bad')
        self.lockless('t2', OLD)
        result = self.retire()
        self.assertEqual(result['skipped'], [{'record': 'tasks/proj/t1.json', 'reason': 'unreadable record'}])
        self.assertEqual(result['orphaned_tasks'], ['t2'])

    def test_a_locked_task_with_an_unreadable_task_record_is_skipped_with_the_task_record_path(self):
        self.write('tasks/proj/t1.json', '{bad')
        self.write('tasks/proj/t1.lock/owner.json', {'owner_session_id': OLD})
        result = self.retire()
        self.assertEqual(result['skipped'], [{'record': 'tasks/proj/t1.json', 'reason': 'unreadable record'}])
        self.assertEqual(self.names_in('orphans'), [])
        self.assertTrue((self.root / 'tasks/proj/t1.lock/owner.json').exists())

    def test_a_non_string_project_is_skipped_as_invalid_while_lock_based_orphaning_still_runs(self):
        self.write('sessions/x--num.json', {'role': 'worker', 'project': 123, 'session_id': 'num'})
        self.locked('t1', 'num')
        result = self.run_command('retire', '--session', 'num', '--evidence', 'unreachable')
        self.assertEqual(result['skipped'], [{'record': 'sessions/x--num.json', 'reason': 'invalid project name'}])
        self.assertEqual(result['orphaned_tasks'], ['t1'])
        self.assertEqual(result['archived_messages'], [])
        self.assertTrue((self.root / 'archive/sessions-removed/x--num.json').exists())

    def test_an_unreadable_lock_owner_of_the_project_is_skipped_with_a_fixed_reason(self):
        self.write('tasks/proj/t1.json', {'status': 'in_progress'})
        self.write('tasks/proj/t1.lock/owner.json', '{bad')
        result = self.retire()
        self.assertEqual(result['skipped'], [{'record': 'tasks/proj/t1.lock/owner.json',
                                              'reason': 'unreadable record'}])
        self.assertEqual(self.names_in('orphans'), [])

    def test_an_unreadable_lock_owner_of_another_project_still_aborts_before_any_change(self):
        self.lockless('t1', OLD)
        self.write('tasks/elsewhere/t9.lock/owner.json', '{bad')
        with self.assertRaisesRegex(ValueError, 'Malformed or unreadable record: tasks/elsewhere/t9.lock/owner.json'):
            self.retire()
        self.assertTrue((self.root / 'sessions/proj--old-session.json').exists())
        self.assertEqual(self.names_in('archive'), [])

    def test_a_lock_owner_id_that_is_not_a_string_in_the_scanned_project_is_skipped(self):
        for owner_id in (['old-session'], {'id': OLD}, 5, True):
            with self.subTest(owner_id=owner_id):
                self.write('tasks/proj/t1.json', {'status': 'in_progress'})
                self.write('tasks/proj/t1.lock/owner.json', {'owner_session_id': owner_id})
                result = self.retire()
                self.assertEqual(result['skipped'], [{'record': 'tasks/proj/t1.lock/owner.json',
                                                      'reason': 'unreadable record'}])
                self.assertEqual(result['orphaned_tasks'], [])
                self.assertEqual(self.names_in('orphans'), [])
                self.write('sessions/proj--old-session.json',
                           {'role': 'worker', 'project': 'proj', 'session_id': OLD})
                (self.root / 'archive/sessions-removed/proj--old-session.json').unlink()

    def test_a_lock_owner_id_that_is_not_a_string_elsewhere_aborts_with_the_fixed_line(self):
        self.write('tasks/elsewhere/t9.lock/owner.json', {'owner_session_id': ['x']})
        with self.assertRaisesRegex(ValueError, 'Malformed or unreadable record: tasks/elsewhere/t9.lock/owner.json'):
            self.retire()
        self.assertTrue((self.root / 'sessions/proj--old-session.json').exists())

    def test_a_lock_without_an_owner_id_is_not_orphaned_and_not_skipped(self):
        self.write('tasks/proj/t1.lock/owner.json', {})
        result = self.retire()
        self.assertEqual((result['orphaned_tasks'], result['skipped']), ([], []))

    def test_a_lock_without_a_task_record_is_orphaned_with_an_unknown_status(self):
        self.write('tasks/proj/t1.lock/owner.json', {'owner_session_id': OLD})
        self.assertEqual(self.retire()['orphaned_tasks'], ['t1'])
        self.assertIsNone(self.json_at('orphans/t1.json')['task_status'])

    def test_an_invalid_project_name_is_skipped_and_nothing_is_orphaned(self):
        self.register('weird', project='bad name')
        self.lockless('t1', 'weird', project='bad name')
        result = self.run_command('retire', '--session', 'weird', '--evidence', 'unreachable')
        self.assertEqual(result['skipped'], [{'record': 'sessions/bad name--weird.json',
                                              'reason': 'invalid project name'}])
        self.assertEqual(result['orphaned_tasks'], [])
        self.assertTrue((self.root / 'archive/sessions-removed/bad name--weird.json').exists())


class ArchivedWorkerTest(MailboxCase):
    def skipped_for(self, record_text_or_dict, name='x--a.json'):
        self.write(f'archive/sessions-removed/{name}', record_text_or_dict)
        skipped = []
        worker = archived_worker(self.root, self.root / 'archive/sessions-removed' / name, skipped)
        return worker, skipped

    def test_a_wellformed_worker_is_returned_without_skips(self):
        worker, skipped = self.skipped_for({'role': 'worker', 'project': 'p', 'session_id': 's', 'agent_id': 'a'})
        self.assertEqual((worker['session_id'], skipped), ('s', []))

    def test_a_worker_without_agent_id_is_wellformed(self):
        worker, skipped = self.skipped_for({'role': 'worker', 'project': 'p', 'session_id': 's'})
        self.assertEqual((worker['project'], skipped), ('p', []))

    def test_a_record_that_is_not_a_worker_is_ignored_silently(self):
        self.assertEqual(self.skipped_for({'role': 'orchestrator', 'project': 'p', 'session_id': 's'}), (None, []))

    def test_unreadable_records_are_skipped_with_a_fixed_reason(self):
        for content in ('{bad', '[]'):
            with self.subTest(content=content):
                worker, skipped = self.skipped_for(content)
                self.assertIsNone(worker)
                self.assertEqual(skipped, [{'record': 'archive/sessions-removed/x--a.json',
                                            'reason': 'unreadable record'}])

    def test_an_invalid_project_name_is_skipped_before_anything_else_is_checked(self):
        for project in ('../x', 'a/b', '', '.hidden', 5, None, 'bad name'):
            with self.subTest(project=project):
                worker, skipped = self.skipped_for({'role': 'worker', 'project': project})
                self.assertIsNone(worker)
                self.assertEqual([s['reason'] for s in skipped], ['invalid project name'])

    def test_a_malformed_registration_is_skipped_with_a_fixed_reason(self):
        cases = {'no session id': {'project': 'p'}, 'empty session id': {'project': 'p', 'session_id': ''},
                 'numeric session id': {'project': 'p', 'session_id': 5},
                 'numeric agent id': {'project': 'p', 'session_id': 's', 'agent_id': 5}}
        for name, fields in cases.items():
            with self.subTest(name):
                worker, skipped = self.skipped_for({'role': 'worker', **fields})
                self.assertIsNone(worker)
                self.assertEqual([s['reason'] for s in skipped], ['malformed registration'])


class SweepTest(MailboxCase):
    def setUp(self):
        super().setUp()
        self.archive_worker('gone')

    def sweep(self, *args):
        return self.run_command('sweep', *args)

    def seed_tasks(self):
        self.locked('t-locked', 'gone')
        self.lockless('t-lockless', 'gone', field='owner')
        self.lockless('t-done', 'gone', status='done')
        self.lockless('t-other', OTHER)

    def test_a_sweep_backfills_locked_and_lockless_orphans_for_the_archived_session(self):
        self.seed_tasks()
        result = self.sweep()
        self.assertEqual(sorted(result['orphaned_tasks']), ['t-locked', 't-lockless'])
        self.assertEqual(self.names_in('orphans'), ['t-locked.json', 't-lockless.json'])
        for task_id in result['orphaned_tasks']:
            orphan = self.json_at(f'orphans/{task_id}.json')
            self.assertEqual(orphan['retired_session'], 'gone')
            self.assertEqual(instant(orphan['orphaned_at']).replace(microsecond=0), instant(result['swept_at']))
        self.assertEqual(self.json_at('orphans/t-lockless.json')['lock'], None)
        self.assertEqual(self.json_at('orphans/t-locked.json')['lock'], 'tasks/proj/t-locked.lock')
        self.assertTrue((self.root / 'tasks/proj/t-locked.lock/owner.json').exists())

    def test_a_second_sweep_publishes_nothing_and_leaves_the_records_unchanged(self):
        self.seed_tasks()
        first = self.sweep()
        before = {name: (self.root / 'orphans' / name).read_bytes() for name in self.names_in('orphans')}
        second = self.sweep()
        self.assertEqual(second['orphaned_tasks'], [])
        self.assertEqual(sorted(second['already_orphaned']), sorted(first['orphaned_tasks']))
        self.assertIsNone(second['decision'])
        self.assertEqual({name: (self.root / 'orphans' / name).read_bytes() for name in self.names_in('orphans')}, before)
        self.assertEqual(self.names_in('decisions/sessions'), [Path(first['decision']).name])

    def test_a_session_registered_again_by_session_id_or_agent_id_is_skipped(self):
        self.archive_worker('gone2', agent_id='agent-gone')
        self.lockless('t1', 'gone')
        self.lockless('t2', 'gone2')
        self.register('fresh', agent_id='gone')
        self.register('gone2')
        result = self.sweep()
        self.assertEqual((result['orphaned_tasks'], result['already_orphaned']), ([], []))
        self.assertEqual(self.names_in('orphans'), [])

    def test_a_registration_that_shares_only_the_agent_id_blocks_the_sweep_of_that_archive(self):
        self.archive_worker('gone3', agent_id='shared-agent')
        self.lockless('t3', 'gone3')
        self.register('someone', agent_id='shared-agent')
        self.assertEqual(self.sweep()['orphaned_tasks'], [])

    def test_the_decision_has_the_documented_fields_and_matches_the_result(self):
        self.seed_tasks()
        self.write('tasks/proj/t-bad.json', '{bad')
        self.archive_worker('broken', project='bad name')
        result = self.sweep('--by', 'tester')
        (decision_file,) = (self.root / 'decisions/sessions').glob('*.json')
        decision = json.loads(decision_file.read_text())
        self.assertEqual(set(decision), {'id', 'type', 'swept_at', 'by', 'orphaned_tasks', 'already_orphaned',
                                         'skipped'})
        self.assertEqual(decision['id'], decision_file.stem)
        self.assertEqual((decision['type'], decision['by']), ('orphan_sweep', 'tester'))
        self.assertTrue(decision['swept_at'].endswith('Z'), decision['swept_at'])
        self.assertEqual(decision['orphaned_tasks'], result['orphaned_tasks'])
        self.assertEqual(decision['already_orphaned'], [])
        self.assertEqual(sorted(s['reason'] for s in decision['skipped']), ['invalid project name', 'unreadable record'])
        self.assertEqual(result['decision'], f'decisions/sessions/{decision_file.name}')
        self.assertEqual({k: v for k, v in result.items() if k != 'decision'}, decision)

    def test_a_non_string_project_in_an_archived_registration_is_skipped_as_invalid(self):
        self.write('archive/sessions-removed/x--num.json', {'role': 'worker', 'project': 123, 'session_id': 'num'})
        self.locked('t-num', 'num')
        result = self.sweep()
        self.assertEqual(result['skipped'], [{'record': 'archive/sessions-removed/x--num.json',
                                              'reason': 'invalid project name'}])
        self.assertEqual(result['orphaned_tasks'], [])

    def test_a_current_registration_with_non_string_ids_does_not_block_or_break_the_sweep(self):
        self.write('sessions/x--list.json', {'role': 'worker', 'project': 'proj', 'session_id': ['gone'],
                                            'agent_id': {'gone': 1}})
        self.lockless('t1', 'gone')
        self.assertEqual(self.sweep()['orphaned_tasks'], ['t1'])

    def test_the_default_actor_is_the_orchestrator(self):
        self.lockless('t1', 'gone')
        self.assertEqual(self.sweep()['by'], 'orchestrator')

    def test_a_sweep_without_orphans_has_no_decision_and_writes_no_file(self):
        result = self.sweep()
        self.assertEqual((result['orphaned_tasks'], result['already_orphaned'], result['decision']), ([], [], None))
        self.assertFalse((self.root / 'decisions').exists())
        self.assertFalse((self.root / 'orphans').exists())

    def test_a_sweep_without_an_archive_directory_finds_nothing(self):
        (self.root / 'archive/sessions-removed/proj--gone.json').unlink()
        (self.root / 'archive/sessions-removed').rmdir()
        self.assertIsNone(self.sweep()['decision'])

    def test_skips_alone_do_not_publish_a_decision(self):
        self.write('archive/sessions-removed/x--broken.json', '{bad')
        self.write('tasks/proj/t-bad.json', '{bad')
        result = self.sweep()
        self.assertEqual(len(result['skipped']), 2)
        self.assertIsNone(result['decision'])
        self.assertFalse((self.root / 'decisions').exists())

    def test_non_worker_and_non_json_archive_entries_are_ignored(self):
        self.write('archive/sessions-removed/orch.json', {'role': 'orchestrator', 'project': 'proj', 'session_id': 'o'})
        self.write('archive/sessions-removed/notes.txt', 'ignore')
        self.assertEqual(self.sweep()['skipped'], [])

    def test_an_invalid_project_name_is_skipped_before_any_task_record_is_read(self):
        self.write('archive/sessions-removed/evil.json',
                   {'role': 'worker', 'project': '../escape', 'session_id': 'evil'})
        self.write('escape/t.json', '{bad')
        self.write('escape/t.lock/owner.json', '{bad')
        result = self.sweep()
        self.assertEqual([s['reason'] for s in result['skipped']], ['invalid project name'])
        self.assertEqual(self.names_in('orphans'), [])

    def test_a_malformed_archived_registration_is_skipped_and_the_others_still_swept(self):
        self.write('archive/sessions-removed/a--broken.json', {'role': 'worker', 'project': 'proj'})
        self.lockless('t1', 'gone')
        result = self.sweep()
        self.assertEqual(result['skipped'], [{'record': 'archive/sessions-removed/a--broken.json',
                                              'reason': 'malformed registration'}])
        self.assertEqual(result['orphaned_tasks'], ['t1'])

    def test_an_unreadable_lock_of_another_project_still_aborts_the_sweep(self):
        self.write('tasks/elsewhere/t9.lock/owner.json', '{bad')
        with self.assertRaisesRegex(ValueError, 'Malformed or unreadable record'):
            self.sweep()

    def test_an_unreadable_current_registration_aborts_the_sweep(self):
        self.write('sessions/x--broken.json', '{bad')
        with self.assertRaisesRegex(ValueError, 'Malformed or unreadable record: sessions/x--broken.json'):
            self.sweep()

    def test_a_failed_decision_publication_leaves_no_temporary_file(self):
        self.lockless('t1', 'gone')
        with self.link_refused_into('decisions'):
            with self.assertRaises(OSError):
                self.sweep()
        self.assertEqual(self.names_in('decisions/sessions'), [])

    def test_the_command_line_entry_point_returns_and_prints_the_result(self):
        self.lockless('t1', 'gone')
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            result = self.sweep('--by', 'cli')
        self.assertEqual(json.loads(output.getvalue()), result)
        self.assertEqual((result['by'], result['orphaned_tasks']), ('cli', ['t1']))


class LocklessTakeoverTest(MailboxCase):
    def setUp(self):
        super().setUp()
        self.register(OLD)
        self.lockless('t1', OLD)
        self.run_command('retire', '--session', OLD, '--evidence', 'unreachable')
        self.register(NEW)

    def takeover(self, task='t1', to=NEW):
        return self.run_command('takeover', '--task', task, '--to', to, '--evidence', 'worktree clean, continuing')

    def test_a_lockless_takeover_creates_the_lock_with_one_succession_entry_from_the_previous_owner(self):
        result = self.takeover()
        owner = self.json_at('tasks/proj/t1.lock/owner.json')
        self.assertEqual(owner['owner_session_id'], NEW)
        (entry,) = owner['succession']
        self.assertEqual((entry['from'], entry['to']), (OLD, NEW))
        self.assertEqual(entry['orphan_record'], 'orphans/t1.json')
        self.assertEqual(entry['orphan_archive'], 'archive/orphans-resolved/t1.json')
        self.assertEqual(result['succession'], owner['succession'])
        self.assertEqual(self.names_in('tasks/proj/t1.lock'), ['owner.json'])
        self.assertFalse((self.root / 'orphans/t1.json').exists())
        self.assertTrue((self.root / 'archive/orphans-resolved/t1.json').exists())
        self.assertEqual(self.json_at('tasks/proj/t1.json')['owner_session_id'], OLD)

    def test_lockless_takeover_refuses_changed_owner_or_closed_task(self):
        for owner, status in ((OTHER, 'in_progress'), (OLD, 'done')):
            with self.subTest(owner=owner, status=status):
                self.lockless('t1', owner, status)
                with self.assertRaisesRegex(ValueError, 'no longer names the recorded previous owner or is closed'):
                    self.takeover()
                self.assertFalse((self.root / 'tasks/proj/t1.lock').exists())
                self.assertTrue((self.root / 'orphans/t1.json').exists())

    def test_an_existing_lock_refuses_the_takeover_and_keeps_the_orphan_record(self):
        (self.root / 'tasks/proj/t1.lock').mkdir()
        with self.assertRaisesRegex(ValueError, 'already holds a lock; the orphan record is kept'):
            self.takeover()
        self.assertTrue((self.root / 'orphans/t1.json').exists())
        self.assertEqual(self.names_in('tasks/proj/t1.lock'), [])
        self.assertEqual(self.names_in('archive/orphans-resolved'), [])

    def test_lockless_takeover_recovers_after_owner_link_interruption(self):
        lock = self.root / 'tasks/proj/t1.lock'
        real_link = os.link

        def stop_at_owner_link(source, target, *args, **kwargs):
            if Path(target) == lock.resolve() / 'owner.json':
                self.assertNotEqual(Path(source).parent, lock.resolve())
                self.assertEqual(self.names_in(lock.relative_to(self.root)), [])
                raise SystemExit('synthetic process exit before owner link')
            return real_link(source, target, *args, **kwargs)

        with mock.patch('reconcile_sessions.os.link', stop_at_owner_link):
            with self.assertRaises(SystemExit):
                self.takeover()
        self.assertTrue(lock.is_dir())
        self.assertEqual(self.names_in(lock.relative_to(self.root)), [])
        self.assertTrue((self.root / 'orphans/t1.json').exists())
        self.assertTrue(self.takeover()['execution_authorized'])
        self.assertEqual(self.json_at('tasks/proj/t1.lock/owner.json')['owner_session_id'], NEW)

    def test_lockless_takeover_recovers_after_owner_link_before_orphan_archive(self):
        lock = self.root / 'tasks/proj/t1.lock'
        real_link = os.link

        def stop_after_owner_link(source, target, *args, **kwargs):
            result = real_link(source, target, *args, **kwargs)
            if Path(target) == lock.resolve() / 'owner.json':
                raise SystemExit('synthetic process exit after owner link')
            return result

        with mock.patch('reconcile_sessions.os.link', stop_after_owner_link):
            with self.assertRaises(SystemExit):
                self.takeover()
        owner_file = lock / 'owner.json'
        before = owner_file.read_bytes()
        self.assertEqual(self.names_in(lock.relative_to(self.root)), ['owner.json'])
        self.assertTrue((self.root / 'orphans/t1.json').exists())
        self.assertTrue(self.takeover()['execution_authorized'])
        self.assertEqual(owner_file.read_bytes(), before)
        self.assertFalse((self.root / 'orphans/t1.json').exists())

    def test_lockless_takeover_keeps_unknown_file_during_retry(self):
        lock = self.root / 'tasks/proj/t1.lock'

        def interrupted_publish(lock_dir, owner):
            lock_dir.mkdir()
            raise OSError('synthetic process interruption')

        with mock.patch('reconcile_sessions.claim_new_lock', interrupted_publish):
            with self.assertRaises((ValueError, OSError)):
                self.takeover()
        unexpected = lock / 'unknown'
        unexpected.write_bytes(b'leave in place')
        with self.assertRaises(ValueError):
            self.takeover()
        self.assertEqual(unexpected.read_bytes(), b'leave in place')
        self.assertEqual(self.names_in(lock.relative_to(self.root)), ['unknown'])
        self.assertTrue((self.root / 'orphans/t1.json').exists())

    def test_recovers_lockless_owner_publication_interrupted_after_mkdir(self):
        lock = self.root / 'tasks/proj/t1.lock'

        def interrupted_publish(lock_dir, owner):
            lock_dir.mkdir()
            raise OSError('synthetic process interruption')

        with mock.patch('reconcile_sessions.claim_new_lock', interrupted_publish):
            with self.assertRaises((ValueError, OSError)):
                self.takeover()
        self.assertTrue(lock.is_dir())
        self.assertEqual(self.names_in(lock.relative_to(self.root)), [])
        self.assertTrue((self.root / 'orphans/t1.json').exists())
        self.assertTrue(self.takeover()['execution_authorized'])
        self.assertEqual(self.json_at('tasks/proj/t1.lock/owner.json')['owner_session_id'], NEW)
        self.assertFalse((self.root / 'orphans/t1.json').exists())

    def test_a_failed_owner_record_removes_the_empty_lock_directory_and_keeps_the_orphan(self):
        with self.link_refused_into('t1.lock/owner.json'):
            with self.assertRaises(ValueError) as caught:
                self.takeover()
        self.assertEqual(str(caught.exception), 'The lock owner record could not be published; the orphan record is kept')
        self.assertFalse((self.root / 'tasks/proj/t1.lock').exists())
        self.assertTrue((self.root / 'orphans/t1.json').exists())
        self.assertEqual(self.names_in('archive/orphans-resolved'), [])

    def test_a_failed_cleanup_of_the_lock_directory_still_ends_with_the_fixed_line(self):
        with self.link_refused_into('t1.lock/owner.json'), \
                mock.patch.object(Path, 'rmdir', side_effect=OSError('busy')):
            with self.assertRaisesRegex(ValueError, 'could not be published; the orphan record is kept'):
                self.takeover()
        self.assertTrue((self.root / 'orphans/t1.json').exists())

    def test_a_task_taken_over_lockless_keeps_the_chain_when_taken_over_again(self):
        self.takeover()
        self.run_command('retire', '--session', NEW, '--evidence', 'unreachable')
        self.register(OTHER)
        result = self.run_command('takeover', '--task', 't1', '--to', OTHER, '--evidence', 'again')
        self.assertEqual([(e['from'], e['to']) for e in result['succession']], [(OLD, NEW), (NEW, OTHER)])

    def test_a_succession_that_is_not_a_list_refuses_a_lockless_takeover_before_any_change(self):
        orphan_file = self.root / 'orphans/t1.json'
        for succession in ('oops', {'a': 1}, 5, None):
            with self.subTest(succession=succession):
                orphan = json.loads(orphan_file.read_text())
                orphan['previous_owner']['succession'] = succession
                orphan_file.write_text(json.dumps(orphan))
                before = orphan_file.read_bytes()
                with self.assertRaisesRegex(ValueError, 'Malformed or unreadable record: orphans/t1.json'):
                    self.takeover()
                self.assertEqual(orphan_file.read_bytes(), before)
                self.assertFalse((self.root / 'tasks/proj/t1.lock').exists())
                self.assertEqual(self.names_in('archive/orphans-resolved'), [])

    def test_a_succession_that_is_not_a_list_refuses_a_locked_takeover_before_any_change(self):
        self.register('holder')
        for succession in ('oops', {'a': 1}, 5, None):
            with self.subTest(succession=succession):
                self.write('tasks/proj/t2.json', {'status': 'in_progress'})
                owner_file = self.write('tasks/proj/t2.lock/owner.json',
                                        {'owner_session_id': 'holder', 'succession': succession})
                self.run_command('retire', '--session', 'holder', '--evidence', 'unreachable')
                before = owner_file.read_bytes()
                with self.assertRaisesRegex(ValueError,
                                            'Malformed or unreadable record: tasks/proj/t2.lock/owner.json'):
                    self.takeover(task='t2')
                self.assertEqual(owner_file.read_bytes(), before)
                self.assertTrue((self.root / 'orphans/t2.json').exists())
                self.assertEqual(self.names_in('archive/orphans-resolved'), [])
                (self.root / 'orphans/t2.json').unlink()
                (self.root / 'archive/sessions-removed/proj--holder.json').rename(self.root / 'sessions/proj--holder.json')

    def test_a_new_owner_of_another_project_is_refused_and_nothing_changes(self):
        self.register('stranger', project='elsewhere')
        with self.assertRaisesRegex(ValueError, 'not proj'):
            self.takeover(to='stranger')
        self.assertFalse((self.root / 'tasks/proj/t1.lock').exists())
        self.assertTrue((self.root / 'orphans/t1.json').exists())

    def test_a_previous_owner_registered_again_is_refused_before_a_lock_is_created(self):
        self.register(OLD)
        with self.assertRaisesRegex(ValueError, 'registered again'):
            self.takeover()
        self.assertFalse((self.root / 'tasks/proj/t1.lock').exists())


class OrphanValidationTest(MailboxCase):
    BASE = {'task_id': 't', 'project': 'proj', 'task': 'tasks/proj/t.json', 'lock': None,
            'previous_owner': {'owner_session_id': OLD}, 'task_status': 'in_progress', 'orphaned_at': 'x',
            'retired_session': OLD, 'worktrees': [], 'resolution': 'x', 'owner_source': 'task_record'}
    GONE = object()

    def setUp(self):
        super().setUp()
        self.register(NEW)
        self.task_file = self.write('tasks/proj/t.json', {'status': 'in_progress', 'owner_session_id': OLD})

    def orphan_with(self, **changes):
        record = {k: v for k, v in {**self.BASE, **changes}.items() if v is not self.GONE}
        return self.write('orphans/t.json', record)

    def assert_refused_untouched(self, **changes):
        path = self.orphan_with(**changes)
        before = path.read_bytes()
        with self.assertRaisesRegex(ValueError, 'Malformed or unreadable record: orphans/t.json'):
            self.run_command('takeover', '--task', 't', '--to', NEW, '--evidence', 'x')
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.names_in('tasks/proj'), ['t.json'])
        self.assertFalse((self.root / 'archive/orphans-resolved').exists())

    def test_a_wellformed_lockless_orphan_is_accepted(self):
        self.orphan_with()
        result = self.run_command('takeover', '--task', 't', '--to', NEW, '--evidence', 'x')
        self.assertEqual(result['task_id'], 't')

    def test_a_task_id_that_differs_from_the_file_stem_is_refused(self):
        for task_id in ('x', '../x', 'proj/t', '', None, 5):
            with self.subTest(task_id=task_id):
                self.assert_refused_untouched(task_id=task_id)

    def test_an_invalid_project_name_is_refused(self):
        for project in ('../x', 'bad name', '', '.x', 'a/b', None, 5, ['proj']):
            with self.subTest(project=project):
                self.assert_refused_untouched(project=project)

    def test_a_lock_path_other_than_the_task_lock_is_refused(self):
        for lock in ('tasks/proj/other.lock', 'tasks/other/t.lock', '../x', '', 5, ['tasks/proj/t.lock'],
                     '/tasks/proj/t.lock'):
            with self.subTest(lock=lock):
                self.assert_refused_untouched(lock=lock)

    def test_a_missing_or_malformed_retired_session_is_refused(self):
        for retired in (self.GONE, None, 5):
            with self.subTest(retired=retired):
                self.assert_refused_untouched(retired_session=retired)

    def test_a_bad_previous_owner_is_refused_for_a_lockless_orphan(self):
        for previous in (self.GONE, None, 'old', [], {}, {'owner_session_id': 5}, {'owner_session_id': None}):
            with self.subTest(previous=previous):
                self.assert_refused_untouched(previous_owner=previous)

    def test_a_locked_orphan_does_not_need_a_previous_owner_field(self):
        self.write('tasks/proj/t.lock/owner.json', {'owner_session_id': OLD})
        self.orphan_with(lock='tasks/proj/t.lock', previous_owner=self.GONE)
        result = self.run_command('takeover', '--task', 't', '--to', NEW, '--evidence', 'x')
        self.assertEqual(result['succession'][0]['from'], OLD)
        self.assertEqual(self.json_at('tasks/proj/t.lock/owner.json')['owner_session_id'], NEW)

    def test_a_task_id_that_is_not_a_plain_name_is_refused_before_any_read(self):
        for task_id in ('../x', 'a/b', 'a\\b', '..', '.', ''):
            with self.subTest(task_id=task_id):
                with self.assertRaisesRegex(ValueError, 'plain record name'):
                    self.run_command('takeover', '--task', task_id, '--to', NEW, '--evidence', 'x')

    def test_is_plain_name_accepts_only_bare_names(self):
        for name in ('t1', 'a.b', 'T-1_x'):
            self.assertTrue(is_plain_name(name), name)
        for name in ('', '.', '..', 'a/b', 'a\\b', 'a\0b', 5, None):
            self.assertFalse(is_plain_name(name), repr(name))


if __name__ == '__main__':
    unittest.main()
