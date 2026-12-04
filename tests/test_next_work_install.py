"""Exercise the shipped installer and installed runner across two UTC slots."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = Path('.agents/skills/mailbox-orchestrator/scripts')
ORCH = '30000000-0000-4000-8000-000000000001'
WORKER = '30000000-0000-4000-8000-000000000002'
REPLY = '30000000-0000-4000-8000-000000000003'
TWO_TICKS = """
from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
import sys
import status_round_runner as runner

root, orch, worker, reply_id = Path.cwd(), *sys.argv[1:]
status = runner.require_siblings()
assert Path(status.receive.__file__).resolve().parent == Path(runner.__file__).resolve().parent
first = datetime(2026,11,29,12,0,tzinfo=timezone.utc)
notify = lambda *a, **k: {'notification':'unconfirmed','wake':'unconfirmed','reason':'recipient_unavailable'}
assert runner.run_tick(root, orch, first, status, notify=notify)
[request_path] = list((root/'inbox/sample').glob('*.json'))
request = json.loads(request_path.read_text())
assert request['type'] == 'status_request'
reply = dict(request['expected_reply'], id=reply_id, status='working', task_ids=[],
             created_at='2026-11-29T12:02:00Z', summary='Synthetic status reply')
for key in ('task_id','blocker'): reply.pop(key)
(root/'inbox/orchestrator'/(reply_id+'.json')).write_text(json.dumps(reply))
second=first+timedelta(minutes=15)
assert runner.run_tick(root, orch, second, status, notify=notify)
records=[json.loads((root/'status-rounds'/t.strftime(runner.TICK_NAME_FORMAT)).read_text())
         for t in (first,second)]
