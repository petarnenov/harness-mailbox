"""Recoverable two-role handoff for an authenticated launcher-managed team."""
import argparse
import contextlib
import errno
import fcntl
import hashlib
import importlib
import json
import os
from pathlib import Path
import re
import runpy
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import uuid

JOURNAL = ".copilot-mailbox-transition.json"
RECORD_LIMIT = 128_000
ROLES = ("orchestrator", "watcher")
FAILURE = "The harness transition is held. Check transition-status and resume the same operation."
IDENTITY_ERROR = "The launcher-managed team's identity could not be verified."
PROFILE_DIRECTORIES = ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "COPILOT_HOME", "GH_CONFIG_DIR", "XDG_CONFIG_HOME")
SINGLETONS = {"orchestrator": ".copilot-mailbox-orchestrator.lock", "watcher": ".mailbox-watcher.lock"}
CONTROL = runpy.run_path(str(Path(__file__).with_name("team_control.py")))


class TransitionError(ValueError):
    """Fixed diagnostic for the operator."""


def read_record(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        metadata = os.fstat(fd)
        if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.getuid()
                or metadata.st_mode & 0o077 or metadata.st_nlink != 1 or metadata.st_size > RECORD_LIMIT):
            raise TransitionError(IDENTITY_ERROR)
        payload = stream.read(RECORD_LIMIT + 1)
        if len(payload) > RECORD_LIMIT:
            raise TransitionError(IDENTITY_ERROR)
        record = json.loads(payload)
    if type(record) is not dict:
        raise TransitionError(IDENTITY_ERROR)
    return record


def write_record(path, record):
    payload = json.dumps(record, sort_keys=True).encode("utf-8")
    if len(payload) > RECORD_LIMIT:
        raise TransitionError("The transition checkpoint is too large to publish safely.")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(temporary, path)
            descriptor = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        finally:
            temporary.unlink(missing_ok=True)


def transition_pending(root):
    operation = read_operation(Path(root))
    return operation is not None and operation["phase"] != "committed"


def read_operation(root):
    operation = read_record(root / JOURNAL)
    if operation is None:
        return None
    if (str(uuid.UUID(operation["id"])) != operation["id"]
            or operation["phase"] not in ("held", "committed", "stopping")):
        raise TransitionError(IDENTITY_ERROR)
    return operation


def tmux(operation, *arguments, check=True):
    return subprocess.run([*CONTROL["tmux_client"](operation["socket"]), *arguments],
                          check=check, capture_output=True, text=True, timeout=5).stdout.rstrip("\n")


def identify(root, previous):
    team = CONTROL["managed_team"](root)
    if not team or not team["socket"] or not team["can_stop"] or team["owned"] != team["panes"]:
        raise TransitionError(IDENTITY_ERROR)
    orchestrator = team["panes"].get("orchestrator")
    watcher_name = previous["replacements"]["watcher"]["window"] if previous else "watcher"
    watchers = [pane for pane, name in team["agent_windows"].items() if name == watcher_name]
    if not orchestrator or len(watchers) != 1 or not in_pane(orchestrator, team["identities"][orchestrator].split("|")[3]):
        raise TransitionError(IDENTITY_ERROR)
    watcher = watchers[0]
    sources = {"orchestrator": {"pane": orchestrator, "identity": team["identities"][orchestrator]},
               "watcher": {"pane": watcher, "identity": team["agents"][watcher]}}
    table = CONTROL["read_process_table"]()
    for source in sources.values():
        parts = source["identity"].split("|")
        server_pid, pane_pid = int(parts[1]), int(parts[3])
        if pane_pid not in table or table[pane_pid].ppid != server_pid:
            raise TransitionError(IDENTITY_ERROR)
        processes = CONTROL["TeamProcesses"](root, server_pid, {pane_pid}, table)
        source["processes"] = {str(pid): start for pid, start in processes.targets.items()}
        source["agent_pids"] = sorted(processes.agent_pids | {str(pane_pid)})
    return {
        "socket": team["socket"], "session": team["session"], "session_identity": team["session_identity"],
        "token": team["token"], "worker_identities": {
            pane: team["identities"][pane] for role, pane in team["panes"].items() if role != "orchestrator"
        },
        "agent_worker_identities": {
            pane: identity for pane, identity in team["agents"].items() if pane != watcher
        },
        "projects": sorted({project.partition("+")[0] for project in team["projects"]}),
        "sources": sources,
    }


def in_pane(pane, pane_pid):
    pid = int(pane_pid)
    return (os.environ.get("TMUX_PANE") == pane
            and pid in CONTROL["ancestors"](CONTROL["read_process_table"](), os.getpid()))


