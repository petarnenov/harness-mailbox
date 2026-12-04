"""Behavioral tests for the role-restricted PreToolUse guard, run as the hook runs it."""
import json
import io
import runpy
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch


GUARD = Path(__file__).resolve().parents[1] / '.claude/hooks/path-guard.py'
SCRATCHPAD = '/tmp/claude-1000/session/scratchpad'


def run_guard(role, payload, host=None):
    argv = [str(GUARD), role] + ([f'--host={host}'] if host else [])
    raw = payload if isinstance(payload, str) else json.dumps(payload)
    result = subprocess.run([sys.executable, *argv], text=True, capture_output=True, timeout=20, input=raw)
    # Execute the identical entrypoint in-process so the integrated coverage
    # gate measures the guard, while still checking the real subprocess contract.
    output = io.StringIO()
    with patch.object(sys, 'argv', argv), patch.object(sys, 'stdin', io.StringIO(raw)), patch.object(sys, 'stdout', output):
        try:
            runpy.run_path(str(GUARD), run_name='__main__')
        except SystemExit as exc:
            if exc.code != 0:
                raise
    if result.stdout != output.getvalue():
        raise AssertionError('hook subprocess and instrumented execution differ')
    return result


def decide(role, tool_name, tool_input):
    result = run_guard(role, {'tool_name': tool_name, 'tool_input': tool_input})
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    if not result.stdout.strip():
        return 'allow'
    output = json.loads(result.stdout)['hookSpecificOutput']
    if output['permissionDecision'] != 'deny':
        raise AssertionError(result.stdout)
    return 'deny'


def shell(role, command):
    return decide(role, 'Bash', {'command': command})


def edit(role, path):
    return decide(role, 'Edit', {'file_path': path})


class ReadonlyRoleTests(unittest.TestCase):
    def test_protect_plain_read_only_git_is_allowed(self):
        for command in ('git diff', 'git diff HEAD~1 -- server.py', 'git log', 'git log -5 --oneline',
                        'git show 193e1c8', 'git status --short', 'git rev-parse HEAD', 'git ls-files tests',
                        'git show 193e1c8:server.py', 'git diff HEAD~1 --stat',
                        'git log --since=2.weeks -- tests/test_x.py', 'git diff HEAD^ -- static/app.js'):
            with self.subTest(command=command):
                self.assertEqual('allow', shell('readonly', command))

    def test_output_option_hidden_by_shell_quoting_or_expansion_is_denied(self):
        for command in ("git diff --outpu''t=server.py", 'git diff --out"put"=server.py',
                        'git diff --outp\\ut=server.py', 'git diff --outpu{t,t}=x', "git diff $'--outp\\x75t=x'"):
            with self.subTest(command=command):
                self.assertEqual('deny', shell('readonly', command))

    def test_quotes_and_globs_are_refused_in_a_read_only_git_command(self):
        for command in ("git log --pretty='%h'", 'git log *'):
            with self.subTest(command=command):
                self.assertEqual('deny', shell('readonly', command))

    def test_protect_other_commands_and_chains_are_denied(self):
        for command in ('ls', 'git commit -m x', 'git log; rm x', 'git log | cat', 'git log > out.txt',
                        'git log && git status'):
            with self.subTest(command=command):
                self.assertEqual('deny', shell('readonly', command))

    def test_second_command_after_a_newline_is_denied(self):
        self.assertEqual('deny', shell('readonly', 'git log\nrm -rf tests'))
        self.assertEqual('deny', shell('readonly', 'git status\nwhoami'))

    def test_command_substitution_is_denied(self):
        self.assertEqual('deny', shell('readonly', 'git log $(touch marker)'))
        self.assertEqual('deny', shell('readonly', 'git log `touch marker`'))

    def test_diff_output_option_is_denied(self):
        self.assertEqual('deny', shell('readonly', 'git diff --output=changes.patch'))

    def test_every_edit_tool_is_denied(self):
        for tool, key in (('Edit', 'file_path'), ('Write', 'file_path'), ('MultiEdit', 'file_path'),
                          ('NotebookEdit', 'notebook_path')):
            with self.subTest(tool=tool):
                self.assertEqual('deny', decide('readonly', tool, {key: 'tests/test_x.py'}))


