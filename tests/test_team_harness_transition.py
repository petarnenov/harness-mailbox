"""Isolated tmux and CLI regressions for the team handoff supervisor."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext, redirect_stdout
import hashlib
from io import StringIO
import json
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

PLUGIN = Path(__file__).resolve().parents[1] / "workspace/copilot-mailbox"
OPERATION = "3b8c2f64-c2dc-4467-9316-a7122a741ef3"
TRANSITION = runpy.run_path(str(PLUGIN / "team_transition.py"))


class TeamTransitionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.journal = self.root / TRANSITION["JOURNAL"]
        self.plugin = self.root / "copilot-mailbox"
        shutil.copytree(PLUGIN, self.plugin)
        (self.root / "projects.json").write_text(json.dumps({"projects": []}))

    def team(self, *args):
        return subprocess.run([sys.executable, str(self.plugin / "team"), *args],
                              capture_output=True, text=True, timeout=5)

    def test_status_is_read_only_for_a_held_operation(self):
        state = {"id": OPERATION, "phase": "held"}
        TRANSITION["write_record"](self.journal, state)
        before = self.journal.stat()
        result = self.team("transition-status")
        self.assertEqual((result.returncode, result.stdout.strip()), (0, f"{OPERATION} held"))
        self.assertEqual(self.journal.stat().st_mtime_ns, before.st_mtime_ns)
        self.assertEqual(TRANSITION["read_record"](self.journal), state)

    def test_bad_journal_is_refused_without_raw_text(self):
        self.journal.write_text("secret provider error")
        self.journal.chmod(0o600)
        result = self.team("transition-status")
        self.assertEqual((result.returncode, result.stderr.strip()), (1, TRANSITION["FAILURE"]))

    def test_different_operation_uuid_cannot_resume_held_cutover(self):
        TRANSITION["write_record"](self.journal, {"id": OPERATION, "phase": "held"})
        result = self.team("transition-resume", "c0a444b8-f88b-4463-8db4-9edfd32bbf35")
        self.assertEqual((result.returncode, result.stderr.strip()), (1, TRANSITION["IDENTITY_ERROR"]))

    def test_direct_orchestrator_start_is_refused_while_held(self):
        TRANSITION["write_record"](self.journal, {"id": OPERATION, "phase": "held"})
        result = subprocess.run([sys.executable, str(self.plugin / "start"), "orchestrator"],
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 1)
        self.assertIn(result.stderr.strip(), {
            "Could not open the mailbox or the registered project directory.",
            "A harness transition is held. Check team transition-status.",
        })

    @unittest.skipUnless(shutil.which("tmux"), "tmux unavailable")
    def test_reservation_rejects_an_existing_wrong_pane_command(self):
        socket = self.root / "isolated-tmux.sock"
        client = ["tmux", "-S", str(socket), "-f", "/dev/null"]
        environment = dict(os.environ)
        environment.pop("TMUX", None)
        def tmux(*arguments, **kwargs):
            return subprocess.run([*client, *arguments], capture_output=True, text=True,
                                  timeout=5, env=environment, **kwargs).stdout.strip()

        tmux("new-session", "-d", "-s", "transition-fixture", "-n", "worker", "sleep", "30",
             check=True)
        self.addCleanup(tmux, "kill-server")
        tmux("new-window", "-d", "-n", "reserved-orchestrator", "-t", "transition-fixture:",
             "sleep", "30", check=True)
        identity = tmux("display-message", "-p", "-t", "transition-fixture", "#{session_id}|#{pid}", check=True)
        operation = {"socket": str(socket), "session": identity.split("|")[0],
                     "session_identity": identity, "id": OPERATION,
                     "replacements": {"orchestrator": {"window": "reserved-orchestrator"}}}
        with patch.dict(os.environ, environment, clear=True):
            row = TRANSITION["window_pane"](operation, "orchestrator")
            self.assertEqual(shlex.split(row[-1]), ["sleep", "30"])
            with self.assertRaises(TRANSITION["TransitionError"]):
                TRANSITION["validate_reserved"](self.root, operation, "orchestrator", row)

    def test_controller_replays_after_source_exit_before_replacement_launch(self):
        state = {"id": OPERATION, "phase": "held", "legacy_watcher": False}
        TRANSITION["write_record"](self.journal, state)
        installed = {}
        native = "3b8c2f64-c2dc-4467-9316-a7122a741ef5"
        ready = {"orchestrator": {"pane": "%2", "pid": "22", "native_id": native},
                 "watcher": {"pane": "%3", "pid": "33"}}
        stop_source = Mock()
        stop_runner = Mock()
        activate = Mock()
        prepare_runner = Mock()
        calls = 0

        def launch(_root, _operation, role):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("interrupted before replacement launch")
            return installed.setdefault(role, ready[role])

        boundaries = {
            "verify_team": Mock(), "coordinator": lambda _root: {
                "stop_runner": stop_runner, "prepare_runner": prepare_runner, "activate": activate,
            },
            "stop_source": stop_source, "action": lambda _root: nullcontext(),
            "launch_standby": launch, "verify_attestation": Mock(),
            "native_id": lambda _root, _operation, _pid: native, "pin_coordinator": Mock(),
        }
        with patch.dict(TRANSITION["cutover"].__globals__, boundaries):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                TRANSITION["cutover"](self.root, state)
            checkpoint = TRANSITION["read_record"](self.journal)
            self.assertEqual(checkpoint["phase"], "held")
            activate.assert_not_called()
            self.assertEqual(stop_source.call_count, 2)
            TRANSITION["cutover"](self.root, checkpoint)
        self.assertEqual(stop_source.call_count, 2)
        stop_runner.assert_called_once()
        prepare_runner.assert_called_once()
        activate.assert_called_once()
        status = TRANSITION["read_record"](self.journal)
        self.assertEqual((status["phase"], status["coordinator_native_id"]), ("committed", native))

    def test_readiness_proof_rejects_wrong_pane_challenge_and_replay(self):
        challenge = "a" * 32
        digest = hashlib.sha256(challenge.encode("ascii")).hexdigest()
        state = {"id": OPERATION, "replacements": {"watcher": {"challenge": digest, "expires_at": 200}}}
        folder = TRANSITION["private_dir"](self.root, state)
        folder.mkdir(mode=0o700, exist_ok=True)
        proof = folder / "watcher.json"
        acknowledge = TRANSITION["acknowledge"]
        caller_in_pane = Mock(return_value=False)
        with patch.dict(acknowledge.__globals__, {
            "validate_reserved": lambda *_args: ("%3", "123", "started"),
            "in_pane": caller_in_pane,
        }), patch.object(acknowledge.__globals__["time"], "time", return_value=100):
            with self.assertRaises(TRANSITION["TransitionError"]):
                acknowledge(self.root, state, "watcher", [], challenge)
            self.assertFalse(proof.exists())
            caller_in_pane.return_value = True
            with self.assertRaises(TRANSITION["TransitionError"]):
                acknowledge(self.root, state, "watcher", [], "b" * 32)
            self.assertFalse(proof.exists())
            state["replacements"]["watcher"]["expires_at"] = 100
            with self.assertRaises(TRANSITION["TransitionError"]):
                acknowledge(self.root, state, "watcher", [], challenge)
            self.assertFalse(proof.exists())
            state["replacements"]["watcher"]["expires_at"] = 200
            acknowledge(self.root, state, "watcher", [], challenge)
            with self.assertRaises(TRANSITION["TransitionError"]):
                acknowledge(self.root, state, "watcher", [], challenge)
        self.assertEqual(TRANSITION["read_record"](proof), {
            "pane": "%3", "pid": "123", "started": "started", "challenge": digest, "native_id": None,
        })

    def test_detector_and_its_children_are_omitted_from_watcher_termination(self):
        process = TRANSITION["CONTROL"]["Process"]
        uid = os.getuid()
        table = {30: process(1, uid, "a", False), 31: process(30, uid, "b", False),
                 32: process(31, uid, "c", False), 33: process(30, uid, "d", False)}
        processes = SimpleNamespace(table=table, targets={30: "a", 31: "b", 32: "c", 33: "d"},
                                    protected=set())
        factory = SimpleNamespace(
            watcher_fields=Mock(return_value={"running": True, "pid": 31}),
            Services=Mock(),
        )
        protect = TRANSITION["protect_detector"]
        with patch.dict(protect.__globals__, {"coordinator_module": lambda _root, _name: factory}):
            protect(self.root, processes)
        self.assertEqual(processes.targets, {30: "a", 33: "d"})
        self.assertEqual(processes.protected, {31, 32})

    def test_reopening_committed_team_refuses_disappeared_tmux_server(self):
        TRANSITION["write_record"](self.journal, {
            "id": OPERATION, "phase": "committed", "socket": str(self.root / "gone.sock"),
        })
        team = runpy.run_path(str(self.plugin / "team"))
        role = team["RoleSettings"]("claude", None, None)
        with self.assertRaisesRegex(team["StartupError"], "committed harness team could not be verified"):
            team["setup_team"](self.root, ["project"], role, role)

    def test_reopening_committed_team_refuses_missing_watcher_pane(self):
        verify = TRANSITION["verify_committed_team"]
        operation = {"id": OPERATION, "phase": "committed"}
        folder = TRANSITION["private_dir"](self.root, operation)
        folder.mkdir(mode=0o700, exist_ok=True)
        for role in ("orchestrator", "watcher"):
            TRANSITION["write_record"](folder / f"{role}.json", {"role": role})
        def validate(_root, _operation, _role, row, _ready):
            if row is None:
                raise TRANSITION["TransitionError"](TRANSITION["IDENTITY_ERROR"])
        with patch.dict(verify.__globals__, {
            "verify_team": Mock(), "verify_readiness": validate,
            "window_pane": lambda _operation, role: [] if role == "orchestrator" else None,
        }):
            with self.assertRaises(TRANSITION["TransitionError"]):
                verify(self.root, operation)

    def test_source_session_is_proven_from_the_verified_pane(self):
        verify = TRANSITION["source_session"]
        pane_identity = "$1|100|1000|120|token|token|orchestrator|120"
        operation = {"sources": {"orchestrator": {"pane": "%12", "identity": pane_identity}}}
        source_id = Mock(return_value="3b8c2f64-c2dc-4467-9316-a7122a741ef5")
        with patch.dict(verify.__globals__, {
            "tmux": Mock(return_value=pane_identity + "|0"),
            "transition_identity": lambda _root: {"source_id": source_id},
        }):
            self.assertEqual(verify(self.root, operation, None, "claude"), source_id.return_value)
        source_id.assert_called_once_with(self.root, "claude", 120, pane="%12")

    def fake_claude_path(self, *, require_trust=False):
        fake = self.root / "claude"
        fake.write_text(f"#!{sys.executable}\n" + """import json, os, select, shlex, subprocess, sys, time