def verify_team(root, operation, *, verify_workers=True):
    CONTROL["verify_socket"](operation["socket"])
    if tmux(operation, "display-message", "-p", "-t", operation["session"],
            CONTROL["SESSION_IDENTITY"]) != operation["session_identity"]:
        raise TransitionError(IDENTITY_ERROR)
    if not verify_workers:
        return
    for pane, identity in operation["worker_identities"].items():
        if tmux(operation, "display-message", "-p", "-t", pane,
                CONTROL["IDENTITY"] + "|#{pane_dead}") != identity + "|0":
            raise TransitionError(IDENTITY_ERROR)
    for pane, identity in operation.get("agent_worker_identities", {}).items():
        condition = CONTROL["agent_condition"](root, identity)
        if tmux(operation, "display-message", "-p", "-t", pane, condition + "|#{pane_dead}") != "1|0":
            raise TransitionError(IDENTITY_ERROR)


def verify_committed_team(root, operation):
    verify_team(root, operation, verify_workers=False)
    for role in ROLES:
        ready = read_record(private_dir(root, operation) / (role + ".json"))
        if ready is None:
            raise TransitionError(IDENTITY_ERROR)
        verify_readiness(root, operation, role, window_pane(operation, role), ready)
    coordinator = operation["replacements"]["orchestrator"]
    if native_id(root, operation, coordinator["pid"]) != operation["coordinator_native_id"]:
        raise TransitionError(IDENTITY_ERROR)


def source_session(root, operation, previous, harness):
    source = operation["sources"]["orchestrator"]
    pid = source["identity"].split("|")[3]
    if tmux(operation, "display-message", "-p", "-t", source["pane"],
            CONTROL["IDENTITY"] + "|#{pane_dead}") != source["identity"] + "|0":
        raise TransitionError(IDENTITY_ERROR)
    if previous:
        configured = previous["replacements"]["orchestrator"]["settings"]["harness"]
        if previous["coordinator_pane"] != source["pane"]:
            raise TransitionError(IDENTITY_ERROR)
        return native_id(root, previous, pid) if configured == harness else None
    identity = transition_identity(root)
    return identity["source_id"](root, harness, int(pid), pane=source["pane"])


