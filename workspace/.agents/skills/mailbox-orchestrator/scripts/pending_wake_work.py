"""Read exact addressed mailbox actions for the status round; never authorize or perform them."""
from collections import defaultdict
from functools import cached_property
from pathlib import Path
import re
import sys
from typing import NamedTuple

from mailbox_layout import gate_directory

UUID = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')
ENDPOINT = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,127}')
ISSUE = re.compile(r'[A-Z][A-Z0-9_]{0,127}-[0-9]{1,20}')
HANDLED_FAILURES = (OSError, RuntimeError, ValueError, OverflowError, RecursionError)
TERMINAL = ('done', 'completed', 'cancelled', 'canceled', 'stopped', 'closed', 'retired')
HELD = ('paused', 'pause', 'stopped', 'stop', 'status-only', 'status_only', 'waiting_for_user',
        'waiting_for_human', 'awaiting_user', 'awaiting_human')
ACTIVE = ('working', 'started', 'in_progress', 'processed', 'completed', 'applied', 'skipped')
USER_WAIT = re.compile(r'\b(?:await(?:ing)?|wait(?:ing)?\s+for|requires?|depends?\s+on|pending)\s+'
                       r'(?:the\s+)?(?:user|human)(?:\b|_)|\b(?:the\s+)?(?:user|human)\s+'
                       r'(?:decides?|approval|required|must|will\s+merge)\b', re.IGNORECASE)

REQUESTS = {
    'g1_request': 'review_g1', 'baseline_report_and_g1_request': 'review_g1',
    'g2_request': 'review_g2', 'gate_request': 'review_gate',
    'gated_resume_request': 'review_resume', 'resume_request': 'review_resume',
    'blocker_report': 'decide_blocker', 'escalation': 'decide_blocker', 'decision_request': 'decide_blocker',
    'question': 'answer_question', 'coordination_request': 'inspect_coordination',
    'pr_ready': 'review_pr', 'pr_opened': 'review_pr', 'pr_merged': 'reconcile_merge',
    'baseline_report': 'review_baseline', 'final_report': 'review_completion',
    'completion_report': 'review_completion', 'task_result': 'review_completion',
    'verification_blocker': 'decide_blocker', 'readiness_report': 'review_readiness',
    'post_merge_report': 'review_post_merge', 'post_merge_verified': 'review_post_merge',
    'post_merge_verification': 'review_post_merge', 'verification_update': 'review_post_merge',
}
WORKER_DECISIONS = ('g1_decision', 'g2_decision', 'gate_decision', 'blocker_decision', 'decision',
                    'decision_notice', 'status_decision', 'baseline_decision', 'post_merge_decision',
                    'completion_accepted')
WORKER_COORDINATION = ('coordination_request', 'evidence_request', 'pr_review', 'review_feedback',
                       'merge_notice', 'pr_merged', 'verification_request', 'post_merge_verification_request',
                       'verification_schedule', 'scope_change_notice', 'scope_addition', 'interface_handoff')
DECISIONS = {
    'g1': 'reconcile_g1', 'g1_decision': 'reconcile_g1',
    'g2': 'reconcile_g2', 'g2_decision': 'reconcile_g2',
    'blocker': 'reconcile_blocker', 'blocker_decision': 'reconcile_blocker',
    'blocker_resolution': 'reconcile_blocker', 'blocker_resolved': 'reconcile_blocker',
    'status_decision': 'reconcile_blocker', 'decision': 'reconcile_decision',
    'post_merge': 'reconcile_post_merge', 'post_merge_decision': 'reconcile_post_merge',
    'post_merge_verification': 'reconcile_post_merge',
}
JIRA_EVENTS = ('start', 'pr', 'verified', 'estimate', 'worklog')
ACCEPTED = ('accepted', 'accepted_with_change', 'accepted_with_amendment', 'accepted_complete',
            'approved', 'approved_for_merge', 'resolved', 'changes_requested', 'returned')
ORCHESTRATOR_FIELDS = ('orchestrator_endpoint', 'orchestrator_session_id')
NEXT_ACTION_EFFECTS = {'dispatch': 'dispatch', 'resume': 'dispatch', 'gated_resume': 'dispatch',
                       'merge': 'merge', 'jira_sync': 'jira', 'jira_verified': 'jira'}
LEGACY_CLAUSE = re.compile(r'[;!?]|\.(?=\s|$)|,\s*then\b', re.IGNORECASE)
NEGATED_ACTION = re.compile(
    r"\b(?:no|not|never|without|avoid|skip|defer|cannot|unless|until|wait(?:ing)?)\b|"
    r"\b(?:don't|won't|mustn't|shouldn't)\b", re.IGNORECASE)
GATED_DISPATCH = re.compile(r'\bgated\s+(?:resume|dispatch)\b|\bdispatch_task\.py\s+dispatch\b',
                            re.IGNORECASE)
