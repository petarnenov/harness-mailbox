"""Probe provider settings and deliver transitioned watcher reports in its pane."""
import argparse
from datetime import datetime, timedelta, timezone
import importlib
import json
import os
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import tempfile
import time
import uuid

from team_control import tmux_client
from team_ui_data import models, valid_model_id

STATE = ("reports", ".watcher-transition")
LEGACY = "legacy.json"
CURSOR = "cursor.json"
FAILED = "Наблюдателят не успя да подготви отчет. Ще опита отново."
UNSUPPORTED = "The selected provider, model and reasoning effort could not be verified."
MAX_REPLY = 16384
MAX_EVENTS = 64


class WatcherError(RuntimeError):
    """Fixed watcher diagnostic."""


def provider_command(harness, model, effort):
    if any(value is not None and not valid_model_id(value) for value in (model, effort)):
        raise WatcherError(UNSUPPORTED)
    model_args = [] if model is None else ["--model", model]
    effort_args = [] if effort is None else ["--effort", effort]
    if harness == "claude":
        return ["claude", "--print", *model_args, *effort_args,
                "--tools", "", "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
                "--disable-slash-commands",
                "--setting-sources", "", "--settings", '{"disableAllHooks":true}',
                "--no-session-persistence"]
    if harness == "codex":
        effort_args = [] if effort is None else ["-c", "model_reasoning_effort=" + json.dumps(effort)]
        return ["codex", "exec", "--ignore-user-config", "--sandbox", "read-only",
                "--ephemeral", "--skip-git-repo-check", "--color", "never", *model_args,
                *effort_args, "-c", 'web_search="disabled"',
                "--disable", "shell_tool", "--disable", "apps", "-"]
    if harness == "copilot":
        return ["copilot", *model_args, *effort_args, "--silent", "--no-auto-update",
                "--disable-builtin-mcps", "--no-custom-instructions", "--sync-session=off",
                "--available-tools=ask_user", "--deny-tool=ask_user",
                "--deny-tool=read,write,shell", "--deny-url=*", "--prompt"]
    raise WatcherError(UNSUPPORTED)


def run_command(command, *, data=None, timeout):
    environment = {key: value for key, value in os.environ.items() if not key.startswith("HARNESS_MAILBOX_")}
    with tempfile.TemporaryDirectory() as workdir, tempfile.TemporaryFile() as output:
        with subprocess.Popen(command, cwd=workdir, env=environment, stdin=subprocess.PIPE, stdout=output,
                              stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                              start_new_session=True) as process:
            try:
                process.communicate(data, timeout=timeout)
            finally:
                if process.poll() is None:
                    stop_provider(process)
            if process.returncode:
                raise WatcherError(UNSUPPORTED)
        output.seek(0)
        raw = output.read(MAX_REPLY + 1)
    if len(raw) > MAX_REPLY:
        raise WatcherError(UNSUPPORTED)
    reply = raw.decode("utf-8").strip()
    if not reply or any(not char.isprintable() and char != "\n" for char in reply):
        raise WatcherError(UNSUPPORTED)
    return reply


