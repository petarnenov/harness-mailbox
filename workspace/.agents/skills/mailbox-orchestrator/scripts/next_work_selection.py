"""Project accepted completions onto the explicitly ordered scope of one coordinator."""
import os
import uuid
from functools import cached_property
from pathlib import Path

import issue_snapshots
import new_task
import pending_wake_work as pending
import work_wake

BASELINE = 'Inspect existing implementation and evidence, then prepare G1. No implementation or publication.'
VERIFY = 'Verify the integrated revision against the original criteria and report evidence. Do not reimplement.'
IMPLEMENT = 'Implement only the accepted G1 plan in the bound project worktree; stop at G2 for review.'
BOUNDS = {'baseline_g1': BASELINE, 'verification': VERIFY, 'implementation': IMPLEMENT}
REPORTS = ('post_merge_report', 'post_merge_verified', 'post_merge_verification', 'verification_update',
           'final_report', 'completion_report', 'task_result')
BASELINES = ('baseline_g1', 'baseline', 'investigation', 'intake_baseline', 'intake_planning', 'evidence')
DECISIONS = ('post_merge', 'post_merge_decision', 'post_merge_verification', 'completion_accepted')
ACCEPT = ('accepted', 'approved', 'accepted_complete')
FINISHED = ('done', 'completed', 'closed', 'verified_done')
TERMINAL = (*pending.TERMINAL, 'verified_done')


def assignment_id(completed):
    return str(uuid.uuid5(uuid.UUID(completed), 'next-work-assignment'))


def draft_id(goal, project, issue, kind):
    return str(uuid.uuid5(uuid.UUID(goal), f'{project}/{issue}/{kind}'))


def confirmed(decision):
    return not limited(decision) and decision.get('decision', decision.get('verdict')) in ACCEPT


def has_evidence(value):
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, dict):
        value = list(value.values())
    return isinstance(value, list) and any(has_evidence(item) for item in value)


def limited(record):
    return pending.held(record) or record.get('status') in ('quota_hold', 'quota_exhausted', 'suspended')


def issue_keys(task):
    keys = task.get('issue_keys') or []
    if not isinstance(keys, list):
        raise ValueError('Invalid issue mapping')
    return {k for k in [*keys, task.get('issue_key')] if pending.matches(pending.ISSUE, k)}