args = sys.argv[1:]
if args == ["--help"]:
    print("--model --effort --session-id")
    sys.exit(0)
if "--print" in args:
    if sys.stdin.read():
        print("Проверка на наблюдателя")
    sys.exit(0)
""" + ("""assert sys.stdin.isatty()
print("Trust canary workspace?", flush=True)
assert select.select([sys.stdin], [], [], 10)[0]
assert input() == "trust"
""" if require_trust else "") + """
session = args[args.index("--session-id") + 1]
settings = json.loads(args[args.index("--settings") + 1])
hook = settings["hooks"]["SessionStart"][0]["hooks"][0]["command"]
subprocess.run(shlex.split(hook), text=True, check=True, input=json.dumps({
    "session_id": session, "cwd": os.getcwd(), "hook_event_name": "SessionStart",
}))
prompt = args[-1]
command = prompt.split("readiness command: ", 1)[1].split(". Retry", 1)[0]
subprocess.run(shlex.split(command), check=True)
time.sleep(10)
""")
        fake.chmod(0o700)
        path = str(self.root) + os.pathsep + os.environ["PATH"]
        return path

    @unittest.skipUnless(shutil.which("tmux"), "tmux unavailable")
    def test_interactive_claude_canary_proves_native_readiness_in_real_tmux(self):
        scripts = Path(".agents/skills/mailbox-orchestrator/scripts")
        (self.root / scripts).mkdir(parents=True)
        shutil.copy2(PLUGIN.parent / scripts / "coordinator_action.py", self.root / scripts)
        path = self.fake_claude_path(require_trust=True)
        output = StringIO()

        def trust_canary():
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                attach = next((line for line in output.getvalue().splitlines()
                               if line.startswith("tmux -S ")), "")
                if attach:
                    args = shlex.split(attach)
                    self.assertEqual(args[:2], ["tmux", "-S"])
                    self.assertEqual(args[3:], ["attach-session", "-t", "mailbox-canary"])
                    socket = Path(args[2])
                    self.assertEqual(socket.parent.parent, Path("/tmp").resolve())
                    self.assertTrue(socket.parent.name.startswith("mailbox-tx-"))
                    self.assertEqual(socket.name, "tmux.sock")
                    client = args[:3]
                    target = "=mailbox-canary:canary"
                    pane = subprocess.run([*client, "capture-pane", "-p", "-t", target],
                                          capture_output=True, text=True, timeout=2, check=True)
                    if "Trust canary workspace?" in pane.stdout:
                        subprocess.run([*client, "send-keys", "-t", target, "trust", "Enter"],
                                       timeout=2, check=True)
                        return
                time.sleep(0.02)
            self.fail("Fake provider did not prompt for trust in the advertised tmux pane.")

        with patch.dict(os.environ, {"PATH": path}), redirect_stdout(output), ThreadPoolExecutor() as threads:
            operator = threads.submit(trust_canary)
            TRANSITION["probe_coordinator"](self.root, {
                "harness": "claude", "model": "fixture-model", "effort": "high",
            }, {"PATH": path})
            operator.result()

    @unittest.skipUnless(shutil.which("tmux"), "tmux unavailable")
    def test_real_two_role_cutover_preserves_worker_detector_stable_identity_and_hold(self):
        scripts = Path(".agents/skills/mailbox-orchestrator/scripts")
        shutil.copytree(PLUGIN.parent / scripts, self.root / scripts, ignore=shutil.ignore_patterns(
            "__pycache__", "test_*.py"))
        self.enterContext(patch.dict(sys.modules))
        for module in (self.root / scripts).glob("*.py"):
            sys.modules.pop(module.stem, None)
        arguments = [sys.executable, "-c", """import fcntl, json, os, sys, time
