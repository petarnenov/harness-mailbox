"""Tests for the host-run installed-document merge helper."""
import contextlib
import io
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "scripts")
sys.path.insert(0, os.path.abspath(SCRIPTS_DIR))

import merge_installed_doc as helper  # noqa: E402

REAL_GIT = shutil.which("git")
TEMPLATE = "docs/AGENTS.md"
PATHSPEC = "workspace/docs/AGENTS.md"
RAW_GIT_TEXT = (
    "fatal: detected dubious ownership in repository at '/home/x'\n"
    "Traceback (most recent call last):\n"
    '  File "/home/x/git.py", line 1, in <module>\n'
    "RuntimeError: boom\n"
)


def document(**replacements):
    """Return a ten-line document with the given line numbers replaced."""
    lines = ["line %d" % number for number in range(1, 11)]
    for key, text in replacements.items():
        lines[int(key[1:]) - 1] = text
    return ("\n".join(lines) + "\n").encode()


@unittest.skipIf(REAL_GIT is None, "git is required for the merge fixtures")
class MergeInstalledDocTests(unittest.TestCase):
    def setUp(self):
        workdir = tempfile.TemporaryDirectory()
        self.addCleanup(workdir.cleanup)
        self.root = os.path.realpath(workdir.name)
        self.app = os.path.join(self.root, "app")
        self.installed = os.path.join(self.root, "installed.md")
        self.output = os.path.join(self.root, "out.md")
        self.fake_bin = os.path.join(self.root, "bin")
        self.scratch = os.path.join(self.root, "scratch")
        os.makedirs(self.app)
        os.makedirs(self.scratch)
        env = {
            "HOME": self.root,
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "safe.directory",
            "GIT_CONFIG_VALUE_0": "*",
            "GIT_CEILING_DIRECTORIES": self.root,
            "GIT_AUTHOR_NAME": "Fixture",
            "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
            "GIT_COMMITTER_NAME": "Fixture",
            "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
        }
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        tempdir_patch = mock.patch.object(tempfile, "tempdir", self.scratch)
        tempdir_patch.start()
        self.addCleanup(tempdir_patch.stop)
        self.addCleanup(self.assert_no_leftover_temp_dirs)

    def assert_no_leftover_temp_dirs(self):
        self.assertEqual(os.listdir(self.scratch), [])

    # fixtures

    def git(self, *args):
        subprocess.run(
            [REAL_GIT, "-C", self.app] + list(args),
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )

    def init_repo(self):
        self.git("init", "-q")

    def write_template(self, content):
        path = os.path.join(self.app, PATHSPEC)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(content)

    def commit_template(self, content):
        self.write_template(content)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "publish")

    def write_installed(self, content):
        with open(self.installed, "wb") as handle:
            handle.write(content)

    def read(self, path):
        with open(path, "rb") as handle:
            return handle.read()

    def install_fake_git(self, body):
        os.makedirs(self.fake_bin, exist_ok=True)
        script = os.path.join(self.fake_bin, "git")
        with open(script, "w") as handle:
            handle.write("#!/bin/sh\n" + body)
        os.chmod(script, os.stat(script).st_mode | stat.S_IXUSR)
        os.environ["PATH"] = self.fake_bin + os.pathsep + os.environ["PATH"]

    def delegate_unless(self, condition_shell, reaction):
        self.install_fake_git(
            "%s\nexec %s \"$@\"\n" % (
                'if %s; then\n%s\nfi' % (condition_shell, reaction), REAL_GIT)
        )

    def run_helper(self, template=TEMPLATE, argv=None):
        if argv is None:
            argv = ["--app", self.app, "--template", template,
                    "--installed", self.installed, "--output", self.output]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = helper.main(argv)
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(err.getvalue(), "")
        return code

    def assert_template_installed(self, template, installed, expected_code=3):
        self.assertEqual(self.run_helper(), expected_code)
        self.assertEqual(self.read(self.output), template)
        self.assertEqual(self.read(self.installed), installed)

    # merge outcomes

    def test_exact_historical_match_installs_template(self):
        self.init_repo()
        old = document()
        new = document(l10="line ten, published")
        self.commit_template(old)
        self.commit_template(new)
        self.write_installed(old)
        self.assertEqual(self.run_helper(), 0)
        self.assertEqual(self.read(self.output), new)
        self.assertEqual(self.read(self.installed), old)

    def test_nonconflicting_local_edit_kept(self):
        self.init_repo()
        self.commit_template(document())
        new = document(l10="line ten, published")
        self.commit_template(new)
        local = document(l1="line one, local")
        self.write_installed(local)
        self.assertEqual(self.run_helper(), 0)
        self.assertEqual(
            self.read(self.output),
            document(l1="line one, local", l10="line ten, published"),
        )
        self.assertEqual(self.read(self.installed), local)

    def test_conflicting_hunk_takes_template_and_exits_3(self):
        self.init_repo()
        self.commit_template(document())
        self.commit_template(document(l5="line five, published", l10="line ten, published"))
        local = document(l1="line one, local", l5="line five, local")
        self.write_installed(local)
        self.assertEqual(self.run_helper(), 3)
        merged = self.read(self.output)
        self.assertEqual(
            merged,
            document(l1="line one, local", l5="line five, published", l10="line ten, published"),
        )
        for marker in (b"<<<<<<<", b"=======", b">>>>>>>"):
            self.assertNotIn(marker, merged)
        self.assertEqual(self.read(self.installed), local)

    def test_fewest_lines_base_chosen_without_exact_match(self):
        self.init_repo()
        self.commit_template(document())
        self.commit_template(document(l10="line ten, published"))
        self.commit_template(document(l10="line ten, published", l9="line nine, published"))
        self.write_installed(document(l1="line one, local"))
        self.assertEqual(self.run_helper(), 0)
        self.assertEqual(
            self.read(self.output),
            document(l1="line one, local", l9="line nine, published", l10="line ten, published"),
        )

    def test_fewest_lines_base_prefers_closest_over_newest(self):
        newest, oldest = document(l1="a", l2="b", l3="c"), document()
        installed = document(l1="local")
        self.assertEqual(helper.choose_base([newest, oldest], installed), oldest)

    def test_distance_tie_keeps_newest_version(self):
        newest, older = document(l1="x"), document(l1="y")
        installed = document(l1="z")
        self.assertEqual(helper.choose_base([newest, older], installed), newest)

    def test_no_versions_gives_no_base(self):
        self.assertIsNone(helper.choose_base([], document()))

    def test_exact_match_beats_closer_newer_version(self):
        older = document()
        newer = document(l1="x")
        self.assertEqual(helper.choose_base([newer, older], older), older)

    def test_differing_lines_counts_added_and_removed_lines(self):
        self.assertEqual(helper.differing_lines(document(), document()), 0)
        self.assertEqual(helper.differing_lines(document(), document(l3="changed")), 2)

    def test_published_versions_are_distinct_newest_first_and_skip_deletions(self):
        self.init_repo()
        first, second = document(), document(l2="two")
        self.commit_template(first)
        self.commit_template(second)
        self.git("rm", "-q", PATHSPEC)
        self.git("commit", "-q", "-m", "remove")
        self.commit_template(first)
        self.assertEqual(helper.published_versions(self.app, PATHSPEC), [first, second])

    # history search

    def test_search_limited_to_200_commits(self):
        log_file = os.path.join(self.root, "calls.log")
        self.install_fake_git("printf '%s ' \"$@\" >> " + log_file + "\necho >> " + log_file + "\n")
        self.write_template(document())
        self.write_installed(document(l1="local"))
        self.assertEqual(self.run_helper(), 3)
        first_call = self.read(log_file).decode().splitlines()[0].split()
        self.assertEqual(
            first_call,
            ["-C", self.app, "log", "--format=%H", "-n", "200", "--", PATHSPEC],
        )

    # no usable base

    def test_no_usable_base_exits_3_with_template(self):
        template = document(l10="line ten, published")
        local = document(l1="line one, local")
        empty_path = os.path.join(self.root, "empty-path")
        os.makedirs(empty_path)

        def no_git():
            self.write_template(template)
            os.environ["PATH"] = empty_path

        def not_a_checkout():
            self.write_template(template)

        def unborn_repository():
            self.init_repo()
            self.write_template(template)

        def file_never_published():
            self.init_repo()
            self.write_template(template)
            other = os.path.join(self.app, "README.md")
            with open(other, "w") as handle:
                handle.write("x\n")
            self.git("add", "README.md")
            self.git("commit", "-q", "-m", "other")

        for name, prepare in (
            ("no_git", no_git),
            ("not_a_checkout", not_a_checkout),
            ("no_history", unborn_repository),
            ("file_never_published", file_never_published),
        ):
            with self.subTest(name):
                shutil.rmtree(self.app, ignore_errors=True)
                os.makedirs(self.app)
                path = os.environ["PATH"]
                try:
                    prepare()
                    self.write_installed(local)
                    self.assert_template_installed(template, local)
                finally:
                    os.environ["PATH"] = path

    def test_git_failure_text_never_printed(self):
        template = document(l10="line ten, published")
        local = document(l1="line one, local")
        raw = "printf %s '" + RAW_GIT_TEXT.replace("'", "'\\''") + "'"
        bodies = {
            "everything_fails": raw + " >&2\n" + raw + "\nexit 128\n",
            "merge_file_fails": (
                'if [ "$1" = merge-file ]; then\n' + raw + " >&2\n" + raw
                + "\nexit 129\nfi\nexec " + REAL_GIT + ' "$@"\n'
            ),
        }
        self.init_repo()
        self.commit_template(document())
        self.commit_template(template)
        self.write_installed(local)
        path = os.environ["PATH"]
        for name, body in bodies.items():
            with self.subTest(name):
                os.environ["PATH"] = path
                self.install_fake_git(body)
                self.assert_template_installed(template, local)

    def prepare_conflict(self):
        self.init_repo()
        self.commit_template(document())
        template = document(l5="line five, published", l10="line ten, published")
        self.commit_template(template)
        local = document(l5="line five, local")
        self.write_installed(local)
        return template, local

    def test_merge_file_status_128_or_more_exits_3_with_template(self):
        template, local = self.prepare_conflict()
        self.delegate_unless('[ "$1" = merge-file ]', "echo raw >&2; exit 129")
        self.assert_template_installed(template, local)

    def test_merge_file_killed_by_signal_exits_3_with_template(self):
        template, local = self.prepare_conflict()
        self.delegate_unless('[ "$1" = merge-file ]', "kill -9 $$")
        self.assert_template_installed(template, local)

    def test_failed_theirs_resolution_exits_3_with_template(self):
        template, local = self.prepare_conflict()
        self.delegate_unless(
            'case " $* " in *" --theirs "*) true;; *) false;; esac', "echo raw >&2; exit 129")
        self.assert_template_installed(template, local)

    def test_unrunnable_git_exits_3_with_template(self):
        template, local = self.prepare_conflict()
        for error in (OSError("raw os text"), subprocess.TimeoutExpired("git", 60)):
            with self.subTest(type(error).__name__):
                with mock.patch.object(helper.subprocess, "run", side_effect=error):
                    self.assert_template_installed(template, local)

    def test_merge_file_without_git_returns_none(self):
        os.environ["PATH"] = os.path.join(self.root, "empty-path")
        self.assertIsNone(helper.merge_file(b"a\n", b"a\n", b"a\n"))

    def test_merge_file_unrunnable_git_returns_none(self):
        for error in (OSError("raw os text"), subprocess.TimeoutExpired("git", 60)):
            with self.subTest(type(error).__name__):
                with mock.patch.object(helper.subprocess, "run", side_effect=error):
                    self.assertIsNone(helper.merge_file(b"a\n", b"a\n", b"a\n"))

    # failures

    def test_failure_exits_1_without_writing_output(self):
        self.init_repo()
        self.commit_template(document())
        self.write_installed(document())
        missing = os.path.join(self.root, "missing.md")
        cases = {
            "missing_template": dict(template="docs/absent.md"),
            "missing_installed": dict(argv=[
                "--app", self.app, "--template", TEMPLATE,
                "--installed", missing, "--output", self.output]),
            "no_arguments": dict(argv=[]),
            "unknown_option": dict(argv=[
                "--app", self.app, "--template", TEMPLATE,
                "--installed", self.installed, "--target", self.output]),
            "duplicate_option": dict(argv=[
                "--app", self.app, "--app", self.app,
                "--installed", self.installed, "--output", self.output]),
            "empty_value": dict(argv=[
                "--app", self.app, "--template", "",
                "--installed", self.installed, "--output", self.output]),
            "odd_argument_count": dict(argv=[
                "--app", self.app, "--template", TEMPLATE,
                "--installed", self.installed, "--output"]),
            "absolute_template": dict(template="/etc/passwd"),
            "parent_escaping_template": dict(template="../README.md"),
            "embedded_parent_template": dict(template="docs/../../x"),
            "empty_segment_template": dict(template="docs//AGENTS.md"),
            "dot_segment_template": dict(template="./docs/AGENTS.md"),
            "unwritable_output": dict(argv=[
                "--app", self.app, "--template", TEMPLATE,
                "--installed", self.installed,
                "--output", os.path.join(self.root, "no-dir", "out.md")]),
        }
        for name, kwargs in cases.items():
            with self.subTest(name):
                self.assertEqual(self.run_helper(**kwargs), 1)
                self.assertFalse(os.path.exists(self.output))
                self.assertEqual(self.read(self.installed), document())

    def test_default_arguments_come_from_sys_argv(self):
        with mock.patch.object(sys, "argv", ["merge_installed_doc.py"]):
            self.assertEqual(helper.main(), 1)

    def test_runtime_error_maps_to_exit_1(self):
        self.write_installed(document())
        with mock.patch.object(helper, "merge_installed_doc", side_effect=RuntimeError("raw")):
            self.assertEqual(self.run_helper(), 1)
        self.assertFalse(os.path.exists(self.output))


if __name__ == "__main__":
    unittest.main()