class Selection:
    def __init__(self, view, goal):
        self.view = view
        self.goal = goal
        self.root = view.root
        self.check_details = {}
        self.gate = view.gate
        if self.gate is None:
            raise ValueError('Dependency gate unavailable')

    @cached_property
    def dashboard(self):
        return self.gate.build_dashboard(self.root)

    @cached_property
    def issues(self):
        return {i['key']: i for i in self.dashboard['issues']}

    def linked_issues(self, task_id):
        return issue_keys(self.view.task_data(task_id)) | {key for key, issue in self.issues.items()
                                                          if task_id in issue['task_ids']}

    def most_specific(self, keys):
        if len(keys) < 2:
            return next(iter(keys), None)
        # The normal allocation links a Sub-task and its Story. Sibling
        # issues have no single remainder that this bounded selector can use.
        parents = {edge['from'].removeprefix('issue:') for edge in self.dashboard['graph']['edges']
                   if edge['kind'] == 'membership' and edge['to'].removeprefix('issue:') in keys}
        leaves = keys - parents
        return next(iter(leaves)) if len(leaves) == 1 else None

    @cached_property
    def source_issues(self):
        records = {}
        for path in issue_snapshots.epic_snapshot_paths(self.root):
            for key, issue in issue_snapshots.issue_records(self.gate._read(self.root, path)):
                records.setdefault(key, []).append(issue)
        return records

    @cached_property
    def assignments(self):
        records = {}
        for path in self.root.glob('next-work/assignments/*.json'):
            row = self.gate._read(self.root, path)
            required_ids = ('id', 'message_id', 'completed_task_id', 'task_id', 'worker_endpoint',
                            'orchestrator_endpoint', 'goal_id', 'record_id')
            if (not all(pending.matches(pending.UUID, row.get(k)) for k in required_ids)
                    or row['id'] != path.stem or row['message_id'] != path.stem
                    or assignment_id(row['completed_task_id']) != path.stem
                    or row['project'] not in self.view.projects or row['work_kind'] not in BOUNDS
                    or row['record_path'] != f"decisions/{row['completed_task_id']}/{row['record_id']}.json"):
                raise ValueError('Invalid assignment binding')
            records[path.stem] = row
        return records

    def corroborate(self, item, task_id, request_id, *, require_acceptance=True):
        decision = item.data
        if ((decision.get('decision_type') or decision.get('type')) not in DECISIONS
                or (require_acceptance and not confirmed(decision))):
            return None
        task, delivery = self.view.task_data(task_id), self.view.delivery_data(task_id)
        project = task.get('project')
        worker = pending.agreed(pending.worker_bindings(decision, delivery, task))
        owners = self.view.decision_owners(item, task_id, request_id)
        phases = [v for r in (task, delivery) for v in pending.values(r, ('delivery_stage', 'delivery_phase'))]
        if (not worker or not self.view.registration(project, worker) or not owners
                or not self.view.owns_coordinator_action(owners)
                or decision.get('project', project) != project or delivery.get('project', project) != project
                or limited(task) or limited(delivery) or task.get('status') not in FINISHED
                or not any(has_evidence(task.get(key)) for key in
                           ('evidence', 'acceptance_criterion_evidence', 'acceptance_criteria_evidence'))
                or phases and not any(v in ('complete', 'completed', 'integration_verified') for v in phases)
                or not self.accepted_report(task_id, request_id, worker, project)):
            return None
        return dict(worker_endpoint=worker, project=project, completed_task_id=task_id,
                    record_id=item.path.stem, record_path=str(item.path.relative_to(self.root)),
                    orchestrator_endpoint=self.view.endpoint)

    def original_acceptance(self, source):
        task_id = source['completed_task_id']
        intent = self.assignments.get(assignment_id(task_id))
        if not intent or intent['goal_id'] != self.goal['id'] or source['record_id'] == intent['record_id']:
            return source
        # A later decision may answer the same request and hide the first one in
        # the latest-per-request index. The intent still points to its immutable source.
        path = self.root / intent['record_path']
        data = self.view.read(path)
        if data.get('id') != path.stem or data.get('task_id') != task_id:
            return None
        request = pending.checked(pending.UUID, data.get('request_id')) or path.stem
        previous = self.corroborate(pending.Record(path, data), task_id, request)
        if (previous and all(v == intent.get(k) for k, v in previous.items())
                and all(previous[k] == source[k] for k in
                        ('worker_endpoint', 'project', 'completed_task_id', 'orchestrator_endpoint'))):
            return dict(previous, goal_id=self.goal['id'])

    def accepted(self):
        """Only the newest corroborated outcome for each worker can yield capacity."""
        latest = {}
        for (task_id, request_id), (when, item) in self.view.decisions.items():
            if when < self.view.aware(self.goal['activated_at']):
                continue
            bindings = self.corroborate(item, task_id, request_id, require_acceptance=False)
            if not bindings:
                continue
            worker = bindings['worker_endpoint']
            if worker not in latest or (when, item.path.stem) > latest[worker][:2]:
                source = dict(bindings, goal_id=self.goal['id']) if confirmed(item.data) else None
                latest[worker] = (when, item.path.stem, source)
        for _, _, source in sorted(latest.values(), key=lambda row: (row[0], row[1])):
            if source is None:
                continue
            task_id = source['completed_task_id']
            owned = {'task:' + task_id} | {'issue:' + k for k in self.linked_issues(task_id)}
            if owned.intersection(self.goal['scope']):
                bound_source = self.original_acceptance(source)
                if bound_source:
                    yield bound_source

    def accepted_report(self, task_id, request_id, worker, project):
        for bucket in ('inbox', 'archive'):
            report = self.view.read(self.view.path(bucket, 'orchestrator', request_id + '.json'))
            routes, endpoints = self.view.receive.destination(report)
            if (report.get('id') == request_id and report.get('task_id') == task_id
                    and report.get('type') in REPORTS and self.view.receive.valid_message(report, self.view.projects)
                    and self.view.receive.sender_project(report) == project
                    and pending.agreed(pending.source_endpoints(report)) == worker
                    and 'orchestrator' in routes and all(r in (None, 'orchestrator') for r in routes)
                    and pending.same_or_unbound([e for e in endpoints if e is not None], self.view.endpoint)):
                return True
        return False

    def effect(self, decision):
        task = self.view.tasks.get(decision['task_id'])
        if task:
            for bucket in ('inbox', 'archive'):
                path = self.view.path(bucket, decision['project'], decision['message_id'] + '.json')
                message = pending.Record(path, self.view.read(path))
                receipt = self.view.dispatch_receipt(message, task, decision['project'], decision['worker_endpoint'])
                if receipt:
                    reason = 'already_dispatched'
                    if bucket == 'inbox' and not self.view.inbox_dispatch_valid(message, decision['worker_endpoint']):
                        reason = 'dispatch_needs_reconciliation'
                    return dict(reason=reason, receipt_path=receipt['audit_path'],
                                message_path=str(path.relative_to(self.root)))

    def capacity_reason(self, source):
        route, worker = source['project'], source['worker_endpoint']
        reg = self.view.registration(route, worker)
        if limited(reg) or work_wake.control_state(self.root, worker) != 'active':
            return 'worker_held'
        self.gate._worker(self.root, worker, route)
        aliases = {s for s in [worker, reg.get('session_id'), reg.get('agent_id')] if s}
        for task in self.view.tasks.values():
            if not task:
                return 'ambiguous_task'
            data = task.data
            delivery = self.view.delivery_data(task.path.stem)
            bound = pending.worker_bindings({}, delivery, data)
            lock = task.path.with_suffix('.lock')
            if os.path.lexists(lock):
                owner_path = lock / 'owner.json'
                if lock.is_symlink() or not lock.is_dir():
                    return 'active_lock'
                owners = []
                if os.path.lexists(owner_path):
                    owner = self.gate._read(self.root, owner_path)
                    owners = pending.values(owner, ('session_id', 'agent_id', 'owner_session_id',
                                                    'worker_endpoint', 'endpoint', 'from_session_id'))
                if aliases.intersection(bound + owners) or (not bound and not owners and data['project'] == route):
                    return 'active_lock'
            if (aliases.intersection(bound) and data.get('status') not in TERMINAL
                    and data.get('status') != 'pending'):
                return 'worker_busy'
        for lock in self.root.glob('tasks/' + route + '/*.lock'):
            if lock.stem not in self.view.tasks:
                return 'active_lock'
        for decision in self.assignments.values():
            if (decision['worker_endpoint'] in aliases and decision['completed_task_id'] != source['completed_task_id']
                    and self.view.task_data(decision['task_id']).get('status') not in TERMINAL):
                return 'assignment_pending'
        for bucket in ('inbox', 'archive'):
            for envelope in self.view.records(bucket, route):
                data = envelope.data
                if data.get('type') != 'execution_request' or data.get('intended_endpoint') not in aliases:
                    continue
                task = self.view.tasks.get(data.get('task_id'))
                if not task or task.data.get('status') in TERMINAL:
                    continue
                if bucket == 'inbox':
                    return 'assignment_pending'
                receipt = self.view.dispatch_receipt(envelope, task, route, data['intended_endpoint'])
                if receipt and next(self.view.validation_receipts(task, receipt), None):
                    return 'assignment_pending'
        return None

    def reserved_tasks(self, source):
        worker = source['worker_endpoint']
        reg = self.view.registration(source['project'], worker)
        aliases = {v for v in [worker, reg.get('agent_id'), reg.get('session_id')] if v}
        return {item.path.stem for item in self.view.tasks.values() if item.data.get('status') == 'pending'
                and aliases.intersection(pending.worker_bindings({}, self.view.delivery_data(item.path.stem), item.data))}

    def issue_kind(self, key, route, existing=False):
        issue = self.issues.get(key)
        if not issue or issue['missing_record'] or issue['conflict']:
            return None, 'issue_unavailable'
        if issue['recorded_local_status'] not in ('pending', 'in_progress', 'awaiting_verification',
                                                   'verified_done', 'blocked', 'deferred'):
            return None, 'issue_unavailable'
        if route not in issue['projects'] or (not existing and issue['projects'] != [route]):
            return None, 'project_mismatch'
        delivery = issue['delivery']
        if issue['verified'] or delivery['stage'] in ('complete', 'deferred'):
            return None, 'issue_finished_or_deferred'
        # The display aggregates blockers from all sibling tasks; a prepared task
        # is checked against its own inherited dependency graph by the exact gate.
        if any(limited(r) or r.get('blockers') or r.get('local_status') == 'blocked'
               for r in self.source_issues.get(key, [])):
            return None, 'issue_blocked'
        if not existing:
            denied = self.gate_denial(self.gate.evaluate_issue_scope(self.root, key))
            if denied:
                return None, denied
            if delivery['blocked']:
                return None, 'issue_blocked'
        if issue['local_status'] == 'awaiting_verification':
            return 'verification', None
        if delivery['stage'] == 'verification':
            source_records = self.source_issues.get(key, [])
            explicit = any((r.get('delivery') or {}).get('stage') == 'verification'
                           or r.get('baseline_status') == 'complete' for r in source_records)
            prep_only = issue['task_ids'] and all(self.view.task_data(i).get('task_kind')
                in BASELINES for i in issue['task_ids'])
            return ('baseline_g1' if prep_only and not explicit else 'verification'), None
        if delivery['stage'] in ('ready', 'implementation', 'review'):
            return ('implementation', None) if existing else (None, 'existing_delivery_requires_reconciliation')
        return 'baseline_g1', None

    def gate_denial(self, result):
        if result.get('allowed'):
            return None
        unmet = []
        for line in result.get('reasons', []):
            if line.startswith('Unmet prerequisite: '):
                ref = line.removeprefix('Unmet prerequisite: ')
                category, _, key = ref.partition(':')
                if ((category in ('issue', 'epic') and pending.matches(pending.ISSUE, key))
                        or (category == 'task' and pending.matches(pending.UUID, key))):
                    unmet.append(ref)
        if unmet:
            self.check_details['unmet_prerequisites'] = sorted(set(unmet))
        return 'dependency_blocked' if unmet else 'dependency_gate_denied'

    def implementation_gate(self, task, delivery, source):
        # A dispatch can only carry the exact plan, worker and branch accepted at G1.
        decisions = [(when, item) for (task_id, _), (when, item) in self.view.decisions.items()
                     if task_id == task['id'] and (item.data.get('decision_type') or item.data.get('type'))
                     in ('g1', 'g1_decision', 'g2', 'g2_decision')]
        if not decisions:
            return False
        _, item = max(decisions, key=lambda row: (row[0], row[1].path.stem))
        decision = item.data
        revision = delivery.get('plan_revision')
        branch = delivery.get('integration_branch')
        registration = self.view.registration(source['project'], source['worker_endpoint'])
        return bool((decision.get('decision_type') or decision.get('type')) in ('g1', 'g1_decision')
                    and decision.get('verdict', decision.get('decision')) in ACCEPT
                    and not limited(decision) and decision.get('project', source['project']) == source['project']
                    and delivery.get('g1_decision_id') == item.path.stem
                    and pending.agreed(pending.owner_fields(decision, legacy_sender=True)) == self.view.endpoint
                    and pending.agreed(pending.worker_bindings(decision, delivery, task)) == source['worker_endpoint']
                    and has_evidence(delivery.get('baseline_report') or delivery.get('baseline_reports'))
                    and isinstance(revision, str) and revision.strip() and decision.get('plan_revision') == revision
                    and task.get('plan_revision', revision) == revision
                    and isinstance(branch, str) and branch.strip() and decision.get('integration_branch') == branch
                    and registration.get('integration_branch', branch) == branch)

    def task_candidate(self, task_id, source):
        task = self.view.tasks.get(task_id)
        if not task:
            return None, 'task_unavailable'
        data = task.data
        if data.get('project') != source['project']:
            return None, 'project_mismatch'
        if os.path.lexists(task.path.with_suffix('.lock')):
            return None, 'active_lock'
        delivery = self.view.delivery_data(task_id)
        bound = pending.worker_bindings({}, delivery, data)
        if (data.get('status') != 'pending' or limited(data) or limited(delivery)
                or not pending.same_or_unbound(bound, source['worker_endpoint'])):
            return None, 'task_unavailable'
        for bucket in ('inbox', 'archive'):
            for message in self.view.records(bucket, data['project']):
                if message.data.get('type') == 'execution_request' and message.data.get('task_id') == task_id:
                    if bucket == 'inbox':
                        return None, 'assignment_pending'
                    receipt = self.view.dispatch_receipt(message, task, data['project'], message.data.get('intended_endpoint'))
                    if receipt and next(self.view.validation_receipts(task, receipt), None):
                        return None, 'assignment_pending'
        for other in self.assignments.values():
            if other['task_id'] == task_id and other['completed_task_id'] != source['completed_task_id']:
                return None, 'assignment_pending'
        keys = self.linked_issues(task_id)
        key = self.most_specific(keys)
        if keys and not key:
            return None, 'ambiguous_scope'
        kind, reason = self.issue_kind(key, data['project'], existing=True) if key else ('baseline_g1', None)
        if reason:
            return None, reason
        explicit = data.get('task_kind')
        if explicit not in (*BASELINES, None, 'execution', 'implementation', 'verification', 'post_merge_verification'):
            return None, 'unrecognized_task_kind'
        phases = [v for record in (data, delivery) for v in pending.values(record, ('delivery_stage', 'delivery_phase'))]
        if any(v in ('g2_pending', 'pr_open', 'approved', 'review') for v in phases):
            return None, 'gate_pending'
        if os.path.lexists(self.root / 'deliveries' / (task_id + '.json')) and not delivery:
            return None, 'delivery_unavailable'
        verification = (kind == 'verification' or explicit in ('verification', 'post_merge_verification')
                        or 'merged' in phases or 'verification' in phases)
        if explicit in BASELINES:
            if verification:
                return None, 'remainder_changed'
            kind = 'baseline_g1'
        elif verification:
            kind = 'verification'
        elif (kind == 'implementation' or explicit in ('execution', 'implementation')
              or any(v in ('implementing', 'implementation', 'baseline_accepted', 'ready') for v in phases)):
            if not self.implementation_gate(data, delivery, source):
                return None, 'g1_approval_required'
            kind = 'implementation'
        denied = self.gate_denial(self.view.gate_check(task))
        if denied:
            return None, denied
        return dict(task_id=task_id, issue_key=key, work_kind=kind), None

    def completed_kinds(self, task_id):
        raw = self.view.task_data(task_id).get('task_kind')
        known = {a['work_kind'] for a in self.assignments.values() if a['task_id'] == task_id}
        if raw in BASELINES:
            known.add('baseline_g1')
        elif raw in ('verification', 'post_merge_verification'):
            known.add('verification')
        return known

    def recorded_verification_remainder(self, key):
        issue = self.issues[key]
        for record in self.source_issues.get(key, []):
            delivery = record.get('delivery', {})
            if (record.get('local_status') == 'awaiting_verification' or delivery.get('stage') == 'verification'):
                integrated = any(step['step'] == 'integrated' and step['status'] == 'evidenced'
                                 for step in issue['delivery']['trace'])
                if integrated or has_evidence(record.get('evidence')):
                    return True
        return False

    def candidates(self, source, ref):
        prefix, name = ref.split(':', 1)
        if prefix == 'task':
            yield self.task_candidate(name, source)
            return
        issue = self.issues.get(name, {})
        ids = issue.get('task_ids', [])
        if any(not self.view.tasks.get(i) for i in ids):
            yield None, 'linked_task_unavailable'
            return
        opened = [i for i in ids if self.view.task_data(i).get('status') not in TERMINAL]
        if opened:
            for task_id in sorted(opened):
                yield self.task_candidate(task_id, source)
            return
        origin = source['completed_task_id']
        if origin in ids and not (self.completed_kinds(origin) == {'baseline_g1'}
                                  and self.recorded_verification_remainder(name)):
            yield None, 'completion_already_accepted'
            return
        kind, reason = self.issue_kind(name, source['project'])
        if reason:
            yield None, reason
            return
        if origin in ids and kind != 'verification':
            yield None, 'completion_already_accepted'
            return
        for task_id in ids:
            task = self.view.task_data(task_id)
            if (task.get('status') in FINISHED and has_evidence(task.get('evidence'))
                    and kind in self.completed_kinds(task_id)):
                yield None, 'bounded_phase_already_completed'
                return
        project = self.gate._registry(self.root)[source['project']]
        if len(new_task.discover_loop_skills(project)) != 1:
            yield None, 'project_loop_unresolved'
            return
        target = draft_id(self.goal['id'], source['project'], name, kind)
        if self.view.tasks.get(target):
            yield None, 'bounded_task_finished'
            return
        yield dict(task_id=target, issue_key=name, work_kind=kind), None

    def choose(self, source):
        ident = assignment_id(source['completed_task_id'])
        decision = self.assignments.get(ident)
        if decision:
            effect = self.effect(decision)
            if effect:
                return None, effect['reason']
            if decision['goal_id'] != self.goal['id']:
                return None, 'scope_changed'
        reason = self.capacity_reason(source)
        if reason:
            return None, reason
        first_reason = None
        reserved = self.reserved_tasks(source)
        for ref in self.goal['scope']:
            if ref == 'task:' + source['completed_task_id']:
                continue
            self.check_details = {}
            for candidate, denied in self.candidates(source, ref):
                if candidate and reserved and reserved != {candidate['task_id']}:
                    denied = 'worker_reserved'
                elif candidate and (not decision or all(decision.get(k) == v for k, v in candidate.items())):
                    return dict(source, **candidate), None
                if denied and first_reason is None:
                    first_reason = dict(reason=denied, scope_ref=ref, **self.check_details)
        return None, first_reason or 'no_eligible_work'