with open(sys.argv[1], 'w') as stream:
    fcntl.flock(stream, fcntl.LOCK_EX)
    json.dump({'pid': os.getpid(), 'dashboard_url': 'http://127.0.0.1:17171'}, stream)
    stream.flush()
    print(os.getpid(), flush=True)
    time.sleep(60)
""", str(self.root / ".watch-factory.lock")]
        detector = subprocess.Popen(arguments, stdout=subprocess.PIPE, text=True)
        def stop_detector():
            detector.terminate()
            detector.communicate(timeout=5)
        self.addCleanup(stop_detector)
        self.assertEqual(int(detector.stdout.readline()), detector.pid)
        path = self.fake_claude_path()
        socket = self.root / "isolated-tmux.sock"
        operation = {"socket": str(socket), "id": OPERATION}
        tmux = TRANSITION["tmux"]
        team_api = runpy.run_path(str(self.plugin / "team"))
        name = team_api["session_name"](self.root)
        session = tmux(operation, "-f", "/dev/null", "new-session", "-d", "-P", "-F",
                       "#{session_id}", "-s", name, "-n", "worker", "sleep", "60")
        self.addCleanup(tmux, operation, "kill-server", check=False)
        control = TRANSITION["CONTROL"]
        control["remember_socket"](self.root, str(socket))
        worker = tmux(operation, "display-message", "-p", "-t", session, "#{pane_id}")
        worker_pid = tmux(operation, "display-message", "-p", "-t", worker, "#{pane_pid}")
        token = "a" * 32
        tmux(operation, "set-option", "-t", session, "@mailbox_team_token", token, ";",
             "set-option", "-t", session, "@copilot_projects", "project,project+2", ";",
             "set-option", "-p", "-t", worker, "@copilot_route", "project", ";",
             "set-option", "-p", "-t", worker, "@mailbox_initial_pid", worker_pid, ";",
             "set-option", "-p", "-t", worker, "@mailbox_pane_token", token)
        worker_identity = tmux(operation, "display-message", "-p", "-t", worker, control["IDENTITY"])
        added_worker = tmux(operation, "new-window", "-d", "-P", "-F", "#{pane_id}", "-n", "project+3",
                            "-t", session + ":", "sleep", "60")
        added_pid = tmux(operation, "display-message", "-p", "-t", added_worker, "#{pane_pid}")
        tmux(operation, "set-option", "-p", "-t", added_worker, "@mailbox_root", str(self.root), ";",
             "set-option", "-p", "-t", added_worker, "@mailbox_agent_pid", added_pid)
        added_identity = tmux(operation, "display-message", "-p", "-t", added_worker, control["AGENT_IDENTITY"])
        for role in ("orchestrator", "watcher"):
            pane = tmux(operation, "new-window", "-d", "-P", "-F", "#{pane_id}", "-n", role,
                        "-t", session + ":", "sleep", "60")
            pid = tmux(operation, "display-message", "-p", "-t", pane, "#{pane_pid}")
            if role == "watcher":
                tmux(operation, "set-option", "-p", "-t", pane, "@mailbox_root", str(self.root), ";",
                     "set-option", "-p", "-t", pane, "@mailbox_agent_pid", pid)
            else:
                tmux(operation, "set-option", "-p", "-t", pane, "@copilot_route", "orchestrator", ";",
                     "set-option", "-p", "-t", pane, "@mailbox_initial_pid", pid, ";",
                     "set-option", "-p", "-t", pane, "@mailbox_pane_token", token)
        identify = TRANSITION["identify"]
        with patch.dict(identify.__globals__, {"in_pane": Mock(return_value=True)}):
            identified = identify(self.root, None)
        self.assertEqual(identified["worker_identities"], {worker: worker_identity})
        self.assertEqual(identified["agent_worker_identities"], {added_worker: added_identity})
        operation.update(identified)
        tmux(operation, "set-option", "-p", "-t", added_worker, "@mailbox_root", str(self.root / "other"))
        with self.assertRaises(TRANSITION["TransitionError"]):
            TRANSITION["verify_team"](self.root, operation)
        tmux(operation, "set-option", "-p", "-t", added_worker, "@mailbox_root", str(self.root))
        stable, native = "3b8c2f64-c2dc-4467-9316-a7122a741ef4", "3b8c2f64-c2dc-4467-9316-a7122a741ef5"
        registration = {"role": "orchestrator", "session_id": stable, "working_directory": str(self.root),
                        "host": "Claude Code"}
        source = self.root / "sessions/orchestrator.json"
        source.parent.mkdir()
        source.write_text(json.dumps(registration))
        settings = {"harness": "claude", "model": "fixture-model", "effort": "high"}
        checkpoint_folder = self.root / "reports/.watcher-transition"
        checkpoint_folder.mkdir(parents=True, mode=0o700)
        TRANSITION["write_record"](checkpoint_folder / "legacy.json", {
            "slot": "2026-12-16T11:45:00Z", "opened": [], "resolved": [],
        })
        operation.update({
            "phase": "held", "projects": [], "session": session, "token": "a" * 32,
            "session_identity": tmux(operation, "display-message", "-p", "-t", session,
                                     control["SESSION_IDENTITY"]),
                        "legacy_watcher": True, "launch_environment": {"PATH": path},
            "replacements": {role: {"window": f"replacement-{role}", "settings": settings,
                                    "claude_id": native if role == "orchestrator" else None}
                             for role in ("orchestrator", "watcher")},
            "coordinator_endpoint": stable, "coordinator_host": "claude",
            "coordinator_prior_hold": "paused",
            "coordinator_source_registration": "sessions/orchestrator.json",
            "coordinator_source_record": registration,
        })
        TRANSITION["private_dir"](self.root, operation).mkdir(mode=0o700)
        TRANSITION["write_record"](self.journal, operation)
        runner = self.root / scripts / "status_round_runner.py"
        self.addCleanup(subprocess.run, [sys.executable, str(runner), "--root", str(self.root), "stop"],
                        capture_output=True, timeout=10)
        with patch.object(sys, "path", [str(PLUGIN), *sys.path]):
            TRANSITION["cli"](self.root, ["--transition-controller", OPERATION])
        committed = TRANSITION["read_operation"](self.root)
        self.assertEqual(committed["phase"], "committed")
        after = tmux(operation, "display-message", "-p", "-t", worker, control["IDENTITY"])
        self.assertTrue(after)
        self.assertEqual(after, worker_identity)
        self.assertEqual(tmux(operation, "display-message", "-p", "-t", added_worker, control["AGENT_IDENTITY"]),
                         added_identity)
        self.assertIsNone(detector.poll())
        current = json.loads(source.read_text())
        self.assertEqual((current["session_id"], current["agent_id"]), (native, stable))
        coordinator = TRANSITION["coordinator"](self.root)
        self.assertEqual(coordinator["work_wake"].control_state(self.root, stable), "paused")
        TRANSITION["verify_committed_team"](self.root, committed)
        watcher_pane = committed["replacements"]["watcher"]["pane"]
        deadline = time.monotonic() + 5
        while True:
            output = tmux(operation, "capture-pane", "-p", "-t", watcher_pane)
            if "Проверка на наблюдателя" in output:
                break
            if time.monotonic() >= deadline:
                self.fail(f"Watcher pane did not render the fixture report: {output}")
            time.sleep(0.05)

        active = control["managed_team"](self.root)
        self.assertIsNotNone(active)
        control["stop_managed"](self.root, active, role="project")
        active = control["managed_team"](self.root)
        self.assertNotIn("project", active["panes"])
        with patch.dict(identify.__globals__, {"in_pane": Mock(return_value=True)}):
            next_transition = identify(self.root, committed)
        self.assertEqual(next_transition["worker_identities"], {})
        self.assertEqual(next_transition["agent_worker_identities"], {added_worker: added_identity})
        TRANSITION["verify_committed_team"](self.root, committed)
        (self.root / "projects.json").write_text(json.dumps({"projects": [
            {"id": "project", "working_directory": str(self.root)},
        ]}))
        role_settings = team_api["RoleSettings"]("claude", "fixture-model", "high")
        reconnect = team_api["setup_team"](self.root, ["project", "project"], role_settings, role_settings,
                                           attach_target=True)
        self.assertEqual(reconnect[:2], (str(socket), committed["coordinator_pane"]))
        control["stop_managed"](self.root, active)
        self.assertIsNone(TRANSITION["read_operation"](self.root))
        self.assertFalse(source.exists())
        history = TRANSITION["private_dir"](self.root, committed)
        self.assertEqual(TRANSITION["read_record"](history / "retired-registration.json"), current)
        self.assertEqual(TRANSITION["read_record"](history / "retired-operation.json")["phase"], "stopping")

    def transition_options(self, *, watcher_model="fixture-watcher"):
        return ["transition", "--orchestrator-harness", "claude",
                "--orchestrator-model", "fixture-coordinator", "--orchestrator-effort", "high",
                "--watcher-harness", "codex", "--watcher-model", watcher_model,
                "--watcher-effort", "medium"]

    def test_begin_pins_separate_role_settings_before_controller_launch(self):
        begin = TRANSITION["begin"]
        checkpoint = Mock(return_value={"coordinator_endpoint": OPERATION})
        provider = Mock()
        canary = Mock()
        launch = Mock(side_effect=lambda root, operation_id: self.assertEqual(
            TRANSITION["read_operation"](root)["id"], operation_id,
        ))
        with patch.dict(os.environ, HARNESS_MAILBOX_CLAUDE_CHANNEL="1"), patch.dict(begin.__globals__, {
            "identify": Mock(return_value={"worker_identities": {"%1": "worker-identity"}}),
            "verify_team": Mock(),
            "watcher": lambda _root: {"probe": provider}, "probe_coordinator": canary,
            "coordinator": lambda _root: {"checkpoint": checkpoint}, "start_controller": launch,
            "action": lambda _root: nullcontext(),
        }), redirect_stdout(StringIO()) as output:
            TRANSITION["cli"](self.root, self.transition_options())
        operation = TRANSITION["read_operation"](self.root)
        self.assertEqual(output.getvalue().strip(), operation["id"])
        self.assertEqual(operation["launch_environment"]["HARNESS_MAILBOX_CLAUDE_CHANNEL"], "1")
        self.assertEqual(operation["phase"], "held")
        settings = {role: record["settings"] for role, record in operation["replacements"].items()}
        self.assertEqual(settings, {
            "orchestrator": {"harness": "claude", "model": "fixture-coordinator", "effort": "high"},
            "watcher": {"harness": "codex", "model": "fixture-watcher", "effort": "medium"},
        })
        self.assertEqual(operation["worker_identities"], {"%1": "worker-identity"})
        self.assertEqual(provider.call_count, 2)
        canary.assert_called_once_with(self.root, settings["orchestrator"], operation["launch_environment"])
        launch.assert_called_once_with(self.root, operation["id"])

    def test_begin_refuses_raw_provider_failure_before_writing_transition(self):
        begin = TRANSITION["begin"]
        launch = Mock()
        with patch.dict(begin.__globals__, {
            "identify": Mock(return_value={}), "start_controller": launch,
            "watcher": lambda _root: {"probe": Mock(side_effect=OSError("private provider error"))},
        }):
            with self.assertRaises(TRANSITION["TransitionError"]) as caught:
                TRANSITION["cli"](self.root, self.transition_options())
        self.assertEqual(str(caught.exception), "The installed provider could not verify the requested role settings.")
        self.assertFalse(self.journal.exists())
        launch.assert_not_called()

    def test_recovery_refuses_stopping_journal_with_a_still_live_process(self):
        table = TRANSITION["CONTROL"]["read_process_table"]()
        operation = {"id": OPERATION, "phase": "stopping",
                     "stop_intent": {str(os.getpid()): table[os.getpid()].start}}
        TRANSITION["write_record"](self.journal, operation)
        with self.assertRaisesRegex(TRANSITION["TransitionError"], "previous team is still running"):
            TRANSITION["cli"](self.root, ["transition-resume", OPERATION])
        self.assertEqual(TRANSITION["read_operation"](self.root), operation)

    def test_already_retired_stop_resume_reports_result_without_recreating_journal(self):
        operation = {"id": OPERATION, "phase": "stopping"}
        history = TRANSITION["private_dir"](self.root, operation)
        history.mkdir(mode=0o700, exist_ok=True)
        TRANSITION["write_record"](history / "retired-operation.json", operation)
        with redirect_stdout(StringIO()) as output:
            TRANSITION["cli"](self.root, ["transition-resume", OPERATION])
        self.assertEqual(output.getvalue().strip(), f"{OPERATION} retired")
        self.assertFalse(self.journal.exists())

    def test_resume_held_operation_launches_controller_using_existing_uuid(self):
        state = {"id": OPERATION, "phase": "held", "projects": ["fixture"]}
        TRANSITION["write_record"](self.journal, state)
        launch = Mock()
        cli = TRANSITION["cli"]
        with patch.dict(cli.__globals__, {"start_controller": launch}), redirect_stdout(StringIO()) as output:
            cli(self.root, ["transition-resume", OPERATION])
        self.assertEqual(output.getvalue().strip(), OPERATION)
        launch.assert_called_once_with(self.root, OPERATION)
        self.assertEqual(TRANSITION["read_operation"](self.root), state)

    def bootstrap_tokens(self, role):
        challenge = "b" * 32
        digest = hashlib.sha256(challenge.encode("ascii")).hexdigest()
        settings = {"harness": "claude", "model": "fixture", "effort": "high"}
        operation = {"id": OPERATION, "phase": "held", "projects": ["project"],
                     "launch_environment": {"PATH": "/fixture-path"},
                     "replacements": {role: {"challenge": digest, "expires_at": 200,
                                              "settings": settings, "claude_id": OPERATION}}}
        folder = TRANSITION["private_dir"](self.root, operation)
        folder.mkdir(mode=0o700, exist_ok=True)
        TRANSITION["write_record"](self.journal, operation)
        read, write = os.pipe()
        try:
            os.write(write, challenge.encode("ascii"))
        finally:
            os.close(write)
        original_open = os.open

        def open_path(path, *args, **kwargs):
            if path == folder / f"{role}.fifo":
                return read
            return original_open(path, *args, **kwargs)

        boundaries = {"window_pane": Mock(return_value=["fixture-row"]),
                      "validate_reserved": Mock(return_value=("%1", "123", "started")),
                      "in_pane": Mock(return_value=True), "tmux": Mock()}
        return operation, challenge, settings, boundaries, open_path

    def test_watcher_standby_does_not_report_until_commit_after_fifo_ack(self):
        operation, _, settings, boundaries, open_path = self.bootstrap_tokens("watcher")
        standby = Mock()
        boundaries["watcher"] = lambda _root: {"standby": standby}
        sleeper = Mock()

        def commit_after_first_poll(_delay):
            standby.assert_not_called()
            self.assertTrue((TRANSITION["private_dir"](self.root, operation) / "watcher.json").exists())
            TRANSITION["write_record"](self.journal, {**operation, "phase": "committed"})

        sleeper.side_effect = commit_after_first_poll
        bootstrap = TRANSITION["bootstrap"]
        with patch.dict(bootstrap.__globals__, boundaries), \
                patch.object(os, "open", side_effect=open_path), patch.object(time, "time", return_value=100), \
                patch.object(time, "sleep", sleeper), patch.dict(os.environ):
            bootstrap(self.root, OPERATION, "watcher")
        sleeper.assert_called_once_with(0.25)
        standby.assert_called_once_with(self.root, settings)

    def test_orchestrator_bootstrap_passes_exact_settings_and_uses_stored_path(self):
        _, challenge, _, boundaries, open_path = self.bootstrap_tokens("orchestrator")
        args, environments = [], []

        def start(**_kwargs):
            args.extend(sys.argv)
            environments.append(os.environ["PATH"])

        launcher = Mock(side_effect=start)
        bootstrap = TRANSITION["bootstrap"]
        with patch.dict(bootstrap.__globals__, boundaries), \
                patch.object(os, "open", side_effect=open_path), patch.object(time, "time", return_value=100), \
                patch.object(runpy, "run_path", return_value={"main": launcher}), \
                patch.dict(os.environ), patch.object(sys, "argv", []):
            bootstrap(self.root, OPERATION, "orchestrator")
        self.assertEqual(args[1:], ["orchestrator", "--harness", "claude", "--model", "fixture",
                                    "--reasoning-effort", "high", "--project", "project"])
        self.assertEqual(environments, ["/fixture-path"])
        launched = launcher.call_args.kwargs
        self.assertTrue(launched["managed"])
        self.assertEqual(launched["transition_claude_id"], OPERATION)
        self.assertIn(f"transition-ready {OPERATION} {challenge}", launched["transition_prompt"])

    def test_expired_bootstrap_does_not_run_provider(self):
        _, _, _, boundaries, open_path = self.bootstrap_tokens("orchestrator")
        bootstrap = TRANSITION["bootstrap"]
        with patch.dict(bootstrap.__globals__, boundaries), \
                patch.object(os, "open", side_effect=open_path), patch.object(time, "time", return_value=200), \
                patch.object(runpy, "run_path") as launch:
            with self.assertRaises(TRANSITION["TransitionError"]):
                bootstrap(self.root, OPERATION, "orchestrator")
        launch.assert_not_called()

    def test_launch_attestation_checks_native_flags_and_refuses_duplicate_model(self):
        for harness, options in (
            ("claude", ["--effort", "high", "--session-id", OPERATION]),
            ("codex", ["-c", 'model_reasoning_effort="high"']),
            ("copilot", ["--reasoning-effort", "high"]),
        ):
            with self.subTest(harness=harness):
                settings = {"harness": harness, "model": "fixture", "effort": "high"}
                replacements = {"orchestrator": {"settings": settings, "challenge": "fixture-proof",
                                                   "claude_id": OPERATION}}
                operation = {"id": OPERATION, "replacements": replacements}
                folder = TRANSITION["private_dir"](self.root, operation)
                folder.mkdir(mode=0o700, exist_ok=True)
                attest = TRANSITION["attest_launch"]
                pid = str(os.getpid())
                valid = [harness, "--model", "fixture", *options]
                with patch.dict(attest.__globals__, {
                    "window_pane": Mock(return_value=["fixture-row"]),
                    "validate_reserved": Mock(return_value=("%1", pid, "started")),
                }):
                    attest(self.root, operation, valid)
                    ready = {"pane": "%1", "pid": pid, "started": "started"}
                    TRANSITION["verify_attestation"](self.root, operation, ready)
                    with self.assertRaises(TRANSITION["TransitionError"]):
                        attest(self.root, operation, [*valid, "--model", "unknown"])
                    with self.assertRaises(TRANSITION["TransitionError"]):
                        TRANSITION["verify_attestation"](self.root, operation, {**ready, "pid": "0"})

    def test_readiness_command_requires_proven_native_session_before_ack(self):
        ready = TRANSITION["ready_from_provider"]
        state = {"id": OPERATION, "replacements": {"orchestrator": {"settings": {"harness": "claude"}}}}
        pane = ["name", "%1", "91", "0", "bootstrap"]
        native = Mock(side_effect=[None, OPERATION])
        ack = Mock()
        with patch.dict(ready.__globals__, {"window_pane": Mock(return_value=pane),
                                            "native_id": native, "acknowledge": ack}):
            with self.assertRaises(TRANSITION["TransitionError"]):
                ready(self.root, state, "challenge")
            ack.assert_not_called()
            ready(self.root, state, "challenge")
        ack.assert_called_once_with(self.root, state, "orchestrator", pane, "challenge", OPERATION)

    def test_codex_readiness_uses_the_calling_native_thread(self):
        ready = TRANSITION["ready_from_provider"]
        state = {"id": OPERATION, "replacements": {"orchestrator": {"settings": {"harness": "codex"}}}}
        pane = ["name", "%1", "91", "0", "bootstrap"]
        native = Mock(return_value=OPERATION)
        ack = Mock()
        with patch.dict(ready.__globals__, {"window_pane": Mock(return_value=pane),
                                            "native_id": native, "acknowledge": ack}), \
                patch.dict(os.environ, {"CODEX_THREAD_ID": ""}):
            with self.assertRaises(TRANSITION["TransitionError"]):
                ready(self.root, state, "challenge")
            native.assert_not_called()
            ack.assert_not_called()
            os.environ["CODEX_THREAD_ID"] = OPERATION
            ready(self.root, state, "challenge")
        native.assert_called_once_with(self.root, state, "91", expected_codex_id=OPERATION)
        ack.assert_called_once_with(self.root, state, "orchestrator", pane, "challenge", OPERATION)

    def test_retire_unacknowledged_standby_kills_only_verified_reserved_pane(self):
        retire = TRANSITION["retire_standby"]
        pane_identity = "$1|100|1000|120|token|token|orchestrator|120"
        process = Mock()
        tmux = Mock(side_effect=[pane_identity, ""])
        with patch.dict(retire.__globals__, {
            "validate_reserved": Mock(return_value=("%1", "120", "started")),
            "tmux": tmux, "lock_at": Mock(return_value=nullcontext()),
            "CONTROL": {**TRANSITION["CONTROL"], "read_process_table": Mock(return_value={}),
                        "TeamProcesses": Mock(return_value=process)},
        }):
            retire(self.root, {"id": OPERATION}, "orchestrator", ["fixture-row"])
        process.terminate.assert_called_once_with()
        cmd = tmux.call_args.args
        self.assertIn("%1", str(cmd))
        self.assertIn(pane_identity, str(cmd))

    def test_commit_status_contains_existing_stable_endpoint(self):
        operation = {"id": OPERATION, "phase": "committed", "coordinator_endpoint": OPERATION}
        TRANSITION["write_record"](self.journal, operation)
        with redirect_stdout(StringIO()) as output:
            TRANSITION["cli"](self.root, ["transition-status"])
        self.assertEqual(output.getvalue().strip(), f"{OPERATION} committed {OPERATION}")

    def test_cli_rejects_raw_argument_values_with_fixed_message(self):
        with patch("sys.stderr", new_callable=StringIO) as stderr:
            with self.assertRaises(SystemExit) as stopped:
                TRANSITION["cli"](self.root, ["transition-resume", "some secret"])
        self.assertEqual(stopped.exception.code, 2)
        self.assertEqual(stderr.getvalue(), "Invalid harness transition arguments. See --help.\n")

    def test_channel_canary_launches_with_exact_identity_and_proves_fifo_readiness(self):
        scripts = Path(".agents/skills/mailbox-orchestrator/scripts")
        (self.root / scripts).mkdir(parents=True)
        shutil.copy2(PLUGIN.parent / scripts / "coordinator_action.py", self.root / scripts)
        settings = {"harness": "claude", "model": "fixture", "effort": "high"}
        environment = {"HARNESS_MAILBOX_CLAUDE_CHANNEL": "1"}
        process = SimpleNamespace(ppid=123, uid=os.getuid(), zombie=False, start="pinned")
        calls = []
        rows = []
        workers = []
        control = TRANSITION["CONTROL"]

        def provider(root, operation, row):
            folder = TRANSITION["private_dir"](root, operation)
            with (folder / "orchestrator.fifo").open() as fifo:
                challenge = fifo.read()
            session = operation["replacements"]["orchestrator"]["claude_id"]
            TRANSITION["attest_launch"](root, operation, [
                "claude", "--model", "fixture", "--effort", "high", "--session-id", session,
            ])
            TRANSITION["write_record"](TRANSITION["proof_path"](root, operation), {
                "session_id": session, "cwd": str(root), "pane_pid": str(os.getpid()),
            })
            TRANSITION["acknowledge"](root, operation, "orchestrator", row, challenge, session)

        def tmux(operation, *args, **kwargs):
            calls.append(args)
            if "new-session" in args:
                return "$1"
            if args[0] == "display-message":
                return "fixture|123|0|team"
            if args[0] == "list-panes":
                return "\n".join(rows)
            if args[0] == "new-window":
                root = Path(operation["socket"]).parent
                row = ["canary", "%7", str(os.getpid()), "0", shlex.join(args[-4:])]
                rows.append("|".join(row))
                workers.append(pool.submit(provider, root, operation, row))
            return ""

        probe = TRANSITION["probe_coordinator"]
        with (ThreadPoolExecutor() as pool, patch.dict(os.environ, TMUX_PANE="%7"),
              patch.dict(control, read_process_table=lambda: {os.getpid(): process},
                         ancestors=lambda *_: {os.getpid()}),
              patch.dict(probe.__globals__, tmux=tmux),
              patch("subprocess.run", return_value=SimpleNamespace(stdout="--model --effort --session-id")),
              redirect_stdout(StringIO()) as output):
            probe(self.root, settings, environment)
            workers[0].result()
        window, = [args for args in calls if args[0] == "new-window"]
        self.assertIn("HARNESS_MAILBOX_CLAUDE_CHANNEL=1", window)
        self.assertIn("attach-session", output.getvalue())
        self.assertEqual(calls[-1], ("kill-server",))

    def test_committed_listener_registration_is_retired_only_after_verified_stop(self):
        operation = dict(id=OPERATION, phase="committed", socket="fixture", session="$1",
                         session_identity="session|123|0|team", coordinator_endpoint=OPERATION,
                         coordinator_native_id=OPERATION, coordinator_source_registration="sessions/orchestrator.json",
                         replacements={})
        folder = TRANSITION["private_dir"](self.root, operation)
        folder.mkdir(mode=0o700)
        registration = self.root / operation["coordinator_source_registration"]
        registration.parent.mkdir()
        record = dict(role="orchestrator", agent_id=OPERATION, session_id=OPERATION, transition_id=OPERATION)
        TRANSITION["write_record"](registration, record)
        table = {123: SimpleNamespace(start="server-start", zombie=False)}
        rows = []
        for pid, role in enumerate(TRANSITION["ROLES"], 301):
            fields = dict(pane=f"%{pid}", pid=str(pid), started=f"start-{pid}", challenge="proof")
            table[pid] = SimpleNamespace(ppid=123, uid=os.getuid(), zombie=False, start=fields["started"])
            operation["replacements"][role] = dict(fields, window=role)
            command = shlex.join([str(self.plugin / "team"), "--transition-bootstrap", OPERATION, role])
            rows.append("|".join([role, fields["pane"], str(pid), "0", command]))
            TRANSITION["write_record"](folder / f"{role}.json", fields)
        processes = Mock()
        processes.below_panes.return_value = SimpleNamespace(table=table, server_pid=123, targets={})
        api = {"stop_runner": Mock(), "status_round": SimpleNamespace(
            receive=SimpleNamespace(envelope=TRANSITION["read_record"]))}
        control = TRANSITION["CONTROL"]

        def tmux(state, command, *args):
            if command == "display-message":
                return state["session_identity"]
            if command == "list-panes":
                return "\n".join(rows)
            return "other-team"

        stop = TRANSITION["record_stop_intent"]
        team = {key: operation[key] for key in ["session_identity", "socket"]}
        with (patch.dict(control, TeamProcesses=processes, read_process_table=lambda: table, verify_socket=Mock()),
              patch.dict(stop.__globals__, tmux=tmux, coordinator=lambda _: api, action=lambda _: nullcontext(),
                         native_id=lambda *_: OPERATION), redirect_stdout(StringIO()) as output):
            stop(self.root, operation, team)
            self.assertEqual(TRANSITION["read_operation"](self.root)["phase"], "stopping")
            with self.assertRaises(TRANSITION["TransitionError"]):
                TRANSITION["cli"](self.root, ["transition-resume", OPERATION])
            self.assertTrue(registration.exists())
            table.clear()
            TRANSITION["cli"](self.root, ["transition-resume", OPERATION])
            self.assertFalse(registration.exists())
            self.assertFalse(self.journal.exists())
            self.assertEqual(TRANSITION["read_record"](folder / "retired-registration.json"), record)
            self.assertIn(f"{OPERATION} retired", output.getvalue())

    def test_listener_source_is_verified_before_replacing_processes(self):
        control = TRANSITION["CONTROL"]
        identities = {"%1": "session|123|pane|301", "%2": "session|123|pane|302"}
        team = dict(socket="fixture", session="$1", session_identity="session|123|0|team",
                    token="synthetic", projects=["sample+2"], can_stop=True,
                    panes={"orchestrator": "%1", "sample": "%2"}, identities=identities,
                    agents={"%3": "session|123|pane|303"}, agent_windows={"%3": "watcher"})
        team["owned"] = team["panes"].copy()
        table = {pid: SimpleNamespace(ppid=123) for pid in (301, 302, 303)}
        process = Mock(targets={301: "start"}, agent_pids=set())
        identify = TRANSITION["identify"]
        views = {"$1": team["session_identity"], "%2": identities["%2"] + "|0",
                 "%1": identities["%1"], "%3": team["agents"]["%3"]}

        def tmux(_state, command, *args, **kwargs):
            if command == "display-message":
                return views[args[args.index("-t") + 1]]
            return ""

        with (patch.dict(os.environ, TMUX_PANE="%1"),
              patch.dict(control, managed_team=lambda _: team, read_process_table=lambda: table,
                         ancestors=lambda *_: {301}, TeamProcesses=Mock(return_value=process),
                         verify_socket=Mock(), agent_condition=Mock(return_value="fixture")),
              patch.dict(identify.__globals__, tmux=tmux, action=lambda _: nullcontext())):
            operation = identify(self.root, None)
            operation.update(id=OPERATION, phase="held")
            self.assertEqual(operation["worker_identities"], {"%2": identities["%2"]})
            TRANSITION["verify_team"](self.root, operation)
            views["%1"] = "changed"
            with self.assertRaises(TRANSITION["TransitionError"]):
                TRANSITION["stop_source"](self.root, operation, "orchestrator")
            process.terminate.assert_not_called()
            views["%1"] = identities["%1"]
            TRANSITION["stop_source"](self.root, operation, "orchestrator")
            process.terminate.assert_called_once()
            self.assertEqual(TRANSITION["read_operation"](self.root)["sources"]["orchestrator"]["pane"], "%1")

    def test_listener_can_resume_only_a_valid_current_transition(self):
        cli = TRANSITION["cli"]
        with redirect_stdout(StringIO()) as output, patch("subprocess.Popen") as launch:
            cli(self.root, ["transition-status"])
            self.assertIn("No harness transition", output.getvalue())
            state = {"id": OPERATION, "phase": "held", "coordinator_endpoint": OPERATION}
            TRANSITION["write_record"](self.journal, state)
            self.assertTrue(TRANSITION["transition_pending"](self.root))
            cli(self.root, ["transition-status"])
            self.assertIn(f"{OPERATION} held", output.getvalue())
            cli(self.root, ["transition-resume", OPERATION])
            self.assertEqual(launch.call_args.args[0][-2:], ["--transition-controller", OPERATION])
            state.update(phase="committed")
            TRANSITION["write_record"](self.journal, state)
            self.assertFalse(TRANSITION["transition_pending"](self.root))
            cli(self.root, ["transition-resume", OPERATION])
            launch.assert_called_once()
            self.assertIn(f"{OPERATION} committed", output.getvalue())
            with self.assertRaises(TRANSITION["TransitionError"]):
                cli(self.root, ["transition-ready", OPERATION, "challenge"])
            for record in [[], dict(state, phase="invalid")]:
                TRANSITION["write_record"](self.journal, record)
                with self.assertRaises(TRANSITION["TransitionError"]):
                    TRANSITION["transition_pending"](self.root)
            self.journal.chmod(0o644)
            with self.assertRaises(TRANSITION["TransitionError"]):
                TRANSITION["read_operation"](self.root)

    def test_listener_recovery_rechecks_private_scripts_and_registration(self):
        scripts = Path(".agents/skills/mailbox-orchestrator/scripts")
        shutil.copytree(PLUGIN.parent / scripts, self.root / scripts, ignore=shutil.ignore_patterns(
            "__pycache__", "test_*.py"))
        self.enterContext(patch.dict(sys.modules))
        self.enterContext(patch.object(sys, "path", sys.path.copy()))
        for module in (self.root / scripts).glob("*.py"):
            sys.modules.pop(module.stem, None)
        with TRANSITION["action"](self.root):
            operation = dict(id=OPERATION, coordinator_endpoint=OPERATION, coordinator_native_id=OPERATION,
                             coordinator_source_registration="sessions/orchestrator.json")
            folder = TRANSITION["private_dir"](self.root, operation)
            folder.mkdir(mode=0o700)
            source = self.root / operation["coordinator_source_registration"]
            source.parent.mkdir()
            record = dict(role="orchestrator", agent_id=OPERATION, session_id=OPERATION, transition_id=OPERATION)
            retire = TRANSITION["retire_registration"]
            with self.assertRaises(TRANSITION["TransitionError"]):
                retire(self.root, operation, folder)
            TRANSITION["write_record"](source, dict(record, role="worker"))
            with self.assertRaises(TRANSITION["TransitionError"]):
                retire(self.root, operation, folder)
            self.assertTrue(source.exists())
            TRANSITION["write_record"](source, record)
            retire(self.root, operation, folder)
            retire(self.root, operation, folder)
            self.assertEqual(TRANSITION["read_record"](folder / "retired-registration.json"), record)
            self.assertFalse(source.exists())

    def test_transition_holds_until_old_listener_and_server_are_gone(self):
        operation = dict(id=OPERATION, phase="stopping", stop_intent={"77": "old"},
                         session_identity="session|123|0|team", socket="fixture", stop_server_started="start")
        control = TRANSITION["CONTROL"]
        server = SimpleNamespace(zombie=False, start="start")
        with (patch.dict(control, verify_socket=Mock(side_effect=FileNotFoundError),
                         read_process_table=lambda: {123: server}),
              patch.object(time, "monotonic", side_effect=[0, 3])):
            with self.assertRaises(TRANSITION["TransitionError"]):
                TRANSITION["prove_stopped"](self.root, operation)
            server.start = "reused"
            with patch.object(time, "monotonic", return_value=4):
                TRANSITION["prove_stopped"](self.root, operation)
