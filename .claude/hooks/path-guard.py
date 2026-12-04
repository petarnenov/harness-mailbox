#!/usr/bin/env python3
"""PreToolUse guard for role-restricted subagents.

Usage: path-guard.py <role>   role in {code, test, readonly}
  code     : may edit only non-test source files
  test     : may edit only test files and the session scratchpad
  readonly : may not edit anything; shell is limited to read-only git
Bash commands that mutate files outside the build are denied for every role,
so the file-edit rules cannot be bypassed through the shell. The test role may
copy test files into a scratchpad worktree for red-at-base checks and run the
python and node test suites or the `make` verification targets; the scratchpad is Claude Code's per-user `/tmp/claude-*` root.
"""
import json
import posixpath
import re
import shlex
import sys

TEST_PATH = re.compile(r"((^|/)tests/|\.test\.[cm]?js$|_test\.py$|(^|/)test_[^/]+\.py$)")
SCRATCHPAD_PATH = re.compile(r"^/tmp/claude-")
SHELL_WRITE = re.compile(
    r"(sed\s+(-[a-zA-Z]*i|--in-place)|\btee\b|\bcp\b|\bmv\b|\brm\b|\btouch\b|\bmkdir\b|\bln\b|\bchmod\b|"
    r"\bdd\b|\bpatch\b|perl\s+-[a-zA-Z]*i|\bpython3?\b|\bnode\s+-e|"
    r"git\s+(checkout|reset|restore|commit|stash|apply|add|rm|mv|clean|switch|merge|rebase|cherry-pick|push|worktree)|"
    r"(^|[^0-9&>])>{1,2}\s*(?!/dev/null|&))"
)
CD_COMMAND = r"\s*cd\s+[^\s;|&<>$`]+\s*&&\s*"
CD_PREFIX = r"^(" + CD_COMMAND + r")?\s*"
MAKE_RUNNER = r"make\s+(?:test|lint|check|coverage|doctor|status|health)"
BUILD_RUNNER = re.compile(CD_PREFIX + r"(" + MAKE_RUNNER + r"|node\s+--(?:test|check)|sh\s+-n|git\s+(diff|log|show|status|rev-parse|ls-files))\b")
PYTHON_TEST_RUNNER = re.compile(CD_PREFIX + r"python3?\s+(-m\s+(pytest|unittest)\b|test_[^\s/]+\.py\b)")
READONLY_GIT = re.compile(
    r"[ \t]*git[ \t]+(diff|log|show|status|rev-parse|ls-files)(?![A-Za-z0-9_-])(?!.*--output)[A-Za-z0-9_ \t./:=@~^,+%-]*")
SCRATCHPAD_COPY = re.compile(r"^\s*(cp\b|git\s+worktree\s+(add|remove|prune)\b)")
CHAINED = re.compile(r"[;|]|&&.*&&")
ANY_CHAIN = re.compile(r"[;|&<>`\n]|\$\(")


def deny(reason):
    decision = {"permissionDecision": "deny", "permissionDecisionReason": reason}
    if "--host=copilot" not in sys.argv:
        decision = {"hookSpecificOutput": {"hookEventName": "PreToolUse", **decision}}
    print(json.dumps(decision))
    sys.exit(0)


def is_test_path(path):
    return bool(TEST_PATH.search(path))


def is_scratchpad_path(path):
    return bool(SCRATCHPAD_PATH.match(path))


def body_after_cd(cmd):
    return re.sub(r"^" + CD_COMMAND, "", cmd)


def is_plain_runner(cmd):
    runner = BUILD_RUNNER.match(cmd) or PYTHON_TEST_RUNNER.match(cmd)
    return bool(runner) and not ANY_CHAIN.search(body_after_cd(cmd))