class WriterShellTests(unittest.TestCase):
    RUNNERS = ('make test', 'make check', 'python3 -m unittest discover -s tests',
               'node --test tests/js/app.test.mjs', 'git diff', 'git status', 'git log -3',
               'cd workspace && python3 -m unittest -v')

    def test_protect_plain_runners_are_allowed(self):
        for role in ('code', 'test'):
            for command in self.RUNNERS:
                with self.subTest(role=role, command=command):
                    self.assertEqual('allow', shell(role, command))

    def test_protect_plain_shell_writes_are_denied(self):
        for role in ('code', 'test'):
            for command in ('touch tests/x.py', 'rm -rf build', 'echo x > server.py', 'sed -i s/a/b/ server.py'):
                with self.subTest(role=role, command=command):
                    self.assertEqual('deny', shell(role, command))

    def test_write_after_a_newline_is_denied_behind_a_runner(self):
        for role in ('code', 'test'):
            for command in ('make test\ntouch tests/x.py', 'python3 -m unittest\nrm -rf tests',
                            'git status\nsed -i s/a/b/ server.py'):
                with self.subTest(role=role, command=command):
                    self.assertEqual('deny', shell(role, command))

    def test_write_inside_command_substitution_is_denied_behind_a_runner(self):
        for role in ('code', 'test'):
            for command in ('make test $(touch tests/x.py)', 'make test `touch tests/x.py`',
                            'python3 -m unittest $(rm -rf tests)'):
                with self.subTest(role=role, command=command):
                    self.assertEqual('deny', shell(role, command))

    def test_write_inside_process_substitution_is_denied_behind_a_runner(self):
        for role in ('code', 'test'):
            for command in ('make test <(touch tests/x.py)', 'python3 -m unittest <(rm -rf server.py)',
                            'cd <(touch${IFS}tests/x.py) && make test',
                            'cd $(touch${IFS}tests/x.py) && make test',
                            'cd `touch${IFS}tests/x.py` && make test'):
                with self.subTest(role=role, command=command):
                    self.assertEqual('deny', shell(role, command))

    def test_protect_cd_prefix_with_a_plain_directory_argument_is_allowed(self):
        for role in ('code', 'test'):
            for command in ('cd tests && python3 -m unittest test_x.py',
                            'cd ../x && python3 -m pytest',
                            'cd /tmp/claude-x && python3 test_x.py'):
                with self.subTest(role=role, command=command):
                    self.assertEqual('allow', shell(role, command))

    def test_patch_is_a_shell_write(self):
        for role in ('code', 'test'):
            for command in ('patch -p1 change.diff', 'patch -p1 < change.diff', 'patch server.py change.diff'):
                with self.subTest(role=role, command=command):
                    self.assertEqual('deny', shell(role, command))


class ScratchpadCopyTests(unittest.TestCase):
    def test_protect_test_role_copies_test_files_into_the_scratchpad(self):
        for command in (f'cp tests/test_x.py {SCRATCHPAD}/test_x.py',
                        f'git worktree add {SCRATCHPAD}/base 193e1c8',
                        f'git worktree remove {SCRATCHPAD}/base'):
            with self.subTest(command=command):
                self.assertEqual('allow', shell('test', command))

    def test_protect_copy_of_production_file_is_denied_for_test_role(self):
        self.assertEqual('deny', shell('test', f'cp server.py {SCRATCHPAD}/server.py'))

    def test_protect_code_role_may_not_copy(self):
        self.assertEqual('deny', shell('code', f'cp tests/test_x.py {SCRATCHPAD}/test_x.py'))

    def test_second_command_after_a_newline_is_denied_after_a_scratchpad_copy(self):
        self.assertEqual('deny', shell('test', f'cp tests/test_x.py {SCRATCHPAD}/test_x.py\nrm -rf server'))


class EditPathTests(unittest.TestCase):
    def test_protect_code_role_edits_production_and_not_test_files(self):
        self.assertEqual('allow', edit('code', 'server.py'))
        self.assertEqual('deny', edit('code', 'tests/test_x.py'))

    def test_protect_test_role_edits_test_files_and_scratchpad_only(self):
        self.assertEqual('allow', edit('test', 'tests/test_x.py'))
        self.assertEqual('allow', edit('test', f'{SCRATCHPAD}/notes.py'))
        self.assertEqual('deny', edit('test', 'server.py'))

    def test_code_role_may_edit_a_production_path_written_through_the_tests_directory(self):
        self.assertEqual('allow', edit('code', 'tests/../server.py'))

    def test_test_role_may_not_edit_a_production_path_written_through_the_tests_directory(self):
        self.assertEqual('deny', edit('test', 'tests/../server.py'))
        self.assertEqual('deny', edit('test', 'tests/js/../../static/app.js'))




