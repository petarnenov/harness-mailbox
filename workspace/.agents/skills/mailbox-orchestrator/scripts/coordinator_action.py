"""Serialize coordinator mutations with a durable transition fence."""
from contextlib import contextmanager
from contextvars import ContextVar
import fcntl
import json
import os
from pathlib import Path
import stat
import uuid

JOURNAL = '.copilot-mailbox-transition.json'
HELD = 'Coordinator actions are held during the harness transition'
INHERITED_FD = 'HARNESS_MAILBOX_COORDINATOR_LOCK_FD'
MAX_BYTES = 128000
_CURRENT = ContextVar('coordinator_action_lock', default=None)


class Held(ValueError):
    def __init__(self):
        super().__init__(HELD)


def canonical_uuid(value):
    try:
        return isinstance(value, str) and str(uuid.UUID(value)) == value
    except ValueError:
        return False


def read_operation(root):
    """No entry means legacy operation. A malformed entry always holds coordination."""
    try:
        fd = os.open(Path(root) / JOURNAL, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError as error:
        raise Held() from error
    try:
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not private_regular_file(info):
                raise Held()
            raw = stream.read(MAX_BYTES + 1)
        data = json.loads(raw) if len(raw) <= MAX_BYTES else None
        if not isinstance(data, dict) or not canonical_uuid(data.get('id')):
            raise Held()
        return data
    except (OSError, ValueError, RecursionError) as error:
        raise Held() from error


def active_identity(root):
    operation = read_operation(root)
    if operation is None:
        return None
    stable, native = operation.get('coordinator_endpoint'), operation.get('coordinator_native_id')
    if operation.get('phase') != 'committed' or not all(map(canonical_uuid, (stable, native))):
        raise Held()
    return stable, native, operation['id']


def check(root, endpoint=None):
    binding = active_identity(root)
    if binding and endpoint is not None and endpoint != binding[0]:
        raise Held()


def private_regular_file(info):
    return (stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
            and info.st_nlink == 1 and not info.st_mode & 0o077)


def inherited_lock(info):
    try:
        fd = int(os.environ.get(INHERITED_FD, ''))
        inherited = os.fstat(fd)
        if not stat.S_ISDIR(inherited.st_mode) or not os.path.samestat(info, inherited):
            return None
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except (ValueError, OSError):
        return None


@contextmanager
def lock(root, *, inherit=False):
    root = Path(root).absolute()
    try:
        if root.resolve() != root or not root.is_dir():
            raise Held()
    except (OSError, RuntimeError) as error:
        raise Held() from error
    # This is the established mailbox-directory flock used by allocation and wake controls.
    current = _CURRENT.get()
    if current and current[0] == root:
        yield current[1]
        return
    try:
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as error:
        raise Held() from error
    try:
        info = os.fstat(fd)
        borrowed = inherited_lock(info) if inherit else None
        if borrowed is None:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
            except OSError as error:
                raise Held() from error
        descriptor = fd if borrowed is None else borrowed
        token = _CURRENT.set((root, descriptor))
        try:
            yield descriptor
        finally:
            _CURRENT.reset(token)
    finally:
        os.close(fd)


@contextmanager
def action(root, endpoint=None, *, inherit=False):
    with lock(root, inherit=inherit) as fd:
        check(root, endpoint)
        yield fd


def subprocess_options(root):
    current = _CURRENT.get()
    if current is None or current[0] != Path(root).absolute():
        return {}
    fd = current[1]
    return {'pass_fds': (fd,), 'env': dict(os.environ, **{INHERITED_FD: str(fd)})}
