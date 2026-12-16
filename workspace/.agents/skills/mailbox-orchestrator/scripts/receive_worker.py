#!/usr/bin/env python3
"""Wait for inbox envelopes addressed to a registered worker."""
import argparse
import json
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
from mailbox_layout import mailbox_root
from receive import UUID, destination, envelope, project_ids, regular


class Parser(argparse.ArgumentParser):
    def error(self, _message):
        self.exit(2, 'receive_worker: invalid arguments\n')


def pending(root, project, endpoint, seen=()):
    if not UUID.fullmatch(endpoint) or project not in project_ids(root):
        raise ValueError
    sessions = root / 'sessions'
    inbox = root / 'inbox' / project
    archived = root / 'archive' / project
    if any(folder.resolve() != folder for folder in (sessions, inbox, archived)):
        raise ValueError
    matches = [
        record for path in sessions.glob('*.json')
        if (record := envelope(path)).get('role') == 'worker'
        and record.get('project') == project
        and endpoint in (record.get('session_id'), record.get('agent_id'))
    ]
    if len(matches) != 1:
        raise ValueError
    requests = []
    for path in sorted(inbox.glob('*.json')):
        if not UUID.fullmatch(path.stem) or path.stem in seen or regular(archived / path.name):
            continue
        message = envelope(path)
        if message.get('id') != path.stem:
            continue
        routes, endpoints = destination(message)
        if endpoint not in endpoints or any(value not in (None, endpoint) for value in endpoints):
            continue
        if any(route not in (None, project, 'worker') for route in routes):
            continue
        requests.append(str(path.relative_to(root)))
    return requests


def wait_pending(root, project, endpoint, seconds, *, seen=()):
    deadline = time.monotonic() + seconds
    while True:
        requests = pending(root, project, endpoint, seen)
        remaining = deadline - time.monotonic()
        if requests or remaining <= 0:
            return requests
        time.sleep(min(2, remaining))


def main(argv=None):
    parser = Parser()
    parser.add_argument('--root', type=Path, default=mailbox_root(__file__))
    parser.add_argument('--project', required=True)
    parser.add_argument('--session', required=True)
    parser.add_argument('--wait', type=int, choices=range(61), default=0, metavar='SECONDS')
    parser.add_argument('--seen', action='append', default=[], metavar='MESSAGE_UUID')
    args = parser.parse_args(argv)
    if any(not UUID.fullmatch(value) for value in args.seen):
        parser.error('Invalid message UUID')
    try:
        root = args.root.resolve(strict=True)
        paths = wait_pending(root, args.project, args.session, args.wait, seen=frozenset(args.seen))
        print(json.dumps({'pending': paths}))
    except (OSError, ValueError, RuntimeError):
        print('receive_worker: could not read the registered worker inbox', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
