#!/usr/bin/env python3
"""Stop the whole mailbox team from the orchestrator's prompt, detached from the panes it closes."""
import fcntl
import json
import os
from pathlib import Path
import resource
import select
import signal
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import team_control  # noqa: E402

ORCHESTRATOR_ONLY = "Run /mailbox-team-stop from this team's orchestrator."
NO_TEAM = "No team started by the team launcher is running in this mailbox."
RECONNECT_ONLY = "This team only supports reconnecting. Use a participant's terminal to stop it."
TEAM_CHANGED = "The team changed. Refresh the participant list."
SESSION_RELEASE_CHANGED = "The team changed while releasing its tmux session name. Check the open sessions."
STOP_FAILED = "The team could not be stopped. Refresh the participant list."
NOT_STARTED = "The team stop could not be started."
CONTINUES = "The team stop continues in the background."
STOPPED = "The team was stopped."
BACKGROUND_UNCONFIRMED = "A background process did not confirm its stop."
RESULT_OK = "ok"
RESULT_OK_UNCONFIRMED = "ok-background-unconfirmed"
RESULT_TIMEOUT = 20.0
REPARENT_TIMEOUT = 5.0
BACKGROUND_TIMEOUT = 30
RESULT_LIMIT = 512
MIN_PIPE_FD = 10
BACKGROUND_SCRIPTS = ("status_round_runner.py", "watch_factory.py", "arguslog_hook.py")
SCRIPTS_DIRECTORY = (".agents", "skills", "mailbox-orchestrator", "scripts")
WATCHER_WINDOW = "watcher"
STOPPER_REFUSALS = frozenset({
    TEAM_CHANGED, RECONNECT_ONLY, STOP_FAILED, NOT_STARTED, SESSION_RELEASE_CHANGED,
    team_control.PROCESS_FAILURE, team_control.PROCESSES_UNCHECKED,
    team_control.CHANGED_DURING_SHUTDOWN, team_control.SHUTDOWN_UNFINISHED,
    team_control.TRANSITION_HELD,
})


def check_invocation(root, environ):
    """The refusal text unless this process runs in this mailbox's orchestrator pane."""
    if environ.get("HARNESS_MAILBOX_ROUTE") != "orchestrator":
        return ORCHESTRATOR_ONLY
    try:
        declared = Path(environ.get("HARNESS_MAILBOX_ROOT", "")).resolve()
    except (OSError, RuntimeError, ValueError):
        return ORCHESTRATOR_ONLY
    return None if environ.get("HARNESS_MAILBOX_ROOT") and declared == root else ORCHESTRATOR_ONLY


def check_team(team):
    """The refusal text when there is no team or it cannot be stopped from here."""
    if not team:
        return NO_TEAM
    if not team["can_stop"]:
        return RECONNECT_ONLY
    return None


def announcement(team):
    workers = sorted(role for role in team["panes"] if role != "orchestrator")
    watcher_panes = {pane for pane in team["agents"] if team["agent_windows"].get(pane) == WATCHER_WINDOW}
    names = [WATCHER_WINDOW] if watcher_panes else []
    names.extend(workers)
    other_agents = len(team["agents"]) - len(watcher_panes)
    if other_agents:
        names.append("%d added agent pane(s)" % other_agents)
    names.append("orchestrator")
    return "Stopping the team: %s. This session ends now." % ", ".join(names)


def serialize_snapshot(team):
    return json.dumps(team_control.verified_snapshot(team), sort_keys=True)


def background_commands(root):
    scripts = Path(root).joinpath(*SCRIPTS_DIRECTORY)
    return [[sys.executable, str(scripts / name), "--root", str(root), "stop"] for name in BACKGROUND_SCRIPTS]


def run_background_stops(root, run=subprocess.run):
    """Stop the background processes; True when all confirmed. Their output is never relayed."""
    confirmed = True
    for command in background_commands(root):
        try:
            result = run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=BACKGROUND_TIMEOUT)
            confirmed = confirmed and result.returncode == 0
        except (OSError, subprocess.SubprocessError):
            confirmed = False
    return confirmed


def plan_refusal(announced, current):
    """The refusal text unless the live team is still exactly the announced one and can be stopped."""
    if not current or serialize_snapshot(current) != announced:
        return TEAM_CHANGED
    return check_team(current)


def run_stopper(root, announced, managed=None, stop=None, background=None):
    """Re-verify the team, stop the background processes, then the panes; return the result line."""
    managed = managed or team_control.managed_team
    background = background or run_background_stops
    try:
        current = managed(root)
        refusal = plan_refusal(announced, current)
        if refusal:
            return refusal
        confirmed = True

        def stop_background():
            nonlocal confirmed
            confirmed = background(root)

        if stop is None:
            team_control.stop_managed(root, current, before_stop=stop_background)
        else:
            stop_background()
            stop(root, current)
        return RESULT_OK if confirmed else RESULT_OK_UNCONFIRMED
    except ValueError as refusal:
        return str(refusal) if str(refusal) in STOPPER_REFUSALS else STOP_FAILED
    except Exception:
        return STOP_FAILED