ORCHESTRATOR_MERGE = re.compile(
    r'\b(?:the\s+)?(?:orchestrator|coordinator)\s+(?:(?:will|should|must)\s+)?'
    r'(?:(?:reviews?|verif(?:y|ies)|revalidates?)\b[^;]{0,96}?\band\s+)?merges?\b'
    r'|^\s*(?:(?:review|verify|revalidate)\b[^;]{0,96}?\band\s+)?merge\s+'
    r'(?:the\s+)?(?:reviewed\s+)?(?:PR|pull request)\b', re.IGNORECASE)


class Record(NamedTuple):
    path: Path
    data: dict


def matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def checked(pattern, value):
    return value if matches(pattern, value) else None


def values(record, fields):
    return [record[key] for key in fields if record.get(key) is not None]


def same_or_unbound(bindings, expected):
    return all(value == expected for value in bindings)


def agreed(bindings):
    """One exact endpoint when every supplied binding is both valid and identical."""
    if bindings and matches(ENDPOINT, bindings[0]) and same_or_unbound(bindings, bindings[0]):
        return bindings[0]
    return None


def held(record):
    step = record.get('next_action')
    progress = step if isinstance(step, dict) else {}
    return (record.get('status') in HELD or record.get('state') in HELD
            or record.get('waiting_for') in ('user', 'human') or record.get('waiting_on') in ('user', 'human')
            or record.get('requires_user') is True or record.get('requires_human') is True
            or progress.get('state') in HELD or progress.get('owner') in ('user', 'human')
            or progress.get('waiting_for') in ('user', 'human') or progress.get('waiting_on') in ('user', 'human')
            or progress.get('requires_user') is True or progress.get('requires_human') is True
            or record.get('verdict', record.get('decision')) in
            ('approved_awaiting_user_merge', 'accepted_pending_user_probe_order',
             'evidence_accepted_stopped_by_user', 'closed_stopped_by_user')
            or (isinstance(step, str) and USER_WAIT.search(step) is not None))


def is_terminal(task):
    return (task.get('status') in TERMINAL or task.get('delivery_phase') in TERMINAL
            or task.get('delivery_stage') in ('complete', 'cancelled', 'stopped'))


def source_endpoints(message):
    origin = message.get('from')
    endpoints = values(message, ('from_session_id', 'from_endpoint', 'from_agent_id'))
    if isinstance(origin, dict):
        endpoints.extend(values(origin, ('session_id', 'endpoint', 'agent_id')))
    return endpoints


def owner_fields(record, legacy_sender=False):
    names = ORCHESTRATOR_FIELDS + (('from_session_id', 'from_endpoint') if legacy_sender else ())
    return values(record, names)


def worker_bindings(record, delivery, task):
    binding = record.get('binding')
    return (values(record, ('worker_endpoint', 'worker_session_id'))
            + (values(binding, ('worker_endpoint', 'worker_session_id')) if isinstance(binding, dict) else [])
            + values(delivery, ('assigned_endpoint', 'worker_endpoint'))
            + values(task, ('owner_session_id',)))


def decision_effect(action, step):
    if isinstance(action, dict):
        kind = action.get('kind')
        return NEXT_ACTION_EFFECTS.get(kind, 'reply') if isinstance(kind, str) else 'reply'
    clauses = [clause for clause in LEGACY_CLAUSE.split(action) if not NEGATED_ACTION.search(clause)]
    if any(GATED_DISPATCH.search(clause) for clause in clauses):
        return 'dispatch'
    if step == 'reconcile_g2' and any(ORCHESTRATOR_MERGE.search(clause) for clause in clauses):
        return 'merge'
    if step == 'reconcile_post_merge':
        return 'jira'
    return 'reply'


def concrete_action(action):
    if isinstance(action, dict):
        kind = action.get('kind')
        return isinstance(kind, str) and bool(kind.strip()) and kind not in ('none', 'wait', 'noop')
    return isinstance(action, str) and action.strip().lower() not in ('', 'none', 'n/a', 'no action', 'wait')


def gate_api(receive):
    try:
        directory = str(gate_directory(__file__))
        if directory not in sys.path:
            sys.path.insert(0, directory)
        with receive.no_bytecode_written():
            import dispatch_gate
        return dispatch_gate
    except Exception:
        return None


