#!/usr/bin/env python3
"""Orchestrator-owned calendar and process suspension for a managed mailbox team."""

import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path
import select
import signal
import stat
import subprocess
import sys
import time
from zoneinfo import ZoneInfo

import team_control

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.agents/skills/mailbox-orchestrator/scripts'))
import coordinator_action  # noqa: E402
import working_time as policy  # noqa: E402

LOCK = '.mailbox-working-time.lock'
SETTINGS_LOCK = '.mailbox-working-time-settings.lock'
JOURNAL = '.mailbox-working-time-processes.json'
ONLY = 'Run working-time from the verified orchestrator pane.'
UNAVAILABLE = 'Working time could not be applied. Check the managed team and schedule.'
UNSUPPORTED = 'Worker suspension requires a Linux or WSL team with pidfd support.'
INTERVAL = 1.0


def objective_hold(root):
    """Apply the same calendar to provider startup and mailbox dispatch."""
    return policy.hold_reason(root)


def require_orchestrator(root, team, environ=os.environ):
    coordinator = team and team['panes'].get('orchestrator')
    if (not coordinator or not team['can_stop'] or environ.get('HARNESS_MAILBOX_ROUTE') != 'orchestrator'
            or environ.get('TMUX_PANE') != coordinator
            or environ.get('HARNESS_MAILBOX_ROOT') != str(root)):
        raise ValueError(ONLY)
    pid = int(team['identities'][coordinator].split('|')[3])
    if pid not in team_control.ancestors(team_control.read_process_table(), os.getpid()):
        raise ValueError(ONLY)
    coordinator_action.check(root)


def worker_roots(root, team, table):
    """Use only the current, verified team, excluding the coordinator and watcher."""
    if not team or not team['can_stop']:
        return set()
    roots = set()
    for role, pane in team['panes'].items():
        if role != 'orchestrator':
            identity = team['identities'][pane].split('|')
            server, pid = int(identity[1]), int(identity[3])
            if pid in table and table[pid].ppid == server:
                roots.add(pid)
    # A worker can be created after the initial roster (including a transferred worker).
    # In that case the existing pane marker and the worker's own launch role must both agree.
    for identity in team['agents'].values():
        _, server, _, pane_pid, agent_pid = identity.split('|')
        pid = int(agent_pid)
        if pid not in team_control.descendants(table, [int(pane_pid)]) or int(pane_pid) not in table:
            continue
        if table[int(pane_pid)].ppid != int(server) or table[pid].uid != os.getuid():
            continue
        env = team_control.read_environment(pid)
        if (env.get('HARNESS_MAILBOX_ROOT') == str(root)
                and env.get('HARNESS_MAILBOX_ROUTE') in {role.partition('+')[0] for role in team['projects']}
                and env.get('HARNESS_MAILBOX_WORKER_NUMBER', '').isdigit()):
            roots.add(pid)
    return roots


def read_journal(root, boot):
    raw = policy.read_private(root / JOURNAL)
    if raw is None and not os.path.lexists(root / JOURNAL):
        return {}
    if not isinstance(raw, dict) or not isinstance(raw.get('boot'), str) or not isinstance(raw.get('held'), dict):
        raise ValueError(UNAVAILABLE)
    if raw['boot'] != boot:
        return {}
    held = raw['held']
    if any(not pid.isascii() or not pid.isdecimal() or int(pid) < 2
           or not isinstance(start, str) or not start.isascii() or not start.isdecimal()
           for pid, start in held.items()):
        raise ValueError(UNAVAILABLE)
    return {int(pid): start for pid, start in held.items()}


def journal(root, boot, held):
    policy.write_private(root / JOURNAL, {'boot': boot, 'held': {str(pid): start for pid, start in held.items()}})


def process_state(pid):
    fields = Path(f'/proc/{pid}/stat').read_text(encoding='utf-8', errors='replace').rpartition(')')[2].split()
    if len(fields) < 20:
        raise ValueError(UNAVAILABLE)
    return fields[0], fields[19]


def signal_process(pid, start, signum):
    """Pin identity before signalling; never resume an already suspended process on entry."""
    try:
        handle = os.pidfd_open(pid)
    except ProcessLookupError:
        return False
    try:
        state, actual = process_state(pid)
        if actual != start or Path(f'/proc/{pid}').stat().st_uid != os.getuid():
            return False
        if signum == signal.SIGSTOP and state in ('T', 't', 'Z'):
            return False
        signal.pidfd_send_signal(handle, signum)
        return True
    except (FileNotFoundError, ProcessLookupError):
        return False
    finally:
        os.close(handle)