class CopilotRoleTests(unittest.TestCase):
    def decision(self, role, tool, args):
        result = run_guard(role, {'toolName': tool, 'toolArgs': args}, 'copilot')
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)['permissionDecision'] if result.stdout.strip() else 'allow'

    def test_project_hook_routes_only_the_runtime_delegated_role(self):
        for agent, expected in (('da-python-writer', 'allow'), ('da-python-test-writer', 'deny'),
                                ('da-python-reviewer', 'deny'), ('da-lesson-reviewer', 'deny'),
                                ('unknown', 'allow'), (None, 'allow')):
            payload = {'agentType': agent, 'toolName': 'edit', 'toolArgs': {'path': 'server.py'}}
            result = run_guard('auto', payload, 'copilot')
            with self.subTest(agent=agent):
                self.assertEqual(result.returncode, 0, result.stderr)
                actual = json.loads(result.stdout)['permissionDecision'] if result.stdout.strip() else 'allow'
                self.assertEqual(actual, expected)

    def test_codex_project_hook_uses_native_agent_type_and_patch_shape(self):
        for agent, role in (('da-python-writer', 'code'), ('da-python-test-writer', 'test'),
                            ('da-python-reviewer', 'readonly'), ('da-lesson-reviewer', 'readonly')):
            for path in ('server.py', 'tests/test_x.py'):
                patch = f"*** Begin Patch\n*** Update File: {path}\n@@\n-old\n+new\n*** End Patch\n"
                payload = {'agent_type': agent, 'tool_name': 'apply_patch', 'tool_input': {'command': patch}}
                result = run_guard('auto', payload, 'codex')
                with self.subTest(agent=agent, path=path):
                    self.assertEqual(result.returncode, 0, result.stderr)
                    actual = json.loads(result.stdout)['hookSpecificOutput']['permissionDecision'] if result.stdout.strip() else 'allow'
                    self.assertEqual(actual, edit(role, path))

    def test_native_edit_roles_match_claude(self):
        for tool in ('edit', 'create', 'str_replace_editor'):
            for role in ('code', 'test', 'readonly'):
                for path in ('server.py', 'tests/test_x.py'):
                    with self.subTest(tool=tool, role=role, path=path):
                        self.assertEqual(self.decision(role, tool, {'path': path}), edit(role, path))

    def test_native_shell_roles_match_claude(self):
        for role in ('code', 'test', 'readonly'):
            for command in ('git diff', 'make test', 'touch server.py'):
                with self.subTest(role=role, command=command):
                    self.assertEqual(self.decision(role, 'bash', {'command': command}), shell(role, command))

    def test_native_patch_checks_every_source_and_destination(self):
        for role in ('code', 'test', 'readonly'):
            for path in ('server.py', 'tests/test_x.py'):
                patch = f"*** Begin Patch\n*** Update File: {path}\n@@\n-old\n+new\n*** End Patch\n"
                with self.subTest(role=role, path=path):
                    self.assertEqual(self.decision(role, 'apply_patch', patch), edit(role, path))
            mixed = ("*** Begin Patch\n*** Update File: server.py\n*** Move to: tests/test_x.py\n"
                     "@@\n-old\n+new\n*** End Patch\n")
            self.assertEqual(self.decision(role, 'apply_patch', mixed), 'deny')

    def test_edit_without_single_file_path_is_denied(self):
        for role in ('code', 'test', 'readonly'):
            self.assertEqual(self.decision(role, 'edit', {}), 'deny')
            self.assertEqual(self.decision(role, 'apply_patch', {'patch': 'example'}), 'deny')

    def test_native_patch_add_delete_move_and_multiple_files(self):
        for role in ('code', 'test', 'readonly'):
            for operation in ('Add File', 'Delete File', 'Update File'):
                for file in ('server.py', 'tests/test_x.py'):
                    raw = f"*** Begin Patch\n*** {operation}: {file}\n*** End Patch\n"
                    self.assertEqual(self.decision(role, 'apply_patch', raw), edit(role, file))
            for src, dst in (('server.py', 'tests/test_x.py'), ('tests/test_x.py', 'server.py')):
                raw = f"*** Begin Patch\n*** Update File: {src}\n*** Move to: {dst}\n*** End Patch\n"
                self.assertEqual(self.decision(role, 'apply_patch', raw), 'deny')
            raw = "*** Begin Patch\n*** Add File: server.py\n*** Delete File: tests/test_x.py\n*** End Patch\n"
            self.assertEqual(self.decision(role, 'apply_patch', raw), 'deny')
        self.assertEqual(self.decision('code', 'apply_patch', '*** Begin Patch\n*** Unknown: server.py\n*** End Patch'), 'deny')
        self.assertEqual(self.decision('code', 'apply_patch', '*** Begin Patch\n*** End Patch'), 'deny')

    def test_malformed_native_payloads_deny_in_both_host_shapes(self):
        for host, identity_key, tool_key, arg_key in (
                ('copilot', 'agentType', 'toolName', 'toolArgs'),
                ('codex', 'agent_type', 'tool_name', 'tool_input')):
            delegated = {identity_key: 'da-python-writer', tool_key: 'Bash'}
            for payload in ('{broken', [], {identity_key: []}, {**delegated, tool_key: []},
                            {**delegated, arg_key: '{broken'}, {**delegated, arg_key: []},
                            {**delegated, arg_key: {'command': None}}, {**delegated, tool_key: 'Edit', arg_key: {}}):
                with self.subTest(host=host, payload=payload):
                    result = run_guard('auto', payload, host)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    out = json.loads(result.stdout)
                    decision = out if host == 'copilot' else out['hookSpecificOutput']
                    self.assertEqual(decision['permissionDecision'], 'deny')
            root_result = run_guard('auto', {tool_key: 'Bash', arg_key: {'command': 'touch marker'}}, host)
            self.assertEqual(root_result.stdout, '')



if __name__ == '__main__':
    unittest.main()