class PendingWork:
    """A guarded per-cycle view of registrations, source actions and their durable effects."""

    def __init__(self, root, endpoint, status_round, *, target_task=None):
        self.root = root
        self.target_task = checked(UUID, target_task)
        self.endpoint = endpoint
        self.receive = status_round.receive
        self.aware = status_round.parse_aware
        self.projects = self.receive.project_ids(root)

    def read(self, path):
        try:
            return self.receive.envelope(path)
        except HANDLED_FAILURES:
            return {}

    def path(self, *parts):
        return self.root.joinpath(*parts)

    def records(self, *parts, identity='id', record_id=None):
        folder = self.path(*parts)
        try:
            if folder.resolve() != folder or not folder.is_dir():
                return
            paths = sorted(folder.glob('*.json')) if record_id is None else [folder / (record_id + '.json')]
        except HANDLED_FAILURES:
            return
        for path in paths:
            if matches(UUID, path.stem) or identity is None:
                record = self.read(path)
                if record and (identity is None or record.get(identity) == path.stem):
                    yield Record(path, record)

    @cached_property
    def registrations(self):
        with self.receive.no_bytecode_written():
            from coordinator_action import Held, active_identity
        result = {}
        try:
            active = active_identity(self.root)
        except Held:
            active = ()
        for _, record in self.records('sessions', identity=None):
            role, route = record.get('role'), record.get('project')
            if role == 'orchestrator':
                route = 'orchestrator'
                if active is not None:
                    if active and (record.get('agent_id'), record.get('session_id'),
                                   record.get('transition_id')) == active and record.get('status') not in TERMINAL:
                        key = (route, active[0])
                        result[key] = None if key in result else record
                    continue
            elif role != 'worker' or not isinstance(route, str) or route not in self.projects:
                continue
            if record.get('status') in TERMINAL:
                continue
            for field in ('session_id', 'agent_id'):
                endpoint = checked(ENDPOINT, record.get(field))
                if endpoint:
                    key = (route, endpoint)
                    result[key] = None if key in result and result[key] != record else record
        return result

    def registration(self, route, endpoint):
        return self.registrations.get((route, endpoint))

    @cached_property
    def coordinators(self):
        return {endpoint for (route, endpoint), record in self.registrations.items()
                if route == 'orchestrator' and record}

    @cached_property
    def tasks(self):
        result = {}
        for project in sorted(self.projects):
            for item in self.records('tasks', project, record_id=self.target_task):
                task_id = item.path.stem
                if item.data.get('project') == project:
                    result[task_id] = None if task_id in result else item
        return result

    @cached_property
    def deliveries(self):
        items = self.records('deliveries', identity='task_id', record_id=self.target_task)
        return {item.path.stem: item for item in items}

    def task_data(self, task_id):
        task = self.tasks.get(task_id)
        return task.data if task else {}

    def delivery_data(self, task_id):
        delivery = self.deliveries.get(task_id)
        return delivery.data if delivery else {}

    def owns_coordinator_action(self, bindings):
        return agreed(bindings) == self.endpoint if bindings else self.coordinators == {self.endpoint}

    def task_allowed(self, task_id, endpoint=None):
        record = self.task_data(task_id)
        delivery = self.delivery_data(task_id)
        return (record and not held(record) and not is_terminal(record)
                and (endpoint is None or record.get('owner_session_id') in (None, endpoint))
                and not held(delivery) and not is_terminal(delivery))

    def action(self, route, endpoint, kind, step, item, task_id=None, issue_key=None, key=None, **extra):
        registration = self.registration(route, endpoint) or {}
        task = self.task_data(task_id)
        return dict(route=route, endpoint=endpoint, kind=kind, step=step, record_id=item.path.stem,
                    record_path=str(item.path.relative_to(self.root)), task_id=task_id,
                    issue_key=checked(ISSUE, issue_key or item.data.get('issue_key') or item.data.get('issue')
                                      or task.get('issue_key')),
                    action_key=key or item.path.stem, host=registration.get('host'),
                    session_id=registration.get('session_id'), working_directory=registration.get('working_directory'),
                    **extra)

    def routed(self, item, route, endpoint, role):
        routes, endpoints = self.receive.destination(item.data)
        allowed_routes = (None, route, role)
        return (route in routes and all(target in allowed_routes for target in routes)
                and endpoint in endpoints and all(target in (None, endpoint) for target in endpoints))

    def inbox(self, route, record_id=None):
        for item in self.records('inbox', route, record_id=record_id):
            # A duplicate inbox copy must not revive an already processed record.
            if not self.read(self.path('archive', route, item.path.name)):
                yield item

    @cached_property
    def gate(self):
        return gate_api(self.receive)

    def gate_loadable(self):
        return bool(self.gate)

    def gate_check(self, task_item):
        if not self.gate:
            return {}
        try:
            return self.gate.evaluate(self.root, task_item.path)
        except HANDLED_FAILURES:
            return {}

    def execution_binding(self, item, route, endpoint):
        task_id = checked(UUID, item.data.get('task_id'))
        task = self.tasks.get(task_id)
        if (item.data.get('type') != 'execution_request' or not task
                or task.data.get('project') != route or not self.task_allowed(task_id, endpoint)
                or not self.routed(item, route, endpoint, 'worker')):
            return None
        return task

    def dispatch_receipt(self, item, task, route, endpoint):
        if not self.gate:
            return {}
        message = item.data
        receipt_path = message.get('receipt_path')
        directory = self.path('dispatch-gates', task.path.stem)
        if not isinstance(receipt_path, str):
            return {}
        path = self.root / receipt_path
        if path.parent != directory or path.suffix != '.json' or not matches(UUID, path.stem):
            return {}
        inbox_path = str(Path('inbox') / route / item.path.name)
        expected = dict(id=path.stem, schema_version=self.gate.SCHEMA_VERSION, operation='dispatch',
                        root=str(self.root), task_id=task.path.stem, task_path=str(task.path.relative_to(self.root)),
                        project=route, endpoint=endpoint, message_id=item.path.stem, message_path=inbox_path,
                        audit_path=str(path.relative_to(self.root)))
        try:
            receipt = self.gate._read(self.root, path)
            if (message.get('schema_version') == self.gate.SCHEMA_VERSION
                    and self.gate._read(self.root, item.path) == message and isinstance(receipt, dict)
                    and message.get('project') == route and message.get('task_path') == expected['task_path']
                    and receipt.get('allowed') is True and self.gate._hash(message) == receipt.get('message_hash')
                    and all(receipt.get(key) == value for key, value in expected.items())
                    and isinstance(receipt.get('fingerprint'), str)
                    and self.aware(receipt.get('created_at')) is not None):
                return receipt
        except HANDLED_FAILURES + (TypeError,):
            pass
        return {}

    def validation_receipts(self, task, dispatch):
        fields = ('schema_version', 'root', 'task_id', 'task_path', 'project', 'endpoint', 'message_id',
                  'message_path', 'fingerprint')
        dispatched_at = self.aware(dispatch['created_at'])
        for item in self.records('dispatch-gates', task.path.stem):
            receipt = item.data
            recorded = self.aware(receipt.get('created_at'))
            if (receipt.get('operation') == 'validate' and receipt.get('allowed') is True
                    and receipt.get('audit_path') == str(item.path.relative_to(self.root))
                    and all(dispatch[key] == receipt.get(key) for key in fields)
                    and recorded and recorded >= dispatched_at):
                yield receipt

    def archived_assignment_step(self, task, receipt, route, endpoint):
        try:
            if self.gate._worker(self.root, endpoint, route) != receipt.get('worker_fingerprint'):
                return None
        except HANDLED_FAILURES:
            return None
        decision = self.gate_check(task)
        if not decision.get('allowed'):
            return None
        validations = self.validation_receipts(task, receipt)
        if decision.get('fingerprint') == receipt['fingerprint']:
            return 'reconcile_validated_assignment' if next(validations, None) else None

        # A claim legitimately edits the original fingerprint. Without the original
        # task snapshot we cannot distinguish such edits from simultaneous scope changes.
        data = task.data
        claimed = self.aware(data.get('claimed_at'))
        if (data.get('owner_session_id') == endpoint and data.get('status') == 'in_progress'
                and data.get('execution_message_id') == receipt['message_id'] and claimed
                and any(data.get('validation_receipt') == audit['audit_path']
                        and claimed >= self.aware(audit['created_at']) for audit in validations)):
            return 'reconcile_archived_claim'
        return None

    def inbox_dispatch_valid(self, item, endpoint):
        try:
            return self.gate._validate(self.root, item.path, endpoint).get('allowed') is True
        except HANDLED_FAILURES + (TypeError, KeyError):
            return False

    def execution_progressed(self, item, task, route, endpoint):
        message_id = item.path.stem
        record = task.data
        if (record.get('execution_message_id') == message_id
                and self.aware(record.get('execution_started_at') or record.get('started_at'))):
            return True
        delivery = self.delivery_data(task.path.stem)
        if (delivery.get('dispatch_message') == str(Path('inbox') / route / item.path.name)
                and self.aware(delivery.get('execution_started_at'))):
            return True
        return self.worker_progress(route, endpoint, message_id, task.path.stem, executing=True)

    @cached_property
    def worker_replies(self):
        result = defaultdict(list)
        collections = [('inbox', 'orchestrator'), ('archive', 'orchestrator')]
        collections.extend(('outbox', route) for route in sorted(self.projects))
        for bucket, route in collections:
            for item in self.records(bucket, route):
                reply = checked(UUID, item.data.get('in_reply_to'))
                if reply and self.aware(item.data.get('created_at')):
                    result[reply].append(item.data)
        return result

    def worker_progress(self, route, endpoint, record_id, task_id, *, executing=False):
        for reply in self.worker_replies.get(record_id, []):
            if (self.receive.sender_project(reply) != route or agreed(source_endpoints(reply)) != endpoint
                    or reply.get('task_id') != task_id or reply.get('type') == 'status_report'
                    or reply.get('executable') is True):
                continue
            kind = reply.get('type')
            if (kind in ('progress_report', 'execution_started', 'task_result', 'completion_report',
                         'post_merge_report', 'g1_request', 'g2_request', 'baseline_report', 'final_report')
                    or reply.get('status') in ACTIVE
                    or (not executing and kind in ('ack', 'acknowledgement', 'decision_ack'))):
                return True
        return False

    def worker_execution(self, route, endpoint, inbox_items, *, target_task=None):
        candidates = {}
        for bucket, items in (('inbox', inbox_items), ('archive', self.records('archive', route))):
            for item in items:
                if target_task is not None and item.data.get('task_id') != target_task:
                    continue
                task = self.execution_binding(item, route, endpoint)
                created = self.aware(item.data.get('created_at'))
                if not task or not created:
                    continue
                receipt = self.dispatch_receipt(item, task, route, endpoint)
                if not receipt:
                    continue
                newest = candidates.get(task.path.stem)
                if newest is None or created > newest[0]:
                    candidates[task.path.stem] = created, bucket, item, task, receipt
        for _, bucket, item, task, receipt in candidates.values():
            if self.execution_progressed(item, task, route, endpoint):
                continue
            if bucket == 'archive':
                step = self.archived_assignment_step(task, receipt, route, endpoint)
                if not step:
                    continue
                kind = 'validated_assignment'
            else:
                if not self.inbox_dispatch_valid(item, endpoint):
                    continue
                kind, step = 'execution_request', 'validate_assignment'
            yield self.action(route, endpoint, kind, step, item, task.path.stem,
                              requires_fresh_dispatch=step == 'reconcile_archived_claim')

    def worker_work(self, route, endpoint):
        items = list(self.inbox(route))
        yield from self.worker_execution(route, endpoint, items)
        yield from self.worker_messages(route, endpoint, items)

    def worker_messages(self, route, endpoint, items):
        for item in items:
            data = item.data
            message_type = data.get('type')
            decision = message_type in WORKER_DECISIONS
            if not decision and message_type not in WORKER_COORDINATION:
                continue
            task_id = checked(UUID, data.get('task_id'))
            issue_only = not decision and data.get('task_id') is None and matches(ISSUE, data.get('issue_key'))
            bound_task = (task_id and self.task_allowed(task_id, endpoint)
                          and self.task_data(task_id).get('project') == route)
            senders = source_endpoints(data)
            if (not (bound_task or issue_only) or held(data)
                    or data.get('executable') is True or not self.aware(data.get('created_at'))
                    or self.receive.sender_project(data) != 'orchestrator'
                    or (senders and not self.registration('orchestrator', agreed(senders)))
                    or not self.routed(item, route, endpoint, 'worker')
                    or self.worker_progress(route, endpoint, item.path.stem, task_id)):
                continue
            if message_type in ('g1_decision', 'g2_decision', 'gate_decision') and not self.gate_check(
                    self.tasks[task_id]).get('allowed'):
                continue
            kind = 'worker_decision' if decision else 'worker_coordination'
            step = 'read_decision' if decision else 'inspect_coordination'
            yield self.action(route, endpoint, kind, step, item, task_id)

    def request_step(self, data):
        kind = data.get('type')
        if kind == 'status_report':
            blocker = data.get('blocker')
            if (data.get('status') == 'blocked' and isinstance(blocker, dict)
                    and matches(UUID, data.get('task_id'))
                    and isinstance(blocker.get('question'), str) and blocker['question'].strip()):
                return 'decide_blocker'
            return None
        return REQUESTS.get(kind) if isinstance(kind, str) else None

    def original_sender(self, route, reply):
        request_id = checked(UUID, reply.get('in_reply_to'))
        if not request_id:
            return []
        bindings = []
        for bucket, to in (('inbox', route), ('archive', route), ('outbox', 'orchestrator')):
            original = self.read(self.path(bucket, to, request_id + '.json'))
            if original.get('id') == request_id:
                bindings.extend(source_endpoints(original))
        return bindings

    def coordinator_inbox(self, decisions, record_id=None):
        for item in self.inbox('orchestrator', record_id):
            data = item.data
            step = self.request_step(data)
            if not step or held(data) or not self.aware(data.get('created_at')):
                continue
            if not self.receive.valid_message(data, self.projects):
                continue
            task_id = checked(UUID, data.get('task_id'))
            route = self.receive.sender_project(data)
            task = self.task_data(task_id)
            if task_id and (not task or task.get('project') != route or held(task)):
                continue
            decision = decisions.get((task_id, item.path.stem))
            if decision and self.owns_coordinator_action(
                    self.decision_owners(decision[1], task_id, item.path.stem)):
                continue
            source = source_endpoints(data)
            if not source and task:
                source = values(task, ('owner_session_id',))
            sender = agreed(source)
            if (not self.registration(route, sender)
                    or (step in ('review_g1', 'review_g2', 'review_gate', 'review_resume')
                        and task.get('owner_session_id') not in (None, sender))):
                continue
            routes, destinations = self.receive.destination(data)
            if 'orchestrator' not in routes or not same_or_unbound(
                    [route for route in routes if route is not None], 'orchestrator'):
                continue
            delivery = self.delivery_data(task_id)
            bindings = [target for target in destinations if target is not None]
            bindings.extend(owner_fields(delivery))
            bindings.extend(self.original_sender(route, data))
            if not held(delivery) and self.owns_coordinator_action(bindings):
                yield self.action('orchestrator', self.endpoint, 'orchestrator_request', step, item, task_id)

    def coordinator_incidents(self, record_id=None):
        registration = self.registration('orchestrator', self.endpoint) or {}
        if record_id is None:
            incidents = self.receive.open_incidents(self.root)
        else:
            folder = self.path('incidents')
            try:
                if folder.resolve() != folder:
                    return
                incident = self.receive.open_incident(folder / record_id)
            except HANDLED_FAILURES:
                return
            incidents = [incident] if incident else []
        for incident in incidents:
            yield dict(route='orchestrator', endpoint=self.endpoint, kind='incident', step='review_incident',
                       record_id=incident['id'], record_path=incident['path'], task_id=None, issue_key=None,
                       action_key='incident:' + incident['id'], host=registration.get('host'),
                       session_id=registration.get('session_id'),
                       working_directory=registration.get('working_directory'))

    @cached_property
    def decisions(self):
        result = defaultdict(list)
        for task_id in sorted(self.tasks):
            for item in self.records('decisions', task_id):
                decision = item.data
                when = self.aware(decision.get('decided_at') or decision.get('created_at'))
                if decision.get('task_id') != task_id or not when:
                    continue
                request = checked(UUID, decision.get('request_id')) or item.path.stem
                result[task_id, request].append((when, item))
        return {key: sorted(records, key=lambda pair: (pair[0], pair[1].path.stem))[-1]
                for key, records in result.items()}

    def decision_reply_exists(self, item, task_id, request_id):
        data = item.data
        outbound = checked(UUID, data.get('outbound_message_id'))
        task, delivery = self.task_data(task_id), self.delivery_data(task_id)
        route = task.get('project')
        bindings = worker_bindings(data, delivery, task)
        endpoint = agreed(bindings)
        if not outbound or not isinstance(route, str) or (bindings and not endpoint):
            return False
        for bucket, to in (('inbox', route), ('archive', route)):
            reply = self.read(self.path(bucket, to, outbound + '.json'))
            routes, endpoints = self.receive.destination(reply)
            if (reply.get('id') == outbound and reply.get('task_id') == task_id
                    and reply.get('in_reply_to') in (item.path.stem, request_id)
                    and reply.get('executable') is not True and route in routes
                    and all(target in (None, route, 'worker') for target in routes)
                    and (not endpoint or (endpoint in endpoints
                                          and all(target in (None, endpoint) for target in endpoints)))):
                return True
        return False

    def decision_owners(self, item, task_id, request_id):
        result = owner_fields(item.data, legacy_sender=True) + owner_fields(self.delivery_data(task_id))
        for bucket in ('inbox', 'archive'):
            original = self.read(self.path(bucket, 'orchestrator', request_id + '.json'))
            if (original.get('id') != request_id or original.get('task_id') != task_id
                    or not self.receive.valid_message(original, self.projects)):
                continue
            routes, endpoints = self.receive.destination(original)
            if 'orchestrator' in routes and all(route in (None, 'orchestrator') for route in routes):
                result.extend(target for target in endpoints if target is not None)
        return result

    def dispatch_after(self, item, task_id, when):
        # A dispatch needs an envelope as well as a receipt; a check or orphaned receipt is not an effect.
        task, delivery = self.task_data(task_id), self.delivery_data(task_id)
        route = task.get('project')
        bindings = worker_bindings(item.data, delivery, task)
        owner = agreed(bindings)
        if not isinstance(route, str) or (bindings and not owner):
            return False
        action = item.data.get('next_action')
        identifiers = values(item.data, ('dispatch_message_id', 'execution_message_id'))
        if isinstance(action, dict):
            identifiers.extend(values(action, ('message_id',)))
        for bucket in ('inbox', 'archive'):
            for envelope in self.records(bucket, route):
                data = envelope.data
                created = self.aware(data.get('created_at'))
                endpoint = checked(ENDPOINT, data.get('intended_endpoint'))
                if (data.get('task_id') != task_id or data.get('type') != 'execution_request'
                        or not endpoint or (owner and endpoint != owner) or not created or created < when
                        or not same_or_unbound(identifiers, envelope.path.stem)):
                    continue
                links = values(data, ('in_reply_to', 'decision_id'))
                if any(link not in (item.path.stem, item.data.get('request_id')) for link in links):
                    continue
                task_item = self.tasks[task_id]
                receipt = self.dispatch_receipt(envelope, task_item, route, endpoint)
                if not receipt:
                    continue
                if bucket == 'inbox' and self.inbox_dispatch_valid(envelope, endpoint):
                    return True
                if bucket == 'archive' and (
                        self.archived_assignment_step(task_item, receipt, route, endpoint)
                        == 'reconcile_validated_assignment'
                        or (self.execution_progressed(envelope, task_item, route, endpoint)
                            and next(self.validation_receipts(task_item, receipt), None))):
                    return True
        return False

    def decision_progress(self, item, task_id, request_id, when, step, effect, action):
        data = item.data
        task, delivery = self.task_data(task_id), self.delivery_data(task_id)
        structured = action if isinstance(action, dict) else {}
        if data.get('action_state') in ACTIVE or structured.get('state') in ACTIVE:
            return True
        if step in ('reconcile_g1', 'reconcile_g2', 'reconcile_blocker') and (
                is_terminal(task) or is_terminal(delivery)):
            return True
        reply = self.decision_reply_exists(item, task_id, request_id)
        if effect == 'dispatch':
            return self.dispatch_after(item, task_id, when)
        if effect == 'merge':
            return (delivery.get('g2_decision') in (item.path.stem, str(item.path.relative_to(self.root)))
                    and isinstance(delivery.get('merge_sha'), str) and bool(delivery['merge_sha']))
        if effect == 'jira':
            issue = checked(ISSUE, data.get('issue_key') or task.get('issue_key') or delivery.get('issue_key'))
            if issue:
                return self.jira_effect(item, issue)
            return reply and is_terminal(delivery)
        return reply

    def coordinator_decisions(self, record_id=None):
        for (task_id, request_id), (when, item) in self.decisions.items():
            if record_id is not None and item.path.stem != record_id:
                continue
            data = item.data
            tag = data.get('decision_type') or data.get('type')
            step = DECISIONS.get(tag) if isinstance(tag, str) else None
            action = data.get('next_action')
            if (not step or data.get('verdict', data.get('decision')) not in ACCEPTED
                    or not concrete_action(action) or held(data) or data.get('canonical_decision')):
                continue
            task, delivery = self.task_data(task_id), self.delivery_data(task_id)
            bindings = self.decision_owners(item, task_id, request_id)
            if not task or held(task) or held(delivery) or not self.owns_coordinator_action(bindings):
                continue
            effect = decision_effect(action, step)
            if effect == 'dispatch' and not self.gate_check(self.tasks[task_id]).get('allowed'):
                continue
            if not self.decision_progress(item, task_id, request_id, when, step, effect, action):
                yield self.action('orchestrator', self.endpoint, 'orchestrator_decision', step, item,
                                  task_id, key=request_id)

    @cached_property
    def jira_records(self):
        return self.read_jira_records()

    def read_jira_records(self, record_id=None):
        result = {}
        for folder, time_field in (('pending', 'queued_at'), ('done', 'completed_at')):
            result[folder] = [item for item in self.records('jira-sync', folder, record_id=record_id)
                              if matches(ISSUE, item.data.get('issue'))
                              and item.data.get('event') in JIRA_EVENTS
                              and self.aware(item.data.get(time_field))
                              and (folder != 'done' or item.data.get('outcome') in ('applied', 'skipped'))]
        return result

    def jira_effect(self, decision, issue):
        path = str(decision.path.relative_to(self.root))
        delivery = self.delivery_data(decision.data.get('task_id'))
        request_id = checked(UUID, delivery.get('jira_verified_request_id'))
        bound_decision = delivery.get('post_merge_decision') in (decision.path.stem, path)
        for item in self.jira_records['pending'] + self.jira_records['done']:
            data = item.data
            if (data.get('event') == 'verified' and data.get('issue') == issue
                    and (data.get('ref') == path or (bound_decision and request_id == item.path.stem))):
                return True
        return False

    def jira_reference(self, ref, issue):
        """Resolve known relative protocol references; invalid references cannot imply ownership."""
        if ref in (None, ''):
            return None, {}
        if not isinstance(ref, str):
            return None, None
        path = Path(ref)
        parts = path.parts
        if path.is_absolute() or '..' in parts:
            return None, None
        if not ref.startswith(('decisions/', 'deliveries/', 'dispatch-gates/')):
            return None, {}
        if path.suffix != '.json' or not matches(UUID, path.stem):
            return None, None
        if parts[0] == 'deliveries' and len(parts) == 2:
            record = self.delivery_data(path.stem)
            return path.stem, record or None
        if len(parts) != 3 or not (matches(UUID, parts[1]) or parts[1] == issue):
            return None, None
        record = self.read(self.path(*parts))
        task_id = parts[1] if matches(UUID, parts[1]) else None
        if not record or record.get('id') != path.stem or (task_id and record.get('task_id') != task_id):
            return None, None
        return task_id, record

    def jira_owner(self, item):
        data = item.data
        issue = data['issue']
        task_id, reference = self.jira_reference(data.get('ref'), issue)
        if reference is None or held(reference) or held(data):
            return None, False
        reference_issue = reference.get('issue_key') or reference.get('issue')
        if reference_issue and reference_issue != issue:
            return None, False
        bindings = owner_fields(data) + owner_fields(reference, legacy_sender=True)
        if task_id:
            task, delivery = self.task_data(task_id), self.delivery_data(task_id)
            if (task.get('issue_key') not in (None, issue) or delivery.get('issue_key') not in (None, issue)
                    or held(task) or held(delivery)):
                return None, False
            bindings.extend(owner_fields(delivery))
        else:
            linked = [identity for identity, delivery in self.deliveries.items()
                      if delivery.data.get('issue_key') == issue or self.task_data(identity).get('issue_key') == issue]
            if len(linked) == 1:
                task_id = linked[0]
            if any(held(self.delivery_data(identity)) or held(self.task_data(identity)) for identity in linked):
                return None, False
            for identity in linked:
                bindings.extend(owner_fields(self.delivery_data(identity)))
        return task_id, self.owns_coordinator_action(bindings)

    def jira_work(self, record_id=None):
        records = self.jira_records if record_id is None else self.read_jira_records(record_id)
        done = {(item.path.stem, item.data['issue'], item.data['event']) for item in records['done']}
        for item in records['pending']:
            event, issue = item.data['event'], item.data['issue']
            if (item.path.stem, issue, event) not in done:
                task_id, own = self.jira_owner(item)
                if own:
                    yield self.action('orchestrator', self.endpoint, 'jira_sync', 'jira_' + event,
                                      item, task_id, issue, jira_event=event)


