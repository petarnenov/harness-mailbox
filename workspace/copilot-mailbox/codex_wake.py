"""Private native Codex launcher and bounded app-server wake transport."""
import base64
import contextlib
import fcntl
import hashlib
import json
import os
import re
import runpy
import signal
import socket
import stat
import struct
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path


TIMEOUT = 5
MAX_FRAME = 4 * 1024 * 1024
WS_GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
LAUNCH_NAME = re.compile(r"launch-[a-z0-9_]{8}")
UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
UNAVAILABLE = "endpoint_unavailable"
BUSY = "endpoint_active"
HELD = "action_held"


class AppServerError(Exception):
    """The private app-server connection or response was unusable."""


class RpcRejected(AppServerError):
    """The app-server explicitly rejected this request."""


def runtime_directory(root):
    # macOS limits AF_UNIX addresses to 103 bytes. Keep these paths independent
    # of mailbox and project path lengths.
    key = hashlib.sha256(os.fsencode(root.resolve())).hexdigest()[:16]
    return Path("/tmp").resolve() / f"hmb-codex-{os.getuid()}-{key}"


def private_entry(path, kind):
    info = path.lstat()
    return (kind(info.st_mode) and info.st_uid == os.getuid()
            and info.st_mode & 0o077 == 0)


@contextlib.contextmanager
def owned_launch(root, route, cwd):
    """Publish a private discovery record for exactly the supervisor lifetime."""
    directory = runtime_directory(root)
    directory.mkdir(mode=0o700, exist_ok=True)
    if not private_entry(directory, stat.S_ISDIR):
        raise AppServerError()
    with tempfile.TemporaryDirectory(prefix="launch-", dir=directory) as temporary:
        folder = Path(temporary)
        lock = folder / "owner.lock"
        descriptor = os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, "wb") as owner:
            fcntl.flock(owner, fcntl.LOCK_EX)
            owner.write(json.dumps({"route": route, "cwd": str(cwd)}).encode("utf-8"))
            owner.flush()
            if os.environ.get("HARNESS_MAILBOX_TRANSITION_PROOF"):
                descriptor = os.open(folder / "pane.pid", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(descriptor, "w", encoding="ascii") as identity:
                    identity.write(str(os.getpid()))
            yield folder / "app.sock"


def read_binding(descriptor):
    return json.loads(os.pread(descriptor, 4096, 0))


def verified_socket(endpoint):
    if private_entry(endpoint, stat.S_ISSOCK):
        return endpoint
    # Codex versions using short socket paths publish a private redirect to
    # the SHA-256 of the requested address.
    vendor_directory = Path("/tmp").resolve() / f"codex-daemon-{os.getuid()}"
    target = vendor_directory / hashlib.sha256(os.fsencode(endpoint)).hexdigest()
    if (endpoint.is_symlink() and Path(os.readlink(endpoint)) == target
            and private_entry(vendor_directory, stat.S_ISDIR)
            and private_entry(target, stat.S_ISSOCK)):
        return target
    return None


def bound_socket(folder, route, cwd):
    """Return a socket only for two agreeing reads under a live launch lock."""
    lock = folder / "owner.lock"
    try:
        if not (LAUNCH_NAME.fullmatch(folder.name) and private_entry(folder, stat.S_ISDIR)):
            return None
        endpoint = verified_socket(folder / "app.sock")
        if endpoint is None:
            return None
        descriptor = os.open(lock, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(descriptor)
            if not (stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                    and info.st_mode & 0o077 == 0 and info.st_size <= 4096):
                return None
            expected = {"route": route, "cwd": cwd}
            for _ in range(2):
                try:
                    fcntl.flock(descriptor, fcntl.LOCK_SH | fcntl.LOCK_NB)
                except BlockingIOError:
                    if read_binding(descriptor) != expected:
                        return None
                else:
                    return None
        finally:
            os.close(descriptor)
    except (OSError, ValueError, RuntimeError, RecursionError):
        return None
    return endpoint


@contextlib.contextmanager
def termination_signals():
    received = []

    def stop(signum, _frame):
        received.append(signum)

    signals = (signal.SIGHUP, signal.SIGTERM)
    saved = {signum: signal.signal(signum, stop) for signum in signals}
    try:
        yield received
    finally:
        for signum, original in saved.items():
            signal.signal(signum, original)


def stop_child(process):
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=1)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def socket_ready(process, endpoint, received):
    deadline = time.monotonic() + 3
    while process.poll() is None and not received and time.monotonic() < deadline:
        try:
            if verified_socket(endpoint):
                return True
        except FileNotFoundError:
            pass
        time.sleep(0.025)
    return False


def supervise(command, endpoint, received, server_settings=()):
    address = f"unix://{endpoint}"
    server = subprocess.Popen([command[0], "app-server", *server_settings, "--listen", address],
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, close_fds=True)
    try:
        if not socket_ready(server, endpoint, received):
            return 128 + received[0] if received else None
        # The app-server is local and owned by this launcher. The interactive TUI
        # keeps its normal stdin, stdout, policy, working directory and model.
        cli = subprocess.Popen([command[0], "--remote", address, *command[2:]], close_fds=True)
        try:
            while cli.poll() is None and not received and server.poll() is None:
                time.sleep(0.1)
            if received:
                return 128 + received[0]
            return cli.returncode if cli.returncode is not None else 1
        finally:
            stop_child(cli)
    finally:
        stop_child(server)


def launch(command, root, route, cwd, *, server_settings=()):
    """Run the supported private server, or return None for the native legacy launcher."""
    if not hasattr(socket, "AF_UNIX"):
        return None
    try:
        with termination_signals() as received, owned_launch(root, route, cwd) as endpoint:
            with inbox_listener(root, route, cwd, endpoint):
                return supervise(command, endpoint, received, server_settings)
    except (AppServerError, OSError, ValueError, RuntimeError):
        return None


class AppServer:
    """Small JSON-RPC client for Codex's private WebSocket over a Unix socket."""

    def __init__(self, connection, stream, deadline):
        self.connection = connection
        self.stream = stream
        self.deadline = deadline
        self.request_id = 0

    def set_timeout(self):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError()
        self.connection.settimeout(remaining)

    def read(self, length):
        self.set_timeout()
        data = self.stream.read(length)
        if len(data) != length:
            raise AppServerError()
        return data

    def handshake(self):
        key = base64.b64encode(os.urandom(16))
        self.connection.sendall(b"GET / HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\n"
                                b"Connection: Upgrade\r\nSec-WebSocket-Version: 13\r\n"
                                b"Sec-WebSocket-Key: " + key + b"\r\n\r\n")
        if not self.stream.readline(4096).startswith(b"HTTP/1.1 101 "):
            raise AppServerError()
        accept = base64.b64encode(hashlib.sha1(key + WS_GUID).digest())
        accepted = False
        for _ in range(32):
            self.set_timeout()
            line = self.stream.readline(4096)
            name, _, value = line.rstrip().partition(b":")
            if name.lower() == b"sec-websocket-accept" and value.strip() == accept:
                accepted = True
            if line == b"\r\n" and accepted:
                return
            if not line or line == b"\r\n":
                break
        raise AppServerError()

    def send(self, message):
        payload = json.dumps(message, ensure_ascii=True).encode("ascii")
        if len(payload) > 65535:
            raise AppServerError()
        length = bytes((0x80 | len(payload),)) if len(payload) < 126 else b"\xfe" + struct.pack("!H", len(payload))
        mask = os.urandom(4)
        self.set_timeout()
        self.connection.sendall(b"\x81" + length + mask +
                                bytes(value ^ mask[index % 4] for index, value in enumerate(payload)))

    def receive(self):
        opcode, size = self.read(2)
        if opcode != 0x81 or size >= 128:
            raise AppServerError()
        if size >= 126:
            size = int.from_bytes(self.read(2 if size == 126 else 8), "big")
        if size > MAX_FRAME:
            raise AppServerError()
        message = json.loads(self.read(size))
        if not isinstance(message, dict):
            raise AppServerError()
        return message

    def call(self, method, params):
        self.request_id += 1
        self.send({"id": self.request_id, "method": method, "params": params})
        for _ in range(64):
            reply = self.receive()
            if reply.get("id") == self.request_id:
                if "error" in reply:
                    raise RpcRejected()
                result = reply.get("result")
                if isinstance(result, dict):
                    return result
                break
        raise AppServerError()


@contextlib.contextmanager
def connect(endpoint, deadline):
    with socket.socket(socket.AF_UNIX) as connection, connection.makefile("rb") as stream:
        client = AppServer(connection, stream, deadline)
        client.set_timeout()
        connection.connect(str(endpoint))
        client.handshake()
        client.call("initialize", {"clientInfo": {"name": "harness_mailbox", "version": "1"},
                                   "capabilities": {"experimentalApi": True}})
        client.send({"method": "initialized"})
        yield client


def is_uuid(value):
    return isinstance(value, str) and UUID.fullmatch(value) is not None


def main_status(client, endpoint, cwd):
    loaded = client.call("thread/loaded/list", {}).get("data")
    if not isinstance(loaded, list) or endpoint not in loaded:
        return None
    thread = client.call("thread/read", {"threadId": endpoint, "includeTurns": False}).get("thread")
    if (not isinstance(thread, dict) or thread.get("id") != endpoint
            or thread.get("source") not in ("cli", "appServer", "vscode")
            or thread.get("parentThreadId") is not None or thread.get("sessionId") not in (None, endpoint)
            or thread.get("cwd") != cwd):
        return None
    status = thread.get("status")
    return status.get("type") if isinstance(status, dict) else None


def outcome(notification="not_attempted", wake="not_attempted", reason=None):
    return {"notification": notification, "wake": wake, "reason": reason}


def queue_entry(client, params, action_key):
    items = client.call("thread/queue/list", dict(params, limit=100)).get("data")
    if not isinstance(items, list):
        raise AppServerError()
    for item in items:
        owner = item.get("clientUserMessageId") if isinstance(item, dict) else None
        if isinstance(owner, str) and owner.startswith(action_key) and is_uuid(item.get("id")):
            return item["id"], owner, False
    return None, None, bool(items)


def observed_turn(client, endpoint, client_id):
    # The TUI may drain the queue before our start request reaches the server.
    # Correlate its actual user-message client ID, never just the latest turn.
    try:
        turns = client.call("thread/turns/list", {"threadId": endpoint, "limit": 2,
                                                 "itemsView": "full"}).get("data")
        for turn in turns if isinstance(turns, list) else ():
            if not isinstance(turn, dict) or not is_uuid(turn.get("id")) or type(turn.get("startedAt")) is not int:
                continue
            items = turn.get("items")
            if isinstance(items, list) and any(isinstance(item, dict) and item.get("type") == "userMessage"
                                              and item.get("clientId") == client_id for item in items):
                return turn["id"]
    except (AppServerError, OSError, ValueError, RecursionError):
        pass
    return None


def confirmed(turn):
    return dict(outcome("delivered", "confirmed"), turn_id=turn)


def wait_for_turn(client, endpoint, client_id):
    deadline = min(client.deadline, time.monotonic() + 1)
    while time.monotonic() < deadline:
        turn = observed_turn(client, endpoint, client_id)
        if turn:
            return turn
        time.sleep(0.05)
    return None


def start_queue(client, endpoint, action_key, reminder_id, prompt, allowed):
    if not allowed():
        return outcome(reason=HELD)
    params = {"threadId": endpoint}
    try:
        queued, client_id, other_pending = queue_entry(client, params, action_key)
        if other_pending:
            return outcome(reason=BUSY)
        if not queued:
            if not allowed():
                return outcome(reason=HELD)
            client_id = action_key + reminder_id
            item = client.call("thread/queue/add", dict(params, clientUserMessageId=client_id,
                               input=[{"type": "text", "text": prompt, "text_elements": []}])).get("queuedSubmission")
            queued = item.get("id") if isinstance(item, dict) else None
            if not is_uuid(queued):
                raise AppServerError()
    except (AppServerError, OSError, ValueError, RecursionError):
        return outcome("unconfirmed", "unconfirmed", "notification_unconfirmed")
    params["queuedSubmissionId"] = queued
    reason = HELD
    if allowed():
        try:
            turn = client.call("thread/queue/start", params).get("turn")
        except RpcRejected:
            turn_id = observed_turn(client, endpoint, client_id)
            if turn_id:
                return confirmed(turn_id)
            reason = "wake_unconfirmed"
        except (AppServerError, OSError, ValueError, RecursionError):
            return outcome("delivered", "unconfirmed", "wake_unconfirmed")
        else:
            if isinstance(turn, dict) and is_uuid(turn.get("id")) and turn.get("status") == "inProgress":
                return confirmed(turn["id"])
            return outcome("delivered", "unconfirmed", "wake_unconfirmed")
    try:
        deleted = client.call("thread/queue/delete", params).get("deleted")
        if deleted is True:
            return outcome("delivered", "not_attempted", reason)
    except (AppServerError, OSError, ValueError, RecursionError):
        pass
    turn_id = wait_for_turn(client, endpoint, client_id)
    if turn_id:
        return confirmed(turn_id)
    return outcome("delivered", "unconfirmed", "queue_withdrawal_unconfirmed")


def notify(root, action, prompt, *, allowed=lambda: True):
    """Start a new turn only when the exact registered, loaded native main thread is idle."""
    endpoint, thread_id = action.get("endpoint"), action.get("session_id")
    cwd, route = action.get("working_directory"), action.get("route")
    action_id, reminder_id = action.get("action_id"), action.get("reminder_id")
    if not (all(is_uuid(value) for value in (endpoint, thread_id, action_id, reminder_id))
            and isinstance(cwd, str) and isinstance(route, str)):
        return outcome(reason=UNAVAILABLE)
    try:
        directory = runtime_directory(root)
        if not private_entry(directory, stat.S_ISDIR):
            return outcome(reason=UNAVAILABLE)
        cwd = str(Path(cwd).resolve(strict=True))
        deadline = time.monotonic() + TIMEOUT
        match = None
        with contextlib.ExitStack() as connection:
            for folder in sorted(directory.iterdir()):
                path = bound_socket(folder, route, cwd)
                if path is None:
                    continue
                try:
                    with contextlib.ExitStack() as probe:
                        client = probe.enter_context(connect(path, deadline))
                        status = main_status(client, thread_id, cwd)
                        if status == "active":
                            return outcome(reason=BUSY)
                        if status == "idle":
                            if match is not None:
                                return outcome(reason=UNAVAILABLE)
                            match = client, folder, path
                            connection.callback(probe.pop_all().close)
                except (AppServerError, OSError, ValueError, RecursionError):
                    if time.monotonic() >= deadline:
                        return outcome(reason=UNAVAILABLE)
            if match is not None:
                client, folder, path = match
                if bound_socket(folder, route, cwd) == path:
                    client_id = str(uuid.uuid5(uuid.NAMESPACE_URL, json.dumps(
                        [str(root.resolve()), route, endpoint, action_id])))
                    return start_queue(client, thread_id, client_id + ":", reminder_id, prompt, allowed)
    except (OSError, ValueError, RuntimeError):
        pass
    return outcome(reason=UNAVAILABLE)


def poll_inbox(listener, socket_path, cwd):
    """Discover the registered session only on this launcher's private socket."""
    if not listener.new_ids():
        return
    path = bound_socket(socket_path.parent, listener.route, str(cwd))
    if path is None:
        return
    with connect(path, time.monotonic() + TIMEOUT) as client:
        loaded = client.call("thread/loaded/list", {}).get("data")
    if not isinstance(loaded, list):
        return
    for native_id in loaded:
        ids = listener.pending(native_id)
        if not ids:
            continue
        registration = listener.registration(native_id)
        if registration.get("working_directory") != str(cwd):
            continue
        action = dict(registration, action_id=ids[0], reminder_id=ids[0])

        def allowed():
            return (bound_socket(socket_path.parent, listener.route, str(cwd)) == path
                    and listener.registration(native_id) == registration
                    and set(ids).issubset(listener.pending(native_id)))

        result = notify(listener.root, action, listener.prompt(ids), allowed=allowed)
        # An ambiguous submission may already have reached the TUI. Leave
        # reconciliation to the ordinary receive loop rather than resubmitting.
        if result["wake"] in ("confirmed", "unconfirmed"):
            listener.ack(ids)


@contextlib.contextmanager
def inbox_listener(root, route, cwd, endpoint):
    try:
        api = runpy.run_path(str(Path(__file__).with_name("native_listener.py")))
        listener = api["Listener"](root, route, harness="codex")
    except (OSError, ValueError, ImportError, KeyError):
        yield
        return
    done = threading.Event()

    def watch():
        while not done.wait(listener.POLL_SECONDS):
            try:
                poll_inbox(listener, endpoint, cwd)
            except (AppServerError, OSError, ValueError, RuntimeError):
                continue

    thread = threading.Thread(target=watch, name="mailbox-inbox", daemon=True)
    thread.start()
    try:
        yield
    finally:
        done.set()
        thread.join(timeout=TIMEOUT + 1)
