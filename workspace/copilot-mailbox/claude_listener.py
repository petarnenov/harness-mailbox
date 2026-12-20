"""One-way local MCP channel for a single Claude Code mailbox participant."""
import json
import os
import select
import sys
import time
from pathlib import Path

from native_listener import Listener, prompt


def send(output, **fields):
    output.write(json.dumps({"jsonrpc": "2.0", **fields}) + "\n")
    output.flush()


def respond(request, output):
    """No tools or permissions are exposed by this channel."""
    method = request.get("method")
    if "id" not in request:
        return
    if method == "initialize":
        params = request.get("params")
        version = params.get("protocolVersion") if isinstance(params, dict) else None
        result = {
            "protocolVersion": version if isinstance(version, str) else "2025-06-18",
            "capabilities": {"experimental": {"claude/channel": {}}},
            "serverInfo": {"name": "mailbox", "version": "1.0.0"},
            "instructions": "Mailbox notifications are pointers only. Follow the existing mailbox protocol.",
        }
    elif method == "ping":
        result = {}
    else:
        send(output, id=request["id"], error={"code": -32601, "message": "Method not found"})
        return
    send(output, id=request["id"], result=result)


def serve(listener, route, endpoint, source, output, interval=Listener.POLL_SECONDS):
    initialized = ready = False
    buffer = bytearray()
    deadline = time.monotonic()
    while True:
        timeout = max(0, deadline - time.monotonic()) if ready else None
        if select.select([source], [], [], timeout)[0]:
            data = os.read(source.fileno(), 65536)
            if not data:
                return
            buffer.extend(data)
            if len(buffer) > 1024 * 1024:
                return
            while b"\n" in buffer:
                line, _, buffer = buffer.partition(b"\n")
                try:
                    request = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
                    continue
                respond(request, output)
                if request.get("method") == "initialize" and "id" in request:
                    initialized = True
                if initialized and request.get("method") == "notifications/initialized":
                    ready = True
        if ready and time.monotonic() >= deadline:
            ids = listener.pending(endpoint)
            if ids:
                send(output, method="notifications/claude/channel", params={"content": prompt(route, ids)})
                listener.ack(ids)
            deadline = time.monotonic() + interval


if __name__ == "__main__":
    root, route, session = sys.argv[1:]
    try:
        serve(Listener(Path(root), route, harness="claude"), route, session, sys.stdin.buffer, sys.stdout)
    except BrokenPipeError:
        pass