def reconcile(root, boot, held, closed, team):
    table = team_control.read_process_table()
    living = {pid: start for pid, start in held.items()
              if pid in table and table[pid].start == start and not table[pid].zombie}
    wrote = False
    if not closed:
        for pid, start in list(living.items()):
            signal_process(pid, start, signal.SIGCONT)
            del living[pid]
    else:
        roots = worker_roots(root, team, table)
        protected = team_control.ancestors(table, os.getpid())
        candidates = team_control.descendants(table, roots) - protected
        # Freeze the roots before their descendants to reduce new children while closing.
        for pid in sorted(candidates, key=lambda p: len(team_control.ancestors(table, p))):
            process = table[pid]
            if process.uid != os.getuid() or process.zombie:
                continue
            try:
                state, start = process_state(pid)
            except FileNotFoundError:
                continue
            if state in ('T', 't', 'Z') or start != process.start:
                continue
            if pid in living:
                signal_process(pid, start, signal.SIGSTOP)
            else:
                # A crash after the signal must still leave a recovery record.
                living[pid] = start
                journal(root, boot, living)
                wrote = True
                if not signal_process(pid, start, signal.SIGSTOP):
                    del living[pid]
    if living != held or wrote:
        journal(root, boot, living)
    return living


def supported():
    return (sys.platform.startswith('linux') and hasattr(os, 'pidfd_open')
            and hasattr(signal, 'pidfd_send_signal'))


def lock_file(root, name=LOCK):
    fd = os.open(root / name, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    if not coordinator_action.private_regular_file(os.fstat(fd)):
        os.close(fd)
        raise ValueError(UNAVAILABLE)
    return fd


@contextmanager
def settings_lock(root):
    fd = lock_file(root, SETTINGS_LOCK)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def ensure_monitor(root):
    if not supported():
        raise ValueError(UNSUPPORTED)
    try:
        probe = os.pidfd_open(os.getpid())
        try:
            signal.pidfd_send_signal(probe, 0)
        finally:
            os.close(probe)
    except OSError as error:
        raise ValueError(UNSUPPORTED) from error
    fd = lock_file(root)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        ready, send_ready = os.pipe()
        try:
            subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--monitor', str(root),
                              str(fd), str(send_ready)], pass_fds=(fd, send_ready), start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            os.close(send_ready)
            send_ready = None
            if not select.select([ready], [], [], 5)[0] or os.read(ready, 1) != b'1':
                raise ValueError(UNAVAILABLE)
        finally:
            os.close(ready)
            if send_ready is not None:
                os.close(send_ready)
    finally:
        os.close(fd)


def start_if_configured(root):
    try:
        configured = policy.read_schedule(root).enabled
    except (OSError, ValueError, TypeError, RecursionError):
        configured = True  # Leave reconnect available so the owner can disable an invalid schedule.
    if configured or os.path.lexists(root / JOURNAL):
        try:
            ensure_monitor(root)
        except (OSError, ValueError, RuntimeError):
            print(UNAVAILABLE, file=sys.stderr)


@contextmanager
def freeze_lock(root):
    """Do not freeze a worker while it owns the coordinator's directory lock."""
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True
    finally:
        os.close(fd)


def monitor(root, descriptor, ready):
    info = (root / LOCK).lstat()
    if not stat.S_ISREG(info.st_mode) or not os.path.samestat(info, os.fstat(descriptor)):
        return 1
    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    boot = Path('/proc/sys/kernel/random/boot_id').read_text(encoding='ascii').strip()
    os.write(ready, b'1')
    os.close(ready)
    while True:
        try:
            held = read_journal(root, boot)
            closed = policy.hold_reason(root) is not None
            team = team_control.managed_team(root)
            if not team and not held:
                transition = coordinator_action.read_operation(root)
                changing = transition and transition.get('phase') != 'committed'
                running = (os.path.lexists(root / '.copilot-mailbox-orchestrator.lock')
                           and team_control.coordinator_locked(root))
                if not changing and not running:
                    return 0
            if closed:
                with freeze_lock(root) as locked:
                    if locked:
                        reconcile(root, boot, held, closed, team)
                remaining = held
            else:
                # A previous process may still be frozen while holding a lock that
                # became important later; opening never waits on the mailbox lock.
                remaining = reconcile(root, boot, held, closed, team)
            if not closed and not remaining and not policy.read_schedule(root).enabled:
                # The command and exit share a fence: an enable must not lose its monitor.
                with settings_lock(root):
                    if not policy.read_schedule(root).enabled:
                        (root / JOURNAL).unlink(missing_ok=True)
                        os.close(descriptor)
                        return 0
        except (OSError, ValueError, RuntimeError, TypeError, RecursionError, KeyError):
            # Leave ownership on disk and retry rather than releasing an unverified process.
            pass
        time.sleep(INTERVAL)