@contextlib.contextmanager
def lock_at(root, name, *, wait=True):
    with os.fdopen(os.open(root / name, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600),
                   "r+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        yield


def coordinator_module(root, name):
    scripts = root / ".agents/skills/mailbox-orchestrator/scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    module = importlib.import_module(name)
    if Path(module.__file__).resolve() != (scripts / (name + ".py")).resolve():
        raise TransitionError(IDENTITY_ERROR)
    return module


def coordinator(root):
    return vars(coordinator_module(root, "coordinator_transition"))


def action(root):
    return coordinator_module(root, "coordinator_action").lock(root)


def watcher(root):
    return runpy.run_path(str(root / "copilot-mailbox/transitioned_watcher.py"))


def private_dir(root, operation):
    operation_id = str(uuid.UUID(operation["id"]))
    if operation_id != operation["id"]:
        raise TransitionError(IDENTITY_ERROR)
    path = root / "copilot-mailbox" / (".transition-" + operation_id)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return path
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise TransitionError(IDENTITY_ERROR)
    return path


def stop_source(root, operation, role):
    source = operation["sources"][role]
    pane, identity = source["pane"], source["identity"]
    display = CONTROL["IDENTITY"] if role == "orchestrator" else CONTROL["AGENT_IDENTITY"]
    observed = tmux(operation, "display-message", "-p", "-t", pane, display, check=False)
    if observed:
        if observed != identity:
            raise TransitionError(IDENTITY_ERROR)
        fields = identity.split("|")
        current = CONTROL["TeamProcesses"](root, int(fields[1]), {int(fields[3])}, CONTROL["read_process_table"]())
        source["processes"].update({str(pid): start for pid, start in current.targets.items()})
        with action(root):
            write_record(root / JOURNAL, operation)
        condition = ("#{==:" + display + "," + identity + "}" if role == "orchestrator"
                     else CONTROL["agent_condition"](root, identity))
        if tmux(operation, *CONTROL["verified_kill"](pane, condition)):
            raise TransitionError(IDENTITY_ERROR)
    fields = identity.split("|")
    processes = CONTROL["TeamProcesses"](root, int(fields[1]), {int(fields[3])}, CONTROL["read_process_table"]())
    processes.targets = {int(pid): start for pid, start in source["processes"].items()}
    processes.agent_pids = set(source["agent_pids"])
    if role == "watcher":
        protect_detector(root, processes)
    processes.terminate()
    deadline = time.monotonic() + 8
    while True:
        try:
            with lock_at(root, SINGLETONS[role], wait=False):
                return
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise TransitionError(FAILURE) from None
            time.sleep(0.1)


def protect_detector(root, processes):
    """Keep the independently locked detector and its children out of pane shutdown."""
    factory = coordinator_module(root, "watch_factory")
    try:
        detector = factory.watcher_fields(root, factory.Services())
    except factory.WatchError as error:
        raise TransitionError(FAILURE) from error
    pid = detector.get("pid") if detector["running"] else None
    process = processes.table.get(pid)
    if process and process.uid == os.getuid() and not process.zombie:
        protected = CONTROL["descendants"](processes.table, {pid})
        processes.protected.update(protected)
        processes.targets = {pid: start for pid, start in processes.targets.items() if pid not in protected}


def window_pane(operation, role):
    name = operation["replacements"][role]["window"]
    output = tmux(operation, "list-panes", "-s", "-t", operation["session"],
                  "-F", "#{window_name}|#{pane_id}|#{pane_pid}|#{pane_dead}|#{pane_start_command}")
    rows = [line.split("|", 4) for line in output.splitlines() if line.startswith(name + "|")]
    if not rows:
        return None
    if len(rows) != 1 or rows[0][3] != "0":
        raise TransitionError(IDENTITY_ERROR)
    return rows[0]


def validate_reserved(root, operation, role, row):
    _, pane, pid, _, command = row
    replacement = operation["replacements"][role]
    expected = [str(root / "copilot-mailbox/team"), "--transition-bootstrap", operation["id"], role]
    if (shlex.split(command) != expected or not re.fullmatch(r"%[0-9]+", pane) or not pid.isdigit()
            or replacement.get("pane", pane) != pane or replacement.get("pid", pid) != pid):
        raise TransitionError(IDENTITY_ERROR)
    process = CONTROL["read_process_table"]().get(int(pid))
    server = int(operation["session_identity"].split("|")[1])
    if (not process or process.ppid != server or process.uid != os.getuid() or process.zombie
            or replacement.get("started", process.start) != process.start):
        raise TransitionError(IDENTITY_ERROR)
    return pane, pid, process.start


def acknowledge(root, operation, role, row, challenge, native_id=None):
    pane, pid, started = validate_reserved(root, operation, role, row)
    replacement = operation["replacements"][role]
    if (not in_pane(pane, pid) or time.time() >= replacement["expires_at"]
            or hashlib.sha256(challenge.encode("ascii")).hexdigest() != replacement["challenge"]):
        raise TransitionError(IDENTITY_ERROR)
    if native_id is not None and str(uuid.UUID(native_id)) != native_id:
        raise TransitionError(IDENTITY_ERROR)
    path = private_dir(root, operation) / (role + ".json")
    with lock_at(path.parent, role + ".ready.lock"):
        if read_record(path) is not None:
            raise TransitionError(IDENTITY_ERROR)
        write_record(path, {"pane": pane, "pid": pid, "started": started,
                            "challenge": replacement["challenge"], "native_id": native_id})


def verify_readiness(root, operation, role, row, ready):
    if not row:
        raise TransitionError(IDENTITY_ERROR)
    pane, pid, started = validate_reserved(root, operation, role, row)
    replacement = operation["replacements"][role]
    if (pane, pid, started, replacement["challenge"]) != (
            ready["pane"], ready["pid"], ready["started"], ready["challenge"]):
        raise TransitionError(IDENTITY_ERROR)
    return ready


def retire_standby(root, operation, role, row):
    # A previous controller may have delivered the capability. Stop the
    # exact unacknowledged bootstrap; never reuse its credentials.
    pane, pid, _ = validate_reserved(root, operation, role, row)
    identity = tmux(operation, "display-message", "-p", "-t", pane, CONTROL["IDENTITY"])
    if identity.split("|")[3] != pid:
        raise TransitionError(IDENTITY_ERROR)
    condition = "#{==:" + CONTROL["IDENTITY"] + "," + identity + "}"
    processes = CONTROL["TeamProcesses"](root, int(identity.split("|")[1]), {int(pid)},
                                         CONTROL["read_process_table"]())
    if tmux(operation, *CONTROL["verified_kill"](pane, condition)):
        raise TransitionError(IDENTITY_ERROR)
    processes.terminate()
    with lock_at(root, SINGLETONS[role], wait=False):
        pass


def launch_standby(root, operation, role, *, journal_guard=action, timeout=45, on_launch=None):
    folder = private_dir(root, operation)
    replacement = operation["replacements"][role]
    row = window_pane(operation, role)
    fifo = folder / (role + ".fifo")
    with lock_at(folder, role + ".ready.lock"):
        ready = read_record(folder / (role + ".json"))
        if ready:
            return verify_readiness(root, operation, role, row, ready)
        if row:
            retire_standby(root, operation, role, row)
    fifo.unlink(missing_ok=True)
    os.mkfifo(fifo, 0o600)
    challenge = uuid.uuid4().hex
    replacement.pop("pane", None)
    replacement.pop("pid", None)
    replacement.pop("started", None)
    replacement["challenge"] = hashlib.sha256(challenge.encode("ascii")).hexdigest()
    replacement["expires_at"] = time.time() + timeout
    with journal_guard(root):
        write_record(root / JOURNAL, operation)
    environment = []
    for key, value in operation["launch_environment"].items():
        environment.extend(("-e", key + "=" + value))
    tmux(operation, "new-window", "-d", "-n", replacement["window"], "-t", operation["session"] + ":",
         "-c", str(root), *environment, str(root / "copilot-mailbox/team"), "--transition-bootstrap",
         operation["id"], role)
    row = window_pane(operation, role)
    if not row:
        raise TransitionError(FAILURE)
    pane, pid, started = validate_reserved(root, operation, role, row)
    replacement.update(pane=pane, pid=pid, started=started)
    with journal_guard(root):
        write_record(root / JOURNAL, operation)
    if on_launch is not None:
        on_launch(pane)
    deadline = time.monotonic() + timeout
    while True:
        try:
            descriptor = os.open(fifo, os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError as error:
            if error.errno != errno.ENXIO or time.monotonic() >= deadline:
                raise
            time.sleep(0.05)
        else:
            with os.fdopen(descriptor, "w") as stream:
                stream.write(challenge)
            break
    while time.monotonic() < deadline:
        if read_record(folder / (role + ".json")):
            return launch_standby(root, operation, role, journal_guard=journal_guard)
        time.sleep(0.1)
    raise TransitionError(FAILURE)


def proof_path(root, operation):
    digest = operation["replacements"]["orchestrator"]["challenge"]
    return private_dir(root, operation) / ("native-" + digest + ".json")


def launch_attestation_path(root, operation):
    digest = operation["replacements"]["orchestrator"]["challenge"]
    return private_dir(root, operation) / ("launch-" + digest + ".json")


def verify_options(command, flag, expected):
    matching = [index for index, value in enumerate(command) if value == flag]
    return (len(matching) == 1 and matching[0] + 1 < len(command)
            and command[matching[0] + 1] == expected)


def attest_launch(root, operation, command):
    reservation = operation["replacements"]["orchestrator"]
    settings = reservation["settings"]
    harness = settings["harness"]
    if Path(command[0]).name != harness or not verify_options(command, "--model", settings["model"]):
        raise TransitionError(IDENTITY_ERROR)
    if harness == "codex":
        pairs = zip(command, command[1:])
        effort = [value for flag, value in pairs if flag == "-c" and value.startswith("model_reasoning_effort=")]
        if effort != ["model_reasoning_effort=" + json.dumps(settings["effort"])]:
            raise TransitionError(IDENTITY_ERROR)
    else:
        effort_flag = "--effort" if harness == "claude" else "--reasoning-effort"
        if not verify_options(command, effort_flag, settings["effort"]):
            raise TransitionError(IDENTITY_ERROR)
    if harness == "claude" and not verify_options(command, "--session-id", reservation["claude_id"]):
        raise TransitionError(IDENTITY_ERROR)
    pane, pid, started = validate_reserved(root, operation, "orchestrator", window_pane(operation, "orchestrator"))
    if int(pid) != os.getpid():
        raise TransitionError(IDENTITY_ERROR)
    write_record(launch_attestation_path(root, operation),
                 {"pane": pane, "pid": pid, "started": started, "settings": settings})


def verify_attestation(root, operation, ready):
    settings = operation["replacements"]["orchestrator"]["settings"]
    expected = {key: ready[key] for key in ("pane", "pid", "started")}
    expected["settings"] = settings
    if read_record(launch_attestation_path(root, operation)) != expected:
        raise TransitionError(IDENTITY_ERROR)


def transition_identity(root):
    plugin = root / "copilot-mailbox"
    sys.path.insert(0, str(plugin))
    try:
        return runpy.run_path(str(plugin / "transition_identity.py"))
    finally:
        sys.path.remove(str(plugin))


def native_id(root, operation, pane_pid, *, expected_codex_id=None):
    api = transition_identity(root)
    role = operation["replacements"]["orchestrator"]
    return api["native_id"](root, role["settings"]["harness"], int(pane_pid),
                            expected_claude_id=role["claude_id"], proof_path=proof_path(root, operation),
                            expected_codex_id=expected_codex_id or operation.get("coordinator_native_id"))


def ready_from_provider(root, operation, challenge):
    row = window_pane(operation, "orchestrator")
    if row is None:
        raise TransitionError(IDENTITY_ERROR)
    harness = operation["replacements"]["orchestrator"]["settings"]["harness"]
    if harness == "codex":
        thread = os.environ.get("CODEX_THREAD_ID")
        if not thread:
            raise TransitionError(IDENTITY_ERROR)
        native = native_id(root, operation, row[2], expected_codex_id=thread)
    else:
        native = native_id(root, operation, row[2])
    if not native:
        raise TransitionError(IDENTITY_ERROR)
    acknowledge(root, operation, "orchestrator", row, challenge, native)


def bootstrap(root, requested, role):
    operation = read_operation(root)
    if not operation or operation["id"] != requested or operation["phase"] != "held":
        raise TransitionError(IDENTITY_ERROR)
    row = window_pane(operation, role)
    if not row:
        raise TransitionError(IDENTITY_ERROR)
    pane, pid, _ = validate_reserved(root, operation, role, row)
    if not in_pane(pane, pid):
        raise TransitionError(IDENTITY_ERROR)
    fifo = private_dir(root, operation) / (role + ".fifo")
    descriptor = os.open(fifo, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(descriptor, "r", encoding="ascii") as stream:
        if not stat.S_ISFIFO(os.fstat(descriptor).st_mode):
            raise TransitionError(IDENTITY_ERROR)
        challenge = stream.read(33)
    operation = read_operation(root)
    replacement = operation["replacements"][role]
    if (operation["id"] != requested or operation["phase"] != "held" or len(challenge) != 32
            or not replacement.get("expires_at", 0) > time.time()
            or hashlib.sha256(challenge.encode("ascii")).hexdigest() != replacement["challenge"]):
        raise TransitionError(IDENTITY_ERROR)
    settings = replacement["settings"]
    for key in ("PATH", *PROFILE_DIRECTORIES, "HARNESS_MAILBOX_CLAUDE_CHANNEL"):
        value = operation["launch_environment"].get(key)
        if value:
            os.environ[key] = value
        elif key != "PATH":
            os.environ.pop(key, None)
    if role == "watcher":
        with lock_at(root, SINGLETONS[role], wait=False):
            tmux(operation, "set-option", "-p", "-t", pane, "@mailbox_root", str(root), ";",
                 "set-option", "-p", "-t", pane, "@mailbox_agent_pid", pid)
            acknowledge(root, operation, role, row, challenge)
            while True:
                state = read_operation(root)
                if state["id"] == requested and state["phase"] == "committed":
                    break
                time.sleep(0.25)
            watcher(root)["standby"](root, settings)
        return
    launcher = root / "copilot-mailbox/start"
    sys.argv = [str(launcher), role, "--harness", settings["harness"], "--model", settings["model"],
                "--reasoning-effort", settings["effort"]]
    for project in operation["projects"]:
        sys.argv.extend(("--project", project))
    team = str(root / "copilot-mailbox/team")
    ready = shlex.join([team, "transition-ready", requested, challenge])
    status = shlex.join([team, "transition-status"])
    prompt = (f"You are the incoming mailbox orchestrator. Run this local readiness command: {ready}. "
              "Retry for up to 30 seconds if native session proof is still being published. "
              f"Then poll {status} until operation {requested} is committed. Until then do not open, "
              "poll or change mailbox records, launch a runner, dispatch tasks or send decisions. "
              "After commit, use the mailbox-orchestrator skill and continue the existing goal under "
              "the transferred coordinator identity.")
    if operation.get("canary"):
        prompt = f"Run this local readiness command: {ready}. Retry within 30 seconds if needed. Then stop."
    runpy.run_path(str(launcher))["main"](managed=True, transition_prompt=prompt,
                                          transition_claude_id=replacement["claude_id"],
                                          transition_proof=proof_path(root, operation),
                                          on_launch=lambda command: attest_launch(root, operation, command))


def pin_coordinator(operation, ready):
    pane, pid = ready["pane"], ready["pid"]
    tmux(operation, "set-option", "-p", "-t", pane, "@mailbox_pane_token", operation["token"], ";",
         "set-option", "-p", "-t", pane, "@mailbox_initial_pid", pid, ";",
         "set-option", "-p", "-t", pane, "@copilot_route", "orchestrator")


def cutover(root, operation):
    verify_team(root, operation)
    api = coordinator(root)
    if operation["phase"] == "held":
        if not operation.get("source_runner_stopped"):
            api["stop_runner"](root, operation)
            operation["source_runner_stopped"] = True
            with action(root):
                write_record(root / JOURNAL, operation)
        if operation["legacy_watcher"] and not operation.get("watcher_checkpoint_requested"):
            source = operation["sources"]["watcher"]
            if tmux(operation, "display-message", "-p", "-t", source["pane"],
                    CONTROL["AGENT_IDENTITY"], check=False) != source["identity"]:
                raise TransitionError(IDENTITY_ERROR)
            watcher(root)["checkpoint_request"](root, source["pane"], operation["socket"])
            operation["watcher_checkpoint_requested"] = True
            with action(root):
                write_record(root / JOURNAL, operation)
        for role in ROLES:
            if not operation.get(role + "_stopped"):
                stop_source(root, operation, role)
                operation[role + "_stopped"] = True
                with action(root):
                    write_record(root / JOURNAL, operation)
        incoming = {role: launch_standby(root, operation, role) for role in ROLES}
        verify_attestation(root, operation, incoming["orchestrator"])
        operation["coordinator_native_id"] = incoming["orchestrator"]["native_id"]
        operation["coordinator_pane"] = incoming["orchestrator"]["pane"]
        if native_id(root, operation, incoming["orchestrator"]["pid"]) != operation["coordinator_native_id"]:
            raise TransitionError(IDENTITY_ERROR)
        pin_coordinator(operation, incoming["orchestrator"])
        with action(root):
            write_record(root / JOURNAL, operation)
        api["prepare_runner"](root, operation)
        verify_team(root, operation)
        for role in ROLES:
            if launch_standby(root, operation, role) != incoming[role]:
                raise TransitionError(IDENTITY_ERROR)
        with action(root):
            api["activate"](root, operation)
            operation["phase"] = "committed"
            write_record(root / JOURNAL, operation)


def sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def stop_transition_runner(root, operation):
    api = coordinator(root)
    try:
        api["stop_runner"](root, operation)
    except api["runner"].RunnerError as error:
        raise TransitionError("The previous coordinator status runner could not be stopped.") from error


def record_stop_intent(root, operation, team):
    """Called under the team lock for a verified, explicit full-team stop."""
    if team["session_identity"] != operation["session_identity"] or team["socket"] != operation["socket"]:
        raise TransitionError(IDENTITY_ERROR)
    if operation["phase"] == "committed":
        verify_committed_team(root, operation)
        processes = CONTROL["TeamProcesses"].below_panes(root, team)
        server = processes.table.get(processes.server_pid)
        if server is None or server.zombie:
            raise TransitionError(IDENTITY_ERROR)
        intent = {str(pid): start for pid, start in processes.targets.items()}
        for role in ROLES:
            replacement = operation["replacements"][role]
            intent[replacement["pid"]] = replacement["started"]
        with action(root):
            operation.update(phase="stopping", stop_intent=intent, stop_server_started=server.start)
            write_record(root / JOURNAL, operation)
    stop_transition_runner(root, operation)


def prove_stopped(root, operation):
    table = CONTROL["read_process_table"]()
    for pid, started in operation["stop_intent"].items():
        process = table.get(int(pid))
        if process and process.start == started and not process.zombie:
            raise TransitionError("The previous team is still running. Finish its explicit full stop first.")
    # A surviving foreign pane may keep the server and renamed session alive.
    # Require the old session name to be released, without affecting those panes.
    try:
        CONTROL["verify_socket"](operation["socket"])
        sessions = tmux(operation, "list-sessions", "-F", "#{session_name}").splitlines()
    except (FileNotFoundError, subprocess.CalledProcessError):
        server_pid = int(operation["session_identity"].split("|")[1])
        deadline = time.monotonic() + 2
        while True:
            server = CONTROL["read_process_table"]().get(server_pid)
            if server is None or server.zombie or server.start != operation["stop_server_started"]:
                break
            if time.monotonic() >= deadline:
                raise TransitionError(IDENTITY_ERROR) from None
            time.sleep(0.05)
    else:
        old_name = operation["session_identity"].split("|")[3]
        if old_name in sessions:
            raise TransitionError("The previous tmux session is still present. Finish its explicit full stop first.")
    for role in ROLES:
        with lock_at(root, SINGLETONS[role], wait=False):
            pass


def retire_registration(root, operation, folder):
    api = coordinator(root)
    source = root / operation["coordinator_source_registration"]
    if (source.parent != root / "sessions" or source.resolve() != source or source.suffix != ".json"):
        raise TransitionError(IDENTITY_ERROR)
    archive = folder / "retired-registration.json"
    archived = read_record(archive)
    expected = {"role": "orchestrator", "agent_id": operation["coordinator_endpoint"],
                "session_id": operation["coordinator_native_id"], "transition_id": operation["id"]}
    if not os.path.lexists(source):
        if archived is None or any(archived.get(key) != value for key, value in expected.items()):
            raise TransitionError(IDENTITY_ERROR)
        return
    registration = api["status_round"].receive.envelope(source)
    if any(registration.get(key) != value for key, value in expected.items()):
        raise TransitionError(IDENTITY_ERROR)
    if archived is None:
        write_record(archive, registration)
    elif archived != registration:
        raise TransitionError(IDENTITY_ERROR)
    source.unlink()
    sync_directory(source.parent)


def retire_stopped_team(root, operation):
    """Finalize durable stop intent; never start or stop replacement roles here."""
    if operation["phase"] != "stopping" or not operation.get("stop_intent"):
        raise TransitionError(IDENTITY_ERROR)
    prove_stopped(root, operation)
    stop_transition_runner(root, operation)
    with action(root):
        prove_stopped(root, operation)
        folder = private_dir(root, operation)
        retire_registration(root, operation, folder)
        write_record(folder / "retired-operation.json", operation)
        (root / JOURNAL).unlink()
        sync_directory(root)


def recover_stop(root, operation_id):
    with lock_at(root, ".copilot-mailbox-team.lock"):
        operation = read_operation(root)
        if operation is None:
            retired = read_record(private_dir(root, {"id": operation_id}) / "retired-operation.json")
            if retired is None or retired["id"] != operation_id or retired["phase"] != "stopping":
                raise TransitionError(IDENTITY_ERROR)
        elif operation["id"] == operation_id and operation["phase"] == "stopping":
            retire_stopped_team(root, operation)
        else:
            raise TransitionError(IDENTITY_ERROR)
    print(f"{operation_id} retired")


def start_controller(root, operation_id):
    command = [str(root / "copilot-mailbox/team"), "--transition-controller", operation_id]
    subprocess.Popen(command, cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def probe_coordinator(root, settings, environment):
    harness = settings["harness"]
    result = subprocess.run([harness, "--help"], check=True, capture_output=True, text=True, timeout=8)
    effort_option = {"claude": "--effort", "copilot": "--reasoning-effort", "codex": "--config"}[harness]
    proof_option = {"claude": "--session-id", "copilot": "--interactive", "codex": "--no-daemon"}[harness]
    if any(option not in result.stdout for option in ("--model", effort_option, proof_option)):
        raise TransitionError("The installed provider could not verify the requested coordinator launch mode.")

    plugin = root / "copilot-mailbox"
    with tempfile.TemporaryDirectory(prefix="mailbox-tx-", dir="/tmp") as work:
        fixture = Path(work).resolve()
        target = fixture / "copilot-mailbox"
        target.mkdir()
        for filename in ("team", "team_control.py", "team_transition.py", "start", "transition_identity.py",
                         "codex_wake.py", "native_listener.py", "claude_listener.py", "plugin.json"):
            shutil.copy2(plugin / filename, target)
        if harness == "copilot":
            shutil.copytree(plugin / "extensions", target / "extensions")
            agents = fixture / ".github" / "agents"
            agents.mkdir(parents=True)
            (agents / "mailbox-orchestrator.agent.md").write_text(
                "---\nname: mailbox-orchestrator\ndescription: Check interactive mailbox readiness.\n"
                "disable-model-invocation: true\n---\n\nRun only the readiness check in this fixture.\n",
                encoding="utf-8")
        scripts = Path(".agents/skills/mailbox-orchestrator/scripts")
        (fixture / scripts).mkdir(parents=True)
        shutil.copy2(root / scripts / "coordinator_action.py", fixture / scripts)
        (fixture / "projects.json").write_text("{}", encoding="utf-8")
        operation = {
            "id": str(uuid.uuid4()), "socket": str(fixture / "tmux.sock"), "phase": "held", "projects": [],
            "launch_environment": environment, "canary": True, "replacements": {"orchestrator": {
                "window": "canary", "settings": settings,
                "claude_id": str(uuid.uuid4()) if harness == "claude" else None,
            }},
        }
        try:
            operation["session"] = tmux(operation, "-f", "/dev/null", "new-session", "-d", "-P", "-F",
                                       "#{session_id}", "-s", "mailbox-canary", "sleep", "150")
            operation["session_identity"] = tmux(operation, "display-message", "-p", "-t", operation["session"],
                                                 CONTROL["SESSION_IDENTITY"])
            private_dir(fixture, operation).mkdir(mode=0o700)
            write_record(fixture / JOURNAL, operation)
            def show_canary(pane):
                tmux(operation, "select-window", "-t", pane)
                command = shlex.join([*CONTROL["tmux_client"](operation["socket"]),
                                      "attach-session", "-t", "mailbox-canary"])
                print("If the provider needs input, open another terminal and run this within two minutes:", flush=True)
                print(command, flush=True)

            try:
                ready = launch_standby(fixture, operation, "orchestrator", journal_guard=lambda _: contextlib.nullcontext(),
                                       timeout=120, on_launch=show_canary)
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                raise TransitionError("The interactive provider check did not finish. Retry the transition and open its check pane.") from error
            verify_attestation(fixture, operation, ready)
            operation["coordinator_native_id"] = ready["native_id"]
            if native_id(fixture, operation, ready["pid"]) != ready["native_id"]:
                raise TransitionError(IDENTITY_ERROR)
        finally:
            tmux(operation, "kill-server", check=False)


def begin(root, args):
    journal = root / JOURNAL
    with lock_at(root, ".copilot-mailbox-team.lock", wait=False):
        previous = read_operation(root)
        if previous and previous["phase"] != "committed":
            raise TransitionError(FAILURE)
        operation = identify(root, previous)
        operation_id = str(uuid.uuid4())
        operation.update(id=operation_id, phase="held", legacy_watcher=previous is None, replacements={},
                         launch_environment={key: os.environ.get(key, "") for key in
                                             ("PATH", *PROFILE_DIRECTORIES)})
        channel = "HARNESS_MAILBOX_CLAUDE_CHANNEL"
        operation["launch_environment"][channel] = "1" if os.environ.get(channel) == "1" else ""
        for role in ROLES:
            settings = {key: getattr(args, role + "_" + key) for key in ("harness", "model", "effort")}
            try:
                watcher(root)["probe"](**settings)
                if role == "orchestrator":
                    probe_coordinator(root, settings, operation["launch_environment"])
            except (OSError, RuntimeError, subprocess.SubprocessError) as error:
                raise TransitionError("The installed provider could not verify the requested role settings.") from error
            operation["replacements"][role] = {
                "window": role + "-tx-" + uuid.UUID(operation_id).hex[:20], "settings": settings,
                "claude_id": str(uuid.uuid4()) if settings["harness"] == "claude" else None,
            }
        operation["coordinator_host"] = operation["replacements"]["orchestrator"]["settings"]["harness"]
        private_dir(root, operation).mkdir(mode=0o700)
        with action(root):
            verify_team(root, operation)
            operation.update(coordinator(root)["checkpoint"](
                root, lambda harness: source_session(root, operation, previous, harness)))
            if previous:
                write_record(private_dir(root, previous) / "committed.json", previous)
            write_record(journal, operation)
        start_controller(root, operation_id)
    print(operation_id)


class TransitionParser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "Invalid harness transition arguments. See --help.\n")


def cli(root, argv):
    command = argv[0]
    parser = TransitionParser(prog="team " + command, allow_abbrev=False)
    if command == "transition":
        for role in ROLES:
            parser.add_argument(f"--{role}-harness", required=True, choices=("claude", "codex", "copilot"))
            for key in ("model", "effort"):
                parser.add_argument(f"--{role}-{key}", required=True)
        begin(root, parser.parse_args(argv[1:]))
        return
    if command == "transition-status":
        parser.add_argument("--json", action="store_true", help="print structured transition status")
    else:
        parser.add_argument("id", type=lambda value: str(uuid.UUID(value)))
    if command == "transition-ready":
        parser.add_argument("challenge")
    elif command == "--transition-bootstrap":
        parser.add_argument("role", choices=ROLES)
    args = parser.parse_args(argv[1:])
    if command == "--transition-bootstrap":
        bootstrap(root, args.id, args.role)
        return
    operation = read_operation(root)
    if command == "transition-status":
        if args.json:
            status = None
            if operation is not None:
                status = {"id": operation["id"], "phase": operation["phase"]}
                if operation["phase"] == "committed":
                    status["coordinator_endpoint"] = str(uuid.UUID(operation["coordinator_endpoint"]))
            print(json.dumps({"transition": status}))
            return
        if operation is None:
            print("No harness transition recorded.")
        elif operation["phase"] == "committed":
            endpoint = str(uuid.UUID(operation["coordinator_endpoint"]))
            print(f'{operation["id"]} committed {endpoint}')
        else:
            print(f'{operation["id"]} {operation["phase"]}')
        return
    if command == "transition-resume" and (operation is None or operation["phase"] == "stopping"):
        recover_stop(root, args.id)
        return
    if not operation or operation["id"] != args.id:
        raise TransitionError(IDENTITY_ERROR)
    if command == "transition-resume" and operation["phase"] == "committed":
        print(f'{args.id} committed')
        return
    if operation["phase"] != "held":
        raise TransitionError(IDENTITY_ERROR)
    if command == "transition-ready":
        ready_from_provider(root, operation, args.challenge)
    elif command == "transition-resume":
        start_controller(root, args.id)
        print(args.id)
    elif command == "--transition-controller":
        with lock_at(root, ".copilot-mailbox-team.lock"):
            operation = read_operation(root)
            if operation and operation["id"] == args.id and operation["phase"] == "held":
                cutover(root, operation)
