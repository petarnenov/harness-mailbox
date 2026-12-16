#!/usr/bin/env python3
"""Verify the native session tied to a reserved orchestrator pane."""
import json
import os
import re
import stat
import subprocess
import sys
import time
from pathlib import Path

import codex_wake
import team_control


def read_private(path, *, allow_readable=False):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as source:
        info = os.fstat(source.fileno())
        forbidden = 0o022 if allow_readable else 0o077
        if not (stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                and info.st_mode & forbidden == 0 and 0 < info.st_size <= 4096):
            raise ValueError
        data = source.read(4097)
        if len(data) > 4096:
            raise ValueError
        return data


def codex_identity(root, pane_pid, *, source=False, expected=None):
    directory = codex_wake.runtime_directory(root)
    if expected is not None and not codex_wake.is_uuid(expected):
        return None
    if not codex_wake.private_entry(directory, stat.S_ISDIR):
        return None
    deadline = time.monotonic() + codex_wake.TIMEOUT
    candidates = []
    cwd = str(root)
    for folder in directory.iterdir():
        try:
            if not codex_wake.private_entry(folder, stat.S_ISDIR):
                continue
            endpoint = codex_wake.bound_socket(folder, "orchestrator", cwd)
            if endpoint is None or not socket_owned_by_pane(folder, endpoint, pane_pid, source):
                continue
            with codex_wake.connect(endpoint, deadline) as client:
                loaded = client.call("thread/loaded/list", {}).get("data")
                if not isinstance(loaded, list):
                    return None
                candidates.extend(
                    thread for thread in loaded if codex_wake.is_uuid(thread)
                    and (expected is None or thread == expected)
                    and codex_wake.main_status(client, thread, cwd) in ("idle", "active")
                )
        except FileNotFoundError:
            continue
    return candidates[0] if len(candidates) == 1 else None


def socket_owned_by_pane(folder, endpoint, pane_pid, source):
    try:
        return read_private(folder / "pane.pid") == str(pane_pid).encode("ascii")
    except FileNotFoundError:
        if not source:
            return False
    children = subprocess.run(["ps", "-A", "-o", "pid=", "-o", "ppid="], check=True,
                              capture_output=True, text=True, timeout=3).stdout.splitlines()
    return any(str(endpoint) in open_paths(int(pid), "-U")
               for pid, parent in (line.split() for line in children) if int(parent) == pane_pid)


def open_paths(pid, *options):
    completed = subprocess.run(["lsof", "-a", "-p", str(pid), "-Fn", *options],
                               capture_output=True, text=True, timeout=3)
    if completed.returncode != 0:
        return set()
    return {line[1:] for line in completed.stdout.splitlines() if line.startswith("n")}


def copilot_source_id(root, pid):
    profile = Path(os.environ.get("COPILOT_HOME") or Path.home() / ".copilot").resolve()
    table = team_control.read_process_table()
    children = team_control.descendants(table, {pid})
    children -= team_control.descendants(table, {os.getpid()}) - {pid}
    candidates = set()
    deadline = time.monotonic() + 5
    for process_id in sorted(children):
        if time.monotonic() >= deadline:
            return None
        process = table[process_id]
        if process.uid != os.getuid() or process.zombie:
            continue
        paths = open_paths(process_id)
        if str(root) not in paths:
            continue
        candidates.update(path.parent.name for path in map(Path, paths)
                          if path.parent.parent == profile / "session-state"
                          and path.name in ("session.db", "events.jsonl") and codex_wake.is_uuid(path.parent.name))
    return candidates.pop() if len(candidates) == 1 else None


def source_id(root, harness, pane_pid, pane=None):
    """Corroborate a legacy pane using the occupied provider's own session state."""
    try:
        root = Path(root).resolve(strict=True)
        pid = int(pane_pid)
        if pid <= 0:
            return None
        os.kill(pid, 0)
        if harness == "claude":
            profile = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
            record = json.loads(read_private(profile / "sessions" / (str(pid) + ".json"),
                                             allow_readable=True))
            tmux = record.get("tmux")
            pane_match = re.search(r":(?:@[0-9]+\.)?(%[0-9]+)$", tmux) if isinstance(tmux, str) else None
            if (record.get("pid") == pid and record.get("cwd") == str(root)
                    and record.get("kind") == "interactive"
                    and pane_match and pane_match[1] == pane
                    and codex_wake.is_uuid(record.get("sessionId"))):
                return record["sessionId"]
        elif harness == "codex":
            return codex_identity(root, pid, source=True)
        elif harness == "copilot":
            return copilot_source_id(root, pid)
    except (OSError, ValueError, TypeError, RecursionError, subprocess.SubprocessError, codex_wake.AppServerError):
        return None
    return None


def native_id(root, harness, pane_pid, expected_claude_id=None, proof_path=None, *, expected_codex_id=None):
    try:
        root = Path(root).resolve(strict=True)
        os.kill(int(pane_pid), 0)
        if harness == "codex":
            return codex_identity(root, pane_pid, expected=expected_codex_id)
        if harness not in ("claude", "copilot") or proof_path is None:
            return None
        proof = json.loads(read_private(proof_path))
        if (proof["cwd"] != str(root) or proof["pane_pid"] != str(pane_pid)
                or not codex_wake.is_uuid(proof["session_id"])):
            return None
        if harness == "claude" and proof["session_id"] != expected_claude_id:
            return None
        return proof["session_id"]
    except (OSError, ValueError, TypeError, KeyError, RecursionError, codex_wake.AppServerError):
        return None


def claude_hook(environ, source):
    proof = environ.get("HARNESS_MAILBOX_TRANSITION_PROOF")
    if not proof:
        return
    data = json.loads(source.read(32769))
    session_id, cwd = data["session_id"], data["cwd"]
    pane_pid = environ["HARNESS_MAILBOX_TRANSITION_PID"]
    if (data.get("hook_event_name") != "SessionStart" or not codex_wake.is_uuid(session_id)
            or cwd != environ["HARNESS_MAILBOX_ROOT"] or not pane_pid.isdecimal()):
        raise ValueError
    temporary = Path(proof).with_name("." + Path(proof).name + ".claude")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as target:
            json.dump({"session_id": session_id, "cwd": cwd, "pane_pid": pane_pid}, target)
            target.flush()
            os.fsync(target.fileno())
        os.link(temporary, proof)
    finally:
        temporary.unlink()


if __name__ == "__main__":
    try:
        claude_hook(os.environ, sys.stdin)
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        sys.exit("Could not verify the replacement Claude Code session.")