def format_minute(n):
    return f'{n // 60:02d}:{n % 60:02d}'


def summary(schedule, month, now):
    local = now.astimezone(ZoneInfo(policy.ZONE))
    rows = []
    for day in policy.month_days(month or local.date().isoformat()[:7]):
        intervals = schedule.intervals(day)
        rows.append({'date': day.isoformat(), 'working_day': policy.workday(day),
                     'windows': [f'{format_minute(start)}-{format_minute(end)}' for start, end in intervals],
                     'minutes': sum(end - start for start, end in intervals)})
    return {'enabled': schedule.enabled, 'state': 'open' if schedule.active(now) else 'paused',
            'timezone': policy.ZONE, 'days': rows, 'total_minutes': sum(row['minutes'] for row in rows)}


class Parser(argparse.ArgumentParser):
    def error(self, _message):
        self.exit(2, 'Invalid working-time arguments. See working-time --help.\n')


def parser():
    command = Parser(description=__doc__, allow_abbrev=False)
    sub = command.add_subparsers(dest='operation', required=True)
    for name in ('status', 'enable', 'disable', 'set', 'clear'):
        child = sub.add_parser(name, allow_abbrev=False)
        if name in ('status', 'enable', 'set', 'clear'):
            group = child.add_mutually_exclusive_group()
            group.add_argument('--month', metavar='YYYY-MM')
            if name in ('set', 'clear'):
                group.add_argument('--day', metavar='YYYY-MM-DD')
        if name in ('enable', 'set'):
            child.add_argument('--windows', metavar='HH:MM-HH:MM,...', required=name == 'set')
    return command


def update(schedule, args):
    name = args.operation
    month, day, value = (getattr(args, field, None) for field in ('month', 'day', 'windows'))
    if month:
        policy.month_days(month)
    if day:
        policy.local_date(day)
    if value is not None:
        windows = policy.parse_windows(value)
        if not windows and not (month or day):
            raise ValueError(policy.INVALID)
    if name == 'enable':
        if month and value:
            return replace(schedule, enabled=True, months={**schedule.months, month: value})
        return replace(schedule, enabled=True, windows=value or schedule.windows)
    if name == 'disable':
        return replace(schedule, enabled=False)
    if name in ('clear', 'set'):
        if month or day:
            field = 'months' if month else 'days'
            entries = dict(getattr(schedule, field))
            if name == 'clear':
                entries.pop(month or day, None)
            else:
                entries[month or day] = value
            return replace(schedule, **{field: entries})
        return replace(schedule, windows=value if name == 'set' else policy.DEFAULT)
    return schedule


def main(argv=None, root=None):
    argv = sys.argv[1:] if argv is None else argv
    root = Path(root or ROOT).resolve()
    if argv[:1] == ['--monitor']:
        return monitor(Path(argv[1]).resolve(), int(argv[2]), int(argv[3]))
    args = parser().parse_args(argv)
    try:
        with settings_lock(root):
            require_orchestrator(root, team_control.managed_team(root))
            try:
                current = policy.read_schedule(root)
            except (OSError, ValueError, TypeError, RecursionError):
                if args.operation != 'disable':
                    raise
                current = policy.Schedule()
            selected = update(current, args)
            if args.operation == 'disable':
                # Recovery must work even when calendar data is missing or the monitor needs a restart.
                report = {'enabled': False, 'state': 'open'}
                policy.write_private(root / policy.CONFIG, asdict(selected))
                if os.path.lexists(root / JOURNAL):
                    ensure_monitor(root)
            else:
                month = getattr(args, 'month', None) or (getattr(args, 'day', None) or '')[:7]
                report = summary(selected, month, datetime.now(timezone.utc))
                if selected.enabled:
                    ensure_monitor(root)
                if args.operation != 'status':
                    policy.write_private(root / policy.CONFIG, asdict(selected))
        print(json.dumps(report, indent=2))
    except (OSError, ValueError, RuntimeError, TypeError, RecursionError, KeyError) as error:
        line = str(error)
        print(line if line in (ONLY, UNSUPPORTED, policy.INVALID) else UNAVAILABLE, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