def stop_provider(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()


def invoke(harness, model, effort, prompt, *, timeout=120):
    command = provider_command(harness, model, effort)
    if harness == "copilot":
        return run_command([*command, prompt], timeout=timeout)
    return run_command(command, data=prompt, timeout=timeout)


def probe(harness, model, effort):
    if model is None or effort is None:
        raise WatcherError(UNSUPPORTED)
    provider_command(harness, model, effort)
    try:
        version = run_command([harness, "--version"], timeout=8)
        if effort not in models(harness).get(model, []):
            raise WatcherError(UNSUPPORTED)
        marker = "MAILBOX-" + uuid.uuid4().hex
        if invoke(harness, model, effort, "Reply with exactly " + marker, timeout=60) != marker:
            raise WatcherError(UNSUPPORTED)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise WatcherError(UNSUPPORTED) from error
    return version


def detector_module(root):
    path = root / ".agents" / "skills" / "mailbox-orchestrator" / "scripts"
    sys.path.insert(0, str(path))
    try:
        return importlib.import_module("watch_factory")
    finally:
        sys.path.pop(0)


def state_path(root, filename):
    return root.joinpath(*STATE, filename)


def save_checkpoint(root, factory, slot, opened, resolved):
    if (factory.parse_slot(slot) is None or factory.parse_slot(slot) > factory.floor_to_slot(datetime.now(timezone.utc))
            or not all(factory.canonical_uuid(item) for item in opened + resolved)):
        raise WatcherError("The watcher checkpoint is invalid.")
    if not factory.publish_record(root, STATE, LEGACY, {"slot": slot, "opened": opened, "resolved": resolved}):
        raise WatcherError("A watcher checkpoint already exists.")


def checkpoint_request(root, pane, socket):
    factory = detector_module(root)
    if factory.read_record(root, state_path(root, LEGACY)) is None:
        command = shlex.join([sys.executable, str(Path(__file__).resolve()), "--root", str(root), "checkpoint"])
        prompt = (
            "Before watcher handoff, save your last fully reported UTC slot and the already reported opened/resolved IDs. "
            f"Only if the memory is complete, run {command} --slot SLOT with repeated --opened UUID and "
            "--resolved UUID as appropriate. If the memory is incomplete, leave the checkpoint absent."
        )
        client = tmux_client(socket)
        try:
            reporting_watcher = subprocess.run(
                [*client, "display-message", "-p", "-t", pane,
                 "#{==:#{@mailbox_reporting_watcher_pid},#{pane_pid}}"],
                capture_output=True, text=True, check=True, timeout=5,
            )
            if reporting_watcher.stdout.strip() == "1":
                return
            subprocess.run([*client, "send-keys", "-t", pane, "-l", prompt],
                           capture_output=True, check=True, timeout=5)
            subprocess.run([*client, "send-keys", "-t", pane, "Enter"],
                           capture_output=True, check=True, timeout=5)
        except (OSError, subprocess.SubprocessError):
            return
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if factory.read_record(root, state_path(root, LEGACY)) is not None:
                return
            time.sleep(0.25)


def detector_health(root, factory, now):
    services = factory.Services()
    newest = factory.newest_watch_run(root)
    stale = not newest or now - newest[0] > timedelta(minutes=30)
    running = factory.watcher_fields(root, services)["running"]
    if stale or not running:
        factory.command_start(root, argparse.Namespace(dashboard_url=factory.DEFAULT_DASHBOARD_URL), services)
    return {
        "stale": stale, "was_running": running,
        "unknown": bool(newest and newest[1].get("status") == "unknown"),
    }


def incident_entries(root, factory, since, until, excluded):
    entries = []
    for _, record in factory.records_in(root, factory.WATCH_RUN_FOLDER):
        moment = factory.parse_slot(record.get("slot"))
        if record.get("type") != "watch_run" or moment is None or not since < moment <= until:
            continue
        for kind in ("opened", "resolved"):
            ids = record.get(kind)
            if not isinstance(ids, list):
                continue
            for incident_id in ids:
                if not factory.canonical_uuid(incident_id) or incident_id in excluded[kind]:
                    continue
                incident = factory.read_incident(root, incident_id)
                if incident is not None:
                    entries.append({"id": incident_id, "detector": incident.detector, "event": kind,
                                    "since": incident.anomaly_since, "slot": factory.format_slot(moment)})
                    excluded[kind].add(incident_id)
    return entries


def event_key(entry):
    return [entry["slot"], entry["event"], entry["id"]]


def report_data(root, factory, cursor, now):
    slot = factory.floor_to_slot(now)
    legacy = factory.read_record(root, state_path(root, LEGACY))
    source = cursor if cursor is not None else legacy
    since = factory.parse_slot(source.get("watermark", source.get("slot"))) if source is not None else None
    newest = factory.newest_watch_run(root)
    watermark = min(slot, newest[0]) if newest else since or slot - timedelta(minutes=15)
    if since is not None:
        watermark = max(watermark, since)
    health = detector_health(root, factory, now)
    data = {"slot": factory.format_slot(slot), "health": health, "events": [], "unconfirmed": since is None,
            "watermark": factory.format_slot(watermark)}
    if since is None:
        data["unconfirmed_through"] = data["watermark"]
        unresolved = [
            {"id": item.id, "detector": item.detector, "since": item.anomaly_since}
            for item in factory.load_incidents(root) if not item.resolved
        ]
        data["currently_open"] = unresolved[:MAX_EVENTS]
        if len(unresolved) > MAX_EVENTS:
            data["additional_open_count"] = len(unresolved) - MAX_EVENTS
    else:
        excluded = {}
        for kind in ("opened", "resolved"):
            values = legacy.get(kind) if legacy else None
            excluded[kind] = {value for value in values if factory.canonical_uuid(value)} if isinstance(values, list) else set()
        events = sorted(incident_entries(root, factory, since, watermark, excluded), key=event_key)
        after = cursor.get("after_event") if cursor else None
        if after is not None:
            if not isinstance(after, list) or len(after) != 3 or not all(isinstance(item, str) for item in after):
                raise WatcherError(FAILED)
            events = [event for event in events if event_key(event) > after]
        data["events"] = events[:MAX_EVENTS]
        if len(events) > MAX_EVENTS:
            data["after_event"] = event_key(data["events"][-1])
            data["watermark"] = factory.format_slot(since)
            data["remaining_events"] = len(events) - MAX_EVENTS
    return data


def write_cursor(root, factory, cursor):
    folder = factory.ensure_directory(root, *STATE)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(cursor, handle, allow_nan=False)
            handle.flush()
            os.fsync(handle.fileno())
            temporary.replace(folder / CURSOR)
        finally:
            temporary.unlink(missing_ok=True)


def deliver(root, factory, report):
    slot, report_id = report.get("slot"), report.get("id")
    watermark = report.get("watermark")
    if (factory.parse_slot(slot) is None or factory.parse_slot(watermark) is None
            or report_id != publication_id(slot)
            or not isinstance(report.get("text"), str) or not report["text"]
            or len(report["text"]) > MAX_REPLY
            or any(not char.isprintable() and char != "\n" for char in report["text"])):
        raise WatcherError(FAILED)
    print(f"[{report_id}] {report['text']}", flush=True)
    cursor = {"slot": slot, "id": report_id, "watermark": watermark}
    if "after_event" in report:
        cursor["after_event"] = report["after_event"]
    write_cursor(root, factory, cursor)
    return cursor


def publication_id(slot):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "mailbox-watcher/" + slot))