# `cp`/`git worktree` whose every path argument is a test file or lives in the scratchpad.
def is_scratchpad_copy(cmd):
    if not SCRATCHPAD_COPY.match(cmd) or ANY_CHAIN.search(cmd):
        return False
    try:
        words = shlex.split(cmd)
    except ValueError:
        return False
    paths = [w for w in words[1:] if not w.startswith("-") and ("/" in w or "." in w)]
    return bool(paths) and all(is_test_path(p) or is_scratchpad_path(p) for p in paths)


def guard_edit(role, written_path):
    if role == "readonly":
        deny("read-only reviewer: file edits are not allowed")
    path = posixpath.normpath(written_path)
    if role == "code" and is_test_path(path):
        deny("code writer may not touch test files: " + path)
    if role == "test" and not (is_test_path(path) or is_scratchpad_path(path)):
        deny("test writer may touch only test files or the scratchpad: " + path)


def guard_shell(role, cmd):
    if role == "readonly":
        if not READONLY_GIT.fullmatch(cmd):
            deny("read-only reviewer: only read-only git (diff|log|show|status|rev-parse|ls-files) is allowed")
        return
    if not SHELL_WRITE.search(cmd):
        return
    if is_plain_runner(cmd):
        return
    if role == "test" and is_scratchpad_copy(cmd):
        return
    deny("shell commands that write files are not allowed; use Edit/Write: " + cmd[:200])


ROLE_BY_AGENT = {"da-python-writer": "code", "da-python-test-writer": "test",
                 "da-python-reviewer": "readonly", "da-lesson-reviewer": "readonly"}
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")


def guard_patch(role, args):
    # Copilot sends raw text; Codex sends tool_input.command.
    if isinstance(args, dict):
        args = args.get("patch", args.get("command", ""))
    if not isinstance(args, str):
        deny("unrecognized patch payload")
    lines = args.splitlines()
    if not lines or lines[0] != "*** Begin Patch" or lines[-1] != "*** End Patch":
        deny("unrecognized patch payload")
    paths = []
    for line in lines[1:-1]:
        match = re.fullmatch(r"\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)", line)
        if match:
            paths.append(match.group(1))
        elif line.startswith("*** ") and line != "*** End of File":
            deny("unrecognized patch operation")
    if not paths:
        deny("patch has no recognized file paths")
    for written_path in paths:
        guard_edit(role, written_path)


def main():
    role = sys.argv[1]
    copilot = "--host=copilot" in sys.argv
    try:
        event = json.load(sys.stdin)
    except (ValueError, RecursionError):
        deny("invalid path guard event")
    if not isinstance(event, dict):
        deny("invalid path guard event")
    if role == "auto":
        # Native project hooks supply delegated role identity. Root calls have no role.
        identity = event.get("agentType" if copilot else "agent_type")
        if identity is not None and not isinstance(identity, str):
            deny("invalid delegated agent identity")
        role = ROLE_BY_AGENT.get(identity)
        if role is None:
            return
    tool = event.get("tool_name", event.get("toolName", ""))
    if not isinstance(tool, str):
        deny("invalid path guard tool")
    args = event.get("tool_input", event.get("toolArgs", {}))
    if tool == "apply_patch":
        guard_patch(role, args)
        return
    if copilot:
        tool = {"bash": "Bash", "powershell": "Bash", "create": "Write",
                "edit": "Edit", "str_replace_editor": "Edit"}.get(tool, tool)
    if tool not in (*EDIT_TOOLS, "Bash"):
        return
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except (ValueError, RecursionError):
            deny("invalid path guard tool arguments")
    if not isinstance(args, dict):
        deny("invalid path guard tool arguments")
    if tool in EDIT_TOOLS:
        written_path = args.get("file_path") or args.get("notebook_path") or (args.get("path") if copilot else None)
        if not isinstance(written_path, str) or not written_path:
            deny("file edit has no recognized path; use a single-file edit tool")
        guard_edit(role, written_path)
    elif tool == "Bash":
        command = args.get("command")
        if not isinstance(command, str) or not command:
            deny("invalid shell command")
        guard_shell(role, command)


if __name__ == "__main__":
    main()
