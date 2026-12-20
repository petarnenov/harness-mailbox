#!/bin/sh
# Install the standalone CLI without launching tmux, a provider, or Docker.
set -eu
fail() { printf '%s\n' "$1" >&2; exit 1; }
app=$(CDPATH= cd -P -- "$(dirname -- "$0")/.." && pwd -P)
case "${MAILBOX_ROOT:-}" in
    /*) ;;
    *) fail 'Set MAILBOX_ROOT to the absolute path of an existing mailbox containing projects.json.' ;;
esac
[ -d "$MAILBOX_ROOT" ] && [ -f "$MAILBOX_ROOT/projects.json" ] ||
    fail 'The selected mailbox directory must contain projects.json.'
root=$(CDPATH= cd -P -- "$MAILBOX_ROOT" && pwd -P)
# Check the user command before touching an existing mailbox.
sh "$app/workspace/install-team.sh" --check-cli-path "$root"
# Serialize with ordinary team startup and refuse an active runtime instead of
# refreshing its installed scripts underneath the existing sessions.
python3 -B - "$app" "$root" <<'PYTHON'
import fcntl
import os
from pathlib import Path
import stat
import subprocess
import sys

app, root = map(Path, sys.argv[1:])
sys.path.insert(0, str(app / 'workspace/copilot-mailbox'))
import team_control

FLAGS = os.O_NOFOLLOW | os.O_NONBLOCK

def open_lock(name, create=False):
    mode = os.O_RDWR | os.O_CREAT if create else os.O_RDONLY
    fd = os.open(root / name, mode | FLAGS, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            raise OSError
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except OSError:
        os.close(fd)
        raise

handles = []
try:
    handles.append(open_lock('.copilot-mailbox-team.lock', create=True))
    team = team_control.managed_team(root, include_retired=True)
    if team and (team['panes'] or team['agents']):
        raise BlockingIOError
    for name in ('.copilot-mailbox-orchestrator.lock', '.mailbox-watcher.lock',
                 '.status-round-runner.lock', '.mailbox-working-time.lock'):
        try:
            handles.append(open_lock(name))
        except FileNotFoundError:
            continue
    subprocess.run(['sh', str(app / 'scripts/prepare-team.sh'), str(root)], check=True)
    subprocess.run(['sh', str(root / 'install-team.sh'), '--cli-only'], check=True)
except BlockingIOError:
    sys.exit('Stop the active mailbox team or runner before refreshing the CLI, then retry.')
except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
    sys.exit('Cannot install harness-mailbox. Check the mailbox and local bin permissions.')
finally:
    for fd in handles:
        os.close(fd)
PYTHON