def report_slot(root, settings, factory, now):
    slot = factory.format_slot(factory.floor_to_slot(now))
    cursor = factory.read_record(root, state_path(root, CURSOR))
    for name in factory.json_names(root.joinpath(*STATE)):
        # Dated immutable publications sort before the cursor and legacy files.
        if len(name) != 62:
            continue
        pending = factory.read_record(root, state_path(root, name))
        pending_slot = pending.get("slot") if pending is not None else None
        if factory.parse_slot(pending_slot) is None or pending_slot > slot:
            continue
        if cursor is None or str(cursor.get("slot")) < pending_slot:
            cursor = deliver(root, factory, pending)
    if cursor is not None:
        previous = factory.parse_slot(cursor.get("slot"))
        if previous is None:
            raise WatcherError(FAILED)
        if previous >= factory.parse_slot(slot):
            return
    report_id = publication_id(slot)
    filename = slot.replace(":", "-") + "." + report_id + ".json"
    path = state_path(root, filename)
    report = factory.read_record(root, path)
    if report is None:
        data = report_data(root, factory, cursor, now)
        payload = json.dumps(data, ensure_ascii=False, allow_nan=False)
        if len(payload) > 32768:
            raise WatcherError(FAILED)
        prompt = (
            "Summarize this monitoring data in Bulgarian. No tools. Use only these facts. "
            "Call out stale, stopped or unknown detection. If unconfirmed is true, report the current "
            "unresolved incident state and explicitly say reports from before the cutover were not confirmed. "
            "Mention additional_open_count or remaining_events when present. "
            "If nothing changed, give one short line. JSON monitoring data follows:\n" + payload
        )
        report = {"id": report_id, "slot": slot, "recorded_at": factory.format_timestamp(now),
                  "watermark": data["watermark"], "text": invoke(settings["harness"], settings["model"], settings["effort"], prompt)}
        if "after_event" in data:
            report["after_event"] = data["after_event"]
        factory.publish_record(root, STATE, filename, report)
        report = factory.read_record(root, path)
    if report is None or report.get("id") != report_id:
        raise WatcherError(FAILED)
    deliver(root, factory, report)


def stop_watcher(_signum, _frame):
    raise SystemExit(0)


def standby(root, settings):
    """Run periodic reports with the pane's watcher lock already held."""
    factory = detector_module(root)
    signal.signal(signal.SIGTERM, stop_watcher)
    signal.signal(signal.SIGHUP, stop_watcher)
    while True:
        now = datetime.now(timezone.utc)
        try:
            report_slot(root, settings, factory, now)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, factory.WatchError):
            print(FAILED, flush=True)
        boundary = factory.floor_to_slot(now) + timedelta(minutes=15)
        remaining = (boundary - datetime.now(timezone.utc)).total_seconds()
        time.sleep(max(0, remaining))


def main(argv=None):
    class Parser(argparse.ArgumentParser):
        def error(self, message):
            raise WatcherError("The watcher checkpoint arguments are invalid.")

    parser = Parser()
    parser.add_argument("--root", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    checkpoint = commands.add_parser("checkpoint")
    checkpoint.add_argument("--slot", required=True)
    checkpoint.add_argument("--opened", action="append", default=[])
    checkpoint.add_argument("--resolved", action="append", default=[])
    try:
        args = parser.parse_args(argv)
        root = args.root.resolve(strict=True)
        factory = detector_module(root)
        try:
            save_checkpoint(root, factory, args.slot, args.opened, args.resolved)
        except factory.WatchError as error:
            raise WatcherError("The watcher checkpoint could not be saved.") from error
    except (OSError, ValueError, RuntimeError, ImportError):
        print("The watcher checkpoint could not be saved.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