print(json.dumps(records))
"""


DOC = '.agents/skills/mailbox-orchestrator/SKILL.md'
REFERENCE = '.agents/skills/mailbox-orchestrator/references/next-work.md'
REGISTER_DOC = '.agents/skills/mailbox-register-sessions/SKILL.md'
WATCHER_DOC = '.agents/skills/mailbox-watcher/SKILL.md'
NOT_REGULAR = 'ERROR: A managed mailbox runtime file is not a regular file.\n'
AUTHOR = ('-c', 'user.name=Fixture Author', '-c', 'user.email=fixture@example.invalid',
          '-c', 'commit.gpgsign=false')


def git_environment(home):
    return dict(os.environ, HOME=str(home), GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1')


def git(app, home, *args):
    subprocess.run(['git', '-C', str(app), *AUTHOR, *args], env=git_environment(home), check=True,
                   capture_output=True, timeout=30)


def copy_app(destination, home, commit=False):
    """A private copy of the checkout files prepare-team.sh reads, optionally with one commit of history."""
    for name in ('scripts', 'workspace'):
        shutil.copytree(REPO / name, destination / name, symlinks=True,
                        ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copyfile(REPO / 'README.md', destination / 'README.md')
    for module in REPO.glob('*.py'):  # the dispatch gate and the dashboard modules it imports at runtime
        shutil.copyfile(module, destination / module.name)
    if commit:
        git(destination, home, 'init', '-q')
        git(destination, home, 'add', '-A')
        git(destination, home, 'commit', '-q', '-m', 'publish')
    return destination


class NextWorkInstallTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        self.root = Path(temp.name)
        self.scripts = self.root / SCRIPTS
        self.app = REPO

    def install(self):
        result = subprocess.run(['sh', str(self.app / 'scripts/prepare-team.sh'), str(self.root)],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def installed(self, command, *args):
        return subprocess.run([sys.executable, '-B', '-c', command, *args],
                              cwd=self.root, env={'PYTHONPATH': str(self.scripts)},
                              text=True, capture_output=True, timeout=30)

    def two_ticks(self, scenario):
        for route in ('sample', 'orchestrator'):
            (self.root / 'inbox' / route).mkdir(parents=True)
        (self.root / 'sessions').mkdir()
        (self.root / 'sessions/worker.json').write_text(json.dumps({
            'role': 'worker', 'project': 'sample', 'session_id': WORKER}))
        (self.root / 'sessions/orchestrator.json').write_text(json.dumps({
            'role': 'orchestrator', 'session_id': ORCH}))
        (self.root / 'projects.json').write_text(json.dumps({'projects': [{'id': 'sample'}]}))
        result = self.installed(TWO_TICKS, ORCH, WORKER, REPLY)
        self.assertEqual((result.returncode, result.stderr), (0, ''), result.stderr)
        first, second = json.loads(result.stdout)
        self.assertEqual((first['errors'], second['errors']), ([], []))
        for tick in (first, second):
            self.assertEqual(tick['next_work']['reason'], 'no_active_goal')
        self.assertIsNone(first['collect'])
        [worker] = second['collect']['workers']
        self.assertEqual((worker['project'], worker['session_id'], worker['status'], worker['reply']),
                         ('sample', WORKER, 'working', f'inbox/orchestrator/{REPLY}.json'))
        self.assertEqual(second['previous_slot'], first['slot'])
        if os.environ.get('SHOW_NEXT_WORK_PROOF') == '1':
            print(json.dumps({'scenario': scenario, 'slots': [first['slot'], second['slot']],
                              'errors': [first['errors'], second['errors']], 'collected': worker}))

    def test_clean_install_is_repeatable_and_collects_previous_reply_on_second_slot(self):
        self.install()
        before = (self.scripts / 'receive.py').stat().st_mtime_ns
        self.install()
        self.assertEqual((self.scripts / 'receive.py').stat().st_mtime_ns, before)
        self.two_ticks('fresh_install')

    def test_upgrade_keeps_local_rules_and_original_script_but_loads_compatible_runtime(self):
        self.app = copy_app(self.tmp / 'app', self.tmp, commit=True)
        self.root = self.tmp / 'mailbox'
        self.root.mkdir()
        self.scripts = self.root / SCRIPTS
        self.install()
        preserved = [self.root / 'AGENTS.md']
        for rule in preserved:
            rule.write_text(f'local synthetic customization: {rule.name}\n')
        registration = self.root / REGISTER_DOC
        registration_local = registration.read_text() + '\nlocal registration customization\n'
        registration.write_text(registration_local)
        skill = self.scripts.parent / 'SKILL.md'
        merged_skill = skill.read_text() + 'local synthetic customization: SKILL.md\n'
        skill.write_text(merged_skill)
        installed = self.scripts / 'receive.py'
        legacy_source = installed.read_text().replace('def attach_context(', 'def legacy_context(')
        installed.write_text(legacy_source)
        check = self.installed("import status_round_runner as r; print(r.load_status_round() is None)")
        self.assertEqual((check.returncode, check.stdout.strip()), (0, 'True'))
        self.install()
        self.install()
        for rule in preserved:
            self.assertEqual(rule.read_text(), f'local synthetic customization: {rule.name}\n')
        self.assertEqual(skill.read_text(), merged_skill)
        self.assertEqual(registration.read_text(), registration_local)
        [backup] = list((self.root / '.team-runtime-backups').glob('*/receive.py'))
        self.assertEqual(backup.read_text(), legacy_source)
        self.assertEqual(list((self.root / '.team-runtime-backups').glob('*/SKILL.md')), [])
        self.assertEqual(installed.read_bytes(), (REPO / 'workspace' / SCRIPTS / 'receive.py').read_bytes())
        self.two_ticks('upgrade_legacy_receive')


LINES = [f'line {number}' for number in range(1, 21)]


def document(**replacements):
    """Twenty numbered lines with some of them replaced, keyed as line_<n>."""
    return ''.join(replacements.get(f'line_{n}', text) + '\n' for n, text in enumerate(LINES, 1))


class UpgradeTests(unittest.TestCase):
    """prepare-team.sh on an existing mailbox: managed scripts and merged orchestrator documents."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        self.app = copy_app(self.tmp / 'app', self.tmp)
        self.root = self.tmp / 'mailbox'
        self.root.mkdir()
        self.env = git_environment(self.tmp)
        self.orchestrator_scripts = self.root / SCRIPTS
        self.backup_root = self.root / '.team-runtime-backups'

    def publish(self, **texts):
        """Write template documents and commit them as the newest published version."""
        for relative, text in texts.items():
            path = self.app / 'workspace' / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        if not (self.app / '.git').exists():
            git(self.app, self.tmp, 'init', '-q')
        git(self.app, self.tmp, 'add', '-A')
        git(self.app, self.tmp, 'commit', '-q', '-m', 'publish', '--allow-empty')

    def prepare(self, **env):
        return subprocess.run(['sh', str(self.app / 'scripts/prepare-team.sh'), str(self.root)],
                              env=dict(self.env, **env), capture_output=True, text=True, timeout=60)

    def install(self, **env):
        result = self.prepare(**env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def backups(self):
        return sorted(self.backup_root.iterdir()) if self.backup_root.exists() else []

    def template(self, relative):
        return (self.app / 'workspace' / relative).read_bytes()

    def mailbox_files(self):
        files = {}
        for path in sorted(self.root.rglob('*')):
            if path.is_file() or path.is_symlink():
                status = path.lstat()
                files[str(path.relative_to(self.root))] = (
                    os.readlink(path) if path.is_symlink() else path.read_bytes(), status.st_mode, status.st_mtime_ns)
        return files

    def leftover_temporaries(self):
        return sorted(str(path) for path in self.root.rglob('.team-setup.*'))

    def note_pattern(self, relative):
        return (rf'NOTE: Local edits in {re.escape(relative)} could not all be kept; review the backup in '
                rf'\.team-runtime-backups/upgrade\.[A-Za-z0-9]{{6}}\.')

    def seed_published_document(self, relative=DOC):
        """Install the first published version of a document, with history."""
        self.publish(**{relative: document()})
        self.install()
        return self.root / relative

    def test_differing_scripts_are_backed_up_flat_and_replaced(self):
        self.install()
        edited = {SCRIPTS / 'reconcile_sessions.py': '# local reconcile\n',
                  Path('.agents/skills/mailbox-register-sessions/scripts/ensure_structure.py'): '# local ensure\n'}
        for relative, text in edited.items():
            (self.root / relative).write_text(text)
        self.install()
        [backup_dir] = self.backups()
        self.assertEqual(sorted(path.name for path in backup_dir.iterdir()),
                         ['ensure_structure.py', 'reconcile_sessions.py'])
        for relative, text in edited.items():
            self.assertEqual((backup_dir / relative.name).read_text(), text)
            self.assertEqual((self.root / relative).read_bytes(), self.template(relative))

    def test_identical_scripts_and_documents_are_left_untouched_without_a_backup_directory(self):
        self.install()
        before = self.mailbox_files()
        result = self.install()
        self.assertEqual((result.stdout, result.stderr), ('', ''))
        self.assertEqual(self.mailbox_files(), before)
        self.assertFalse(self.backup_root.exists())

    def test_script_target_that_is_not_a_regular_file_is_refused(self):
        self.install()
        target = self.orchestrator_scripts / 'reconcile_sessions.py'
        sentinel = self.tmp / 'outside.py'
        sentinel.write_text('# outside\n')
        for kind in ('symlink', 'dangling symlink', 'directory'):
            with self.subTest(kind):
                target.unlink() if target.is_symlink() or target.is_file() else target.rmdir()
                if kind == 'symlink':
                    target.symlink_to(sentinel)
                elif kind == 'dangling symlink':
                    target.symlink_to(self.tmp / 'missing.py')
                else:
                    target.mkdir()
                result = self.prepare()
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stderr, NOT_REGULAR)
                self.assertEqual(sentinel.read_text(), '# outside\n')
                self.assertEqual(target.is_symlink(), kind != 'directory')
                self.assertFalse(self.backup_root.exists())

    def test_missing_orchestrator_documents_are_copied_without_a_backup(self):
        self.install()
        references = sorted((self.app / 'workspace/.agents/skills/mailbox-orchestrator/references').glob('*.md'))
        self.assertTrue(references)
        for relative in [DOC] + [str(path.relative_to(self.app / 'workspace')) for path in references]:
            (self.root / relative).unlink()
        result = self.install()
        for relative in [DOC] + [str(path.relative_to(self.app / 'workspace')) for path in references]:
            self.assertEqual((self.root / relative).read_bytes(), self.template(relative), relative)
        self.assertEqual(result.stdout, '')
        self.assertFalse(self.backup_root.exists())

    def test_orchestrator_document_that_is_not_a_regular_file_is_refused(self):
        self.install()
        sentinel = self.tmp / 'outside.md'
        sentinel.write_text('outside\n')
        for relative, kind in ((DOC, 'symlink'), (REFERENCE, 'symlink'), (DOC, 'directory')):
            with self.subTest(relative=relative, kind=kind):
                target = self.root / relative
                target.unlink() if target.is_symlink() or target.is_file() else target.rmdir()
                if kind == 'symlink':
                    target.symlink_to(sentinel)
                else:
                    target.mkdir()
                result = self.prepare()
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stderr, NOT_REGULAR)
                self.assertEqual(sentinel.read_text(), 'outside\n')
                self.assertEqual(target.is_symlink(), kind == 'symlink')
                self.assertFalse(self.backup_root.exists())
                self.assertEqual(self.leftover_temporaries(), [])
                target.unlink() if target.is_symlink() else target.rmdir()
                (self.root / relative).write_bytes(self.template(relative))

    def test_non_conflicting_local_edit_is_kept_on_the_new_template_and_the_old_copy_is_backed_up(self):
        installed = self.seed_published_document()
        local = document(line_18='line 18 local')
        installed.write_text(local)
        installed.chmod(0o640)
        self.publish(**{DOC: document(line_2='line 2 published')})
        result = self.install()
        self.assertEqual(installed.read_text(), document(line_2='line 2 published', line_18='line 18 local'))
        [backup_dir] = self.backups()
        self.assertEqual((backup_dir / 'SKILL.md').read_text(), local)
        self.assertEqual(installed.stat().st_mode & 0o777, 0o640)
        self.assertEqual((result.stdout, result.stderr), ('', ''))
        self.assertEqual(self.leftover_temporaries(), [])

    def test_watcher_and_registration_skill_upgrade_merges_local_customizations(self):
        originals = {WATCHER_DOC: document(line_18='local watcher customization'),
                     REGISTER_DOC: document(line_18='local registration customization')}
        first = {relative: document() for relative in originals}
        self.publish(**first)
        self.install()
        for relative, local in originals.items():
            installed = self.root / relative
            installed.write_text(local)
            installed.chmod(0o640)
        preserved = {'AGENTS.md': 'local agents rules\n', 'CLAUDE.md': 'local claude rules\n'}
        for relative, text in preserved.items():
            (self.root / relative).write_text(text)
        published = {WATCHER_DOC: 'published watcher instructions',
                     REGISTER_DOC: 'published native Codex registration instructions'}
        self.publish(**{relative: document(line_2=text) for relative, text in published.items()})
        result = self.install()
        for relative, text in published.items():
            with self.subTest(relative=relative):
                installed = self.root / relative
                self.assertEqual(installed.read_text(),
                                 document(line_2=text, line_18=originals[relative].splitlines()[17]))
                self.assertEqual(installed.stat().st_mode & 0o777, 0o640)
        [backup_dir] = self.backups()
        # Both source documents have the same basename; neither old copy may
        # overwrite the other in the shared upgrade backup directory.
        backup_contents = [path.read_text() for path in backup_dir.rglob('*') if path.is_file()]
        self.assertCountEqual(backup_contents, originals.values())
        self.assertEqual((result.stdout, result.stderr), ('', ''))
        for relative, text in preserved.items():
            self.assertEqual((self.root / relative).read_text(), text)
        before = self.mailbox_files()
        repeat = self.install()
        self.assertEqual((repeat.stdout, repeat.stderr), ('', ''))
        self.assertEqual(self.mailbox_files(), before)
        self.assertEqual(len(self.backups()), 1)
        self.assertEqual(self.leftover_temporaries(), [])

    def test_conflicting_local_edit_takes_the_template_and_prints_one_note_with_relative_paths(self):
        installed = self.seed_published_document()
        local = document(line_2='line 2 local', line_18='line 18 local')
        installed.write_text(local)
        published = {f'line_{n}': f'line {n} published' for n in range(2, 6)}
        self.publish(**{DOC: document(**published)})
        result = self.install()
        self.assertEqual(installed.read_text(), document(line_18='line 18 local', **published))
        [backup_dir] = self.backups()
        self.assertEqual((backup_dir / 'SKILL.md').read_text(), local)
        [note] = result.stdout.splitlines()
        self.assertRegex(note, '^' + self.note_pattern(DOC) + '$')
        self.assertIn(backup_dir.name, note)
        self.assertNotIn(str(self.tmp), result.stdout + result.stderr)

    def test_document_without_a_usable_base_is_replaced_by_the_template_with_a_note(self):
        installed = self.root / DOC
        self.install()
        installed.write_text('local text without any published ancestor\n')
        result = self.install()
        self.assertEqual(installed.read_bytes(), self.template(DOC))
        [backup_dir] = self.backups()
        self.assertEqual((backup_dir / 'SKILL.md').read_text(), 'local text without any published ancestor\n')
        [note] = result.stdout.splitlines()
        self.assertRegex(note, '^' + self.note_pattern(DOC) + '$')

    def test_note_is_printed_once_per_replaced_document_and_never_for_an_unchanged_one(self):
        self.install()
        for relative in (DOC, REFERENCE):
            (self.root / relative).write_text('local text\n')
        first = self.install()
        self.assertEqual(sorted(re.findall(r'in (\S+) could', first.stdout)), sorted([DOC, REFERENCE]))
        self.assertEqual(len(self.backups()), 1)
        second = self.install()
        self.assertEqual((second.stdout, second.stderr), ('', ''))
        self.assertEqual(len(self.backups()), 1)

    def test_merged_local_edit_is_stable_on_the_next_setup(self):
        installed = self.seed_published_document()
        installed.write_text(document(line_18='line 18 local'))
        self.publish(**{DOC: document(line_2='line 2 published')})
        self.install()
        before = self.mailbox_files()
        result = self.install()
        self.assertEqual((result.stdout, result.stderr), ('', ''))
        self.assertEqual(self.mailbox_files(), before)
        self.assertEqual(len(self.backups()), 1)

    def test_helper_failure_stops_setup_and_leaves_the_installed_document_untouched(self):
        installed = self.seed_published_document()
        installed.write_text(document(line_18='line 18 local'))
        before = installed.read_bytes()
        helper = self.app / 'scripts/merge_installed_doc.py'
        for exit_code in (1, 2, 126):
            with self.subTest(exit_code=exit_code):
                helper.write_text(
                    'import sys\nprint("Traceback (most recent call last):\\n  File \\"/srv/private/helper.py\\"\\n'
                    'fatal: bad object", file=sys.stderr)\nprint("fatal: raw stdout /srv/private")\n'
                    f'sys.exit({exit_code})\n')
                result = self.prepare()
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stderr, f'ERROR: Cannot update {DOC}.\n')
                self.assertEqual(result.stdout, '')
                self.assertEqual(installed.read_bytes(), before)
                self.assertEqual(self.leftover_temporaries(), [])
                self.assertFalse(self.backup_root.exists())

    def test_failing_git_text_never_reaches_the_user(self):
        self.install()
        (self.root / DOC).write_text('local text\n')
        fake_bin = self.tmp / 'bin'
        fake_bin.mkdir()
        (fake_bin / 'git').write_text(
            '#!/bin/sh\necho "fatal: not a git repository: /srv/private/app/.git" >&2\n'
            'echo "Traceback (most recent call last): RuntimeError" >&2\nexit 128\n')
        (fake_bin / 'git').chmod(0o755)
        result = self.install(PATH=f"{fake_bin}:{os.environ['PATH']}")
        [note] = result.stdout.splitlines()
        self.assertRegex(note, '^' + self.note_pattern(DOC) + '$')
        self.assertEqual(result.stderr, '')

    def test_failing_mktemp_or_mv_reports_only_the_fixed_message(self):
        self.install()
        installed = self.root / DOC
        installed.write_text('local text\n')
        before = installed.read_bytes()
        raw_errors = {
            'mktemp': 'mktemp: mkstemp failed on /srv/private/x: Permission denied',
            'mv': 'mv: rename /srv/private/a to /srv/private/b: Permission denied'}
        fake_bin = self.tmp / 'bin'
        fake_bin.mkdir()
        for command, raw in raw_errors.items():
            fake = fake_bin / command
            fake.write_text(
                '#!/bin/sh\n'
                'for argument in "$@"; do\n'
                '    case "$argument" in\n'
                f'        */{DOC}|*/{DOC.rpartition("/")[0]}/.team-setup.*)\n'
                f'            echo "{raw}" >&2\n'
                '            exit 1 ;;\n'
                '    esac\n'
                'done\n'
                f'PATH=${{PATH#{fake_bin}:}}\n'
                f'exec {command} "$@"\n')
            fake.chmod(0o755)
        for command in raw_errors:
            with self.subTest(command=command):
                for other in raw_errors:
                    (fake_bin / other).rename(fake_bin / f'{other}.off') if other != command else None
                try:
                    result = self.prepare(PATH=f"{fake_bin}:{os.environ['PATH']}")
                finally:
                    for other in raw_errors:
                        off = fake_bin / f'{other}.off'
                        if off.exists():
                            off.rename(fake_bin / other)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stderr, f'ERROR: Cannot update {DOC}.\n')
                self.assertEqual(installed.read_bytes(), before)
                self.assertEqual(self.leftover_temporaries(), [])

    def test_other_preserved_files_keep_their_local_edits(self):
        self.install()
        workspace = self.app / 'workspace'
        preserved = ['AGENTS.md', 'CLAUDE.md',
                     str(next((workspace / 'templates').glob('*.json')).relative_to(workspace)),
                     str(next((workspace / '.github/agents').glob('*.agent.md')).relative_to(workspace))]
        for relative in preserved:
            (self.root / relative).write_text(f'local {relative}\n')
        (self.root / 'README.md').write_text('local readme\n')
        result = self.install()
        for relative in preserved:
            self.assertEqual((self.root / relative).read_text(), f'local {relative}\n')
        self.assertEqual((self.root / 'README.md').read_text(), 'local readme\n')
        self.assertEqual((result.stdout, result.stderr), ('', ''))
        self.assertFalse(self.backup_root.exists())