def caller_message(line):
    """The text and exit code the caller shows for the stopper's result line."""
    if line == RESULT_OK:
        return STOPPED, 0
    if line == RESULT_OK_UNCONFIRMED:
        return STOPPED + " " + BACKGROUND_UNCONFIRMED, 0
    return (line if line in STOPPER_REFUSALS else STOP_FAILED), 1


def wait_until_reparented(intermediate_pid, getppid=os.getppid, sleep=time.sleep, limit=REPARENT_TIMEOUT):
    deadline = time.monotonic() + limit
    while getppid() == intermediate_pid:
        if time.monotonic() > deadline:
            return False
        sleep(0.01)
    return True


def read_all(fd):
    chunks = []
    while True:
        chunk = os.read(fd, 65536)
        if not chunk:
            return b"".join(chunks).decode("utf-8", "replace")
        chunks.append(chunk)


def write_result(fd, line):
    try:
        os.write(fd, (line + "\n").encode("utf-8"))
    except OSError:
        pass  # the caller's pane is gone


def detach_descriptors(keep):
    """Move the two pipes above the standard range, close every other descriptor, silence 0-2."""
    moved = [fcntl.fcntl(fd, fcntl.F_DUPFD, MIN_PIPE_FD) for fd in keep]
    os.closerange(0, MIN_PIPE_FD)
    close_above(MIN_PIPE_FD, moved)
    null = os.open(os.devnull, os.O_RDWR)
    for target in (0, 1, 2):
        os.dup2(null, target)
    if null > 2:
        os.close(null)
    return moved


def close_above(first, keep):
    previous = first
    for fd in sorted(keep):
        os.closerange(previous, fd)
        previous = fd + 1
    os.closerange(previous, open_descriptor_limit())


def open_descriptor_limit():
    soft = resource.getrlimit(resource.RLIMIT_NOFILE)[0]
    return 65536 if soft == resource.RLIM_INFINITY else soft


def serve_stopper(root, snapshot_fd, result_fd, intermediate_pid):
    """Body of the detached stopper: wait for re-parenting, read the announced snapshot, stop, report."""
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    signal.signal(signal.SIGPIPE, signal.SIG_IGN)
    snapshot_fd, result_fd = detach_descriptors([snapshot_fd, result_fd])
    if not wait_until_reparented(intermediate_pid):
        write_result(result_fd, STOP_FAILED)
        return
    try:
        announced = read_all(snapshot_fd)
    except OSError:
        write_result(result_fd, STOP_FAILED)
        return
    write_result(result_fd, run_stopper(root, announced))


def spawn_stopper(root):
    """Double fork: returns (snapshot_write_fd, result_read_fd, intermediate_pid) for the caller."""
    snapshot_read, snapshot_write = os.pipe()
    result_read, result_write = os.pipe()
    intermediate = os.fork()
    if intermediate == 0:
        status = 1
        try:
            os.setsid()
            intermediate_pid = os.getpid()
            if os.fork() == 0:
                try:
                    os.close(snapshot_write)
                    os.close(result_read)
                    serve_stopper(root, snapshot_read, result_write, intermediate_pid)
                finally:
                    os._exit(0)
            status = 0
        finally:
            os._exit(status)
    os.close(snapshot_read)
    os.close(result_write)
    return snapshot_write, result_read, intermediate


def reap(pid):
    try:
        os.waitpid(pid, 0)
    except OSError:
        pass


def hand_over_snapshot(fd, announced):
    """Send the announced snapshot and close the pipe; False when the stopper is already gone."""
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(announced.encode("utf-8"))
        return True
    except OSError:
        return False


def read_result_line(fd, timeout=RESULT_TIMEOUT):
    """The stopper's single result line, or None on timeout or when the pipe closes empty."""
    try:
        ready, _, _ = select.select([fd], [], [], timeout)
        if not ready:
            return None
        data = os.read(fd, RESULT_LIMIT)
    except OSError:
        return None
    finally:
        os.close(fd)
    line = data.decode("utf-8", "replace").strip()
    return line or None


def refuse(text):
    print(text)
    return 1


def main(root=None, environ=None):
    root = root or HERE.parent
    refusal = check_invocation(root, os.environ if environ is None else environ)
    if refusal:
        return refuse(refusal)
    team = team_control.managed_team(root)
    refusal = check_team(team)
    if refusal:
        return refuse(refusal)
    print(announcement(team), flush=True)
    announced = serialize_snapshot(team)
    try:
        snapshot_fd, result_fd, intermediate = spawn_stopper(root)
    except OSError:
        return refuse(NOT_STARTED)
    reap(intermediate)
    if not hand_over_snapshot(snapshot_fd, announced):
        os.close(result_fd)
        return refuse(NOT_STARTED)
    line = read_result_line(result_fd)
    if line is None:
        print(CONTINUES)
        return 0
    message, status = caller_message(line)
    print(message)
    return status


if __name__ == "__main__":
    sys.exit(main())