def next_work_status(root, endpoint, status_round):
    """Inspect the same authorized goal and release evidence used at completion acceptance."""
    try:
        with status_round.receive.no_bytecode_written():
            from next_work import inspect_next
            return inspect_next(root, endpoint)
    except Exception:  # Existing status and inbox recovery also run on partial installations.
        return dict(reason='scheduler_unavailable', opportunities=[], blocked=[])


def capacity_actions(work, registration, report):
    for candidate in report['opportunities']:
        identity = ':'.join(('next_work', candidate['goal_id'], candidate['completed_task_id'],
                             candidate['worker_endpoint'], candidate['task_id'], candidate['work_kind']))
        yield dict(candidate, route='orchestrator', endpoint=work.endpoint, kind='next_work',
                   action_key=identity, host=registration.get('host'), session_id=registration.get('session_id'),
                   working_directory=registration.get('working_directory'))


def pending_for_reminder(root, reminder, status_round):
    """Re-read only the relevant rules and their current evidence, including competing assignments."""
    route, endpoint = reminder['route'], reminder['endpoint']
    kind, record_id = reminder['kind'], reminder['record_id']
    # Jira ownership can depend on other deliveries for the same issue.
    target_task = None if kind == 'jira_sync' else reminder.get('task_id')
    work = PendingWork(root, reminder['orchestrator_endpoint'], status_round, target_task=target_task)
    coordinator = work.registration('orchestrator', work.endpoint)
    recipient = work.registration(route, endpoint)
    if not coordinator or held(coordinator) or not recipient or held(recipient) or not matches(UUID, record_id):
        return
    if route != 'orchestrator':
        if kind in ('worker_decision', 'worker_coordination'):
            yield from work.worker_messages(route, endpoint, work.inbox(route, record_id))
        elif kind in ('execution_request', 'validated_assignment') and matches(UUID, reminder.get('task_id')):
            yield from work.worker_execution(route, endpoint, work.inbox(route), target_task=reminder['task_id'])
    elif endpoint == work.endpoint:
        if kind == 'incident':
            yield from work.coordinator_incidents(record_id)
        elif kind == 'orchestrator_request':
            yield from work.coordinator_inbox(work.decisions, record_id)
        elif kind == 'orchestrator_decision':
            yield from work.coordinator_decisions(record_id)
        elif kind == 'jira_sync':
            yield from work.jira_work(record_id)
        elif kind == 'next_work':
            yield from capacity_actions(work, coordinator, next_work_status(root, endpoint, status_round))


def pending_work(root, orchestrator_endpoint, status_round, *, next_status=None):
    """Return reminders only for existing actions bound to the active coordinator or a registered worker."""
    work = PendingWork(root, orchestrator_endpoint, status_round)
    coordinator = work.registration('orchestrator', orchestrator_endpoint)
    if not coordinator or held(coordinator):
        return []
    result = [*work.jira_work(), *work.coordinator_decisions(), *work.coordinator_inbox(work.decisions),
              *work.coordinator_incidents()]
    if next_status is None:
        next_status = next_work_status(root, orchestrator_endpoint, status_round)
    result.extend(capacity_actions(work, coordinator, next_status))
    for (route, endpoint), registration in sorted(work.registrations.items()):
        if route != 'orchestrator' and registration and not held(registration):
            result.extend(work.worker_work(route, endpoint))
    return result
