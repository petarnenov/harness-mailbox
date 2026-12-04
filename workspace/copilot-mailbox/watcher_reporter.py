"""Bulgarian factory watcher terminal reporter for hosts without native scheduling."""
import json
import sys
import time
from datetime import timedelta
from pathlib import Path

WATCHER_SCRIPT = ".agents/skills/mailbox-orchestrator/scripts/watch_factory.py"


WATCHER_LABELS = {
    "status_runner_stale": ("Няма актуален статус цикъл", "потребителят или оркестраторът", "Липсва запис от статус цикъла в интервала за актуалност."),
    "worker_unresponsive": ("Работникът не отговаря", "оркестраторът", "Работникът не е отговорил на поне четири последователни статус цикъла."),
    "task_orphaned": ("Задача без собственик", "оркестраторът", "Има запис за задача без собственик."),
    "worker_blocked": ("Блокиран работник с въпрос", "оркестраторът", "Работникът е докладвал блокиране с въпрос към оркестратора."),
    "dispatch_refused": ("Отказано възлагане", "оркестраторът", "Последната проверка на възлагането е отказала изпълнение."),
    "dashboard_unreachable": ("Таблото е недостъпно", "потребителят", "Проверката на достъпността на таблото е неуспешна."),
    "gate_request_waiting": ("Заявка за решение чака поне 60 минути", "оркестраторът", "Заявка за решение остава без отговор поне 60 минути."),
    "telemetry_errors": ("Повишен брой грешки в телеметрията", "оркестраторът и потребителят", "Сесията е достигнала прага за брой и дял на грешките."),
}


def valid_resolution(watcher, root, item):
    record = watcher.read_record(root, root / "incidents" / item.id / "resolved.json")
    if record is None:
        return None
    identity = {"id": item.id, "type": "incident_resolved", "detector": item.detector,
                "subject": item.subject, "first_seen": item.first_seen, "anomaly_since": item.anomaly_since}
    if any(record.get(key) != value for key, value in identity.items()):
        return None
    end = watcher.parse_slot(record.get("resolved_at"))
    since = watcher.parse_slot(item.anomaly_since)
    first = watcher.parse_slot(item.first_seen)
    last = watcher.parse_slot(record.get("last_seen"))
    duration = record.get("duration_minutes")
    if (not all(moment is not None for moment in (end, since, first, last))
            or not since <= first <= last <= end or not watcher.is_count(duration)
            or duration != watcher.whole_minutes(item.anomaly_since, record["resolved_at"])):
        return None
    return record


def incident_report(watcher, root, opened, resolved):
    for item in watcher.load_incidents(root):
        if item.id in resolved or item.detector not in WATCHER_LABELS:
            continue
        if watcher.parse_slot(item.anomaly_since) > watcher.parse_slot(item.first_seen):
            continue
        label, owner, cause = WATCHER_LABELS[item.detector]
        # JSON escapes control characters; also escape non-printable Unicode
        # (including terminal formatting and bidirectional control characters).
        subject = "".join(char if char.isprintable() else ascii(char)[1:-1] for char in item.subject)
        details = {"идентификатор": item.id, "проблем": label, "обект": subject,
                   "от": item.anomaly_since}
        folder = root / "incidents" / item.id
        if item.id not in opened:
            print("Установен проблем:", json.dumps({
                **details, "доказателство": str(folder.relative_to(root) / "opened.json"),
                "отговорник": owner,
            }, ensure_ascii=False), flush=True)
            opened.add(item.id)
        if item.resolved:
            record = valid_resolution(watcher, root, item)
            if record is not None:
                print("Проблемът е отстранен без намеса на наблюдателя:", json.dumps({
                    **details, "причина": cause, "до": record["resolved_at"], "продължителност в минути": record["duration_minutes"],
                    "доказателства": [str(folder.relative_to(root) / name)
                                      for name in ("opened.json", "resolved.json")],
                }, ensure_ascii=False), flush=True)
                resolved.add(item.id)


def report_watcher(root):
    """Report the shared journal in the pane when there is no native scheduled reporter."""
    sys.dont_write_bytecode = True
    sys.path.insert(0, str((root / WATCHER_SCRIPT).parent))
    try:
        import watch_factory as watcher
    except (ImportError, OSError, RuntimeError, ValueError, SyntaxError):
        sys.exit("Кодът на наблюдателя не може да се зареди. Изпълнете make setup.")

    # Only valid historical resolutions are suppressed; a malformed close
    # cannot hide an open incident or be announced as a recovery.
    opened = set()
    resolved = {item.id for item in watcher.load_incidents(root)
                if item.resolved and valid_resolution(watcher, root, item) is not None}
    services = watcher.Services()
    start_args = watcher.build_parser().parse_args(["--root", str(root), "start"])
    previous = {}
    first_check = True

    def report_state(key, state, message):
        if previous.get(key) != state:
            previous[key] = state
            if message:
                print(message, flush=True)

    while True:
        try:
            status = watcher.watcher_fields(root, services)
            newest = watcher.newest_watch_run(root)
        except (watcher.WatchError, OSError, ValueError, RuntimeError):
            report_state("status", "error", "Статусът на наблюдателя не може да се прочете. Следващ опит след 15 минути.")
        else:
            stale = newest is not None and services.clock() - newest[0] > timedelta(minutes=30)
            state = ("stopped" if not status["running"] else "missing" if newest is None
                     else "stale" if stale else "running")
            slot = watcher.format_slot(newest[0]) if newest else "няма"
            messages = {
                "stopped": "Наблюдателят не работи. Опит за стартиране.",
                "missing": "Наблюдателят работи, но още няма запис за потвърдена активност.",
                "stale": "Последният запис на наблюдателя е остарял. Проверка на стартирането.",
                "running": f"Наблюдателят работи. Последен запис: {slot}.",
            }
            report_state("status", state, messages[state])
            if first_check or state in ("stopped", "stale"):
                try:
                    result = watcher.execute(start_args, services)
                except watcher.WatchError:
                    report_state("start", "error", "Наблюдателят не може да се стартира. Следващ опит след 15 минути.")
                else:
                    report_state("start", result, "Наблюдателят е стартиран." if result == "started" else
                                 "Наблюдателят вече работи.")
                first_check = False
            if state in ("running", "missing") and not first_check:
                previous.pop("start", None)
            unknown = newest is not None and newest[1].get("status") == "unknown"
            report_state("blind", unknown, "Откриването на проблеми е спряно. Поправете инсталацията с make setup."
                         if unknown else None)
        incident_report(watcher, root, opened, resolved)
        time.sleep(15 * 60)


if __name__ == "__main__":
    report_watcher(Path(sys.argv[1]))
