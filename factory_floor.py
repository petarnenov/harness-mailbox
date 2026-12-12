"""Read-only projection of the factory animation: lanes, boxes and ordered events.

Standard library only: no mailbox write, network or credential access. Lanes come from worker
session records, events from delivery history (or, without a history, the dispatch time, gate decisions, merge time and delivery stage) and decision records; nothing is inferred beyond
what those records state.
"""
from collections import Counter
from datetime import timezone

from context_graph import MESSAGE_BOXES, aware_time, first_text, identifier, nonempty_text, read_records, relative, text
from delivery_process import TERMINAL_TASK_STATUSES

STATIONS = ('investigating', 'implementation', 'review', 'verification')
STATUS_VALUES = ('working', 'idle', 'waiting', 'blocked')
REFUSAL_VERDICT = 'changes_requested'
GATE_REFUSAL_VERDICT = 'blocked'
STAGE_RANK = {**{station: rank for rank, station in enumerate(STATIONS)}, 'complete': len(STATIONS)}
LEGACY_STAGES = {'dispatched': 'investigating', 'verified': 'complete', 'integration_verified': 'complete', 'completed': 'complete'}
MERGE_KINDS = ('pr_merge', 'merge')
POST_MERGE_KINDS = ('post_merge', 'postmerge', 'post_merge_verification', 'post_merge_acceptance', 'completion_accepted')
UNRESPONSIVE_DETECTOR = 'worker_unresponsive'
WORKER_INCIDENT_DETECTORS = (UNRESPONSIVE_DETECTOR, 'worker_blocked')
HISTORY_SOURCE, DECISION_SOURCE = 0, 1
MALFORMED_EVENT = 'malformed factory event'
DUPLICATE_TASK_IDENTITY = 'duplicate task identity'


def utc_moment(value):
    """The moment a timezone-aware ISO-8601 string names, expressed in UTC; None when it has none or UTC cannot hold it."""
    moment = aware_time(value)
    if moment is None:
        return None
    try:
        return moment.astimezone(timezone.utc)
    except OverflowError:
        return None


def utc_text(moment):
    return moment.isoformat().replace('+00:00', 'Z')


def lanes_from_sessions(session_records):
    """One lane per worker session id; the first record in path order wins."""
    lanes = {}
    for _source, record in session_records:
        session_id, project = nonempty_text(record.get('session_id')), nonempty_text(record.get('project'))
        if record.get('role') != 'worker' or not session_id or not project or session_id in lanes:
            continue
        lanes[session_id] = {
            'session_id': session_id, 'project': project, 'session_name': text(record.get('session_name')),
            'agent_id': text(record.get('agent_id')) or '', 'registered_status': text(record.get('status')), 'last_seen_at': text(record.get('last_seen_at')), 'last_status': None}
    return sorted(lanes.values(), key=lambda lane: (lane['project'], lane['session_id']))


def with_open_incidents(lanes, open_incidents):
    """Each lane lists the open worker incidents whose subject is its project/session_id or project/agent_id."""
    def lane_incidents(lane):
        subjects = {f"{lane['project']}/{identity}" for identity in (lane['session_id'], lane['agent_id']) if identity}
        return [incident for incident in open_incidents if incident['detector'] in WORKER_INCIDENT_DETECTORS and incident['subject'] in subjects]
    def with_incidents(lane):
        incidents = lane_incidents(lane)
        return {**lane, 'incidents': [incident['id'] for incident in incidents],
                'unresponsive': any(incident['detector'] == UNRESPONSIVE_DETECTOR for incident in incidents)}
    return [with_incidents(lane) for lane in lanes]


def newest_status_reports(messages, session_ids):
    """Keep the first newest report per session and flag distinct reports tied at its time."""
    newest = {}
    for _source, message in messages:
        sender, moment = nonempty_text(message.get('from_session_id')), utc_moment(message.get('created_at'))
        if message.get('type') != 'status_report' or sender not in session_ids or moment is None:
            continue
        previous = newest.get(sender)
        if previous is None or moment > previous[0]:
            newest[sender] = (moment, message, False)
        elif moment == previous[0] and message != previous[1]:
            newest[sender] = (moment, previous[1], True)
    return newest


def last_status(newest_report):
    if newest_report is None:
        return None
    moment, report, _ = newest_report
    return {'status': report['status'], 'at': utc_text(moment)} if report.get('status') in STATUS_VALUES else None


def with_last_statuses(lanes, newest):
    return [{**lane, 'last_status': last_status(newest.get(lane['session_id']))} for lane in lanes]


def decision_kind(record):
    return (first_text(record, 'decision_type', 'type') or '').lower()


def decision_verdict(record):
    return (first_text(record, 'verdict', 'decision', 'result') or '').lower()


def decision_moment(record):
    return utc_moment(record.get('decided_at')) or utc_moment(record.get('created_at'))


def latest_decisions(records, after):
    """Keep all decisions tied for latest so contradictory evidence remains visible to the caller."""
    latest, latest_at = [], after
    for record in records:
        at = decision_moment(record)
        if at is None:
            return [], after
        if at <= after:
            continue
        if at > latest_at:
            latest, latest_at = [], at
        if at == latest_at:
            latest.append(record)
    return latest, latest_at


def newest_blocked_report(newest_report):
    """(moment, report) of the lane's newest report when it is a single, unambiguous blocked one, else None."""
    if newest_report is None:
        return None
    moment, report, ambiguous = newest_report
    return None if ambiguous or report.get('status') != 'blocked' else (moment, report)


def reported_blocked(task, newest_report):
    """The lane's newest report is blocked and names this task, or names no task at all."""
    blocked = newest_blocked_report(newest_report)
    if blocked is None:
        return False
    named = nonempty_text(blocked[1].get('task_id'))
    return named is None or named == task['id']


def block_resolved(task, newest_report, decisions):
    """The task is no longer blocked and every latest answer to its blocked report, by request_id, is accepted."""
    blocked = newest_blocked_report(newest_report)
    if blocked is None or task.get('status') == 'blocked':
        return False
    reported_at, report = blocked
    report_id = identifier(report.get('id'))
    if report.get('task_id') != task['id'] or not report_id:
        return False
    answers, _ = latest_decisions((record for _, record in decisions if record.get('request_id') == report_id), reported_at)
    return bool(answers) and all(decision_verdict(record) == 'accepted' for record in answers)


def history_entries(source, record, warnings):
    """(position, moment, entry) of every history entry with a valid time, in time order; others leave one warning."""
    history = record.get('history')
    entries, malformed = [], history is not None and not isinstance(history, list)
    for position, entry in enumerate(history if isinstance(history, list) else []):
        moment = utc_moment(entry.get('at')) if isinstance(entry, dict) else None
        if moment is None:
            malformed = True
        else:
            entries.append((position, moment, entry))
    if malformed:
        warnings.append(f'{source}: {MALFORMED_EVENT}')
    return sorted(entries, key=lambda item: (item[1], item[0]))


def stage_event(task_id, moment, kind, stage):
    event_id = f'{task_id}/exit' if kind == 'exit' else f'{task_id}/stage/{stage}'
    return {'id': event_id, 'at': utc_text(moment), 'task_id': task_id, 'kind': kind, 'stage': stage, 'gate': None}


def stage_events(task_id, entries):
    """enter, move and exit events from time-ordered history entries, each with its sort key.

    Returns (events, standing, exit_moment): standing lists (moment, station) after every enter and move,
    exit_moment is the time of the exit or None.
    """
    events, standing, exited = [], [], False
    for position, moment, entry in entries:
        stage = entry.get('stage')
        current = standing[-1][1] if standing else None
        if exited:
            break
        if stage == 'complete' and current:
            kind, stage = 'exit', current
            exited = True
        elif stage in STATIONS and current is None:
            kind = 'enter'
        elif stage in STATIONS and STATIONS.index(stage) > STATIONS.index(current):
            kind = 'move'
        else:
            continue
        if kind != 'exit':
            standing.append((moment, stage))
        events.append(((moment, task_id, HISTORY_SOURCE, position), stage_event(task_id, moment, kind, stage)))
    exit_moment = events[-1][0][0] if exited else None
    return events, standing, exit_moment


def gate_prefix(kind):
    """'g1' or 'g2' for a gate decision kind (intake_and_g1 is a G1 decision), else None."""
    if kind.startswith('g1') or kind == 'intake_and_g1':
        return 'g1'
    return 'g2' if kind.startswith('g2') else None


def refusal_gate(record):
    return gate_prefix(decision_kind(record)) or 'report'


def is_refusal(record):
    verdict = decision_verdict(record)
    return verdict == REFUSAL_VERDICT or (verdict == GATE_REFUSAL_VERDICT and gate_prefix(decision_kind(record)) is not None)


def station_at(standing, moment):
    """The station where the box stands at a moment: the latest enter or move not after it."""
    return [station for stood_at, station in standing if stood_at <= moment][-1]


def refusal_events(task_id, decisions, standing, exit_moment, warnings):
    events = []
    for source, record in decisions:
        if not is_refusal(record):
            continue
        moment = decision_moment(record)
        if moment is None:
            warnings.append(f'{source}: {MALFORMED_EVENT}')
        elif standing and standing[0][0] <= moment and (exit_moment is None or moment < exit_moment):
            name = source.rsplit('/', 1)[-1].removesuffix('.json')
            events.append(((moment, task_id, DECISION_SOURCE, name), {
                'id': f'{task_id}/refuse/{name}', 'at': utc_text(moment), 'task_id': task_id, 'kind': 'refuse',
                'stage': station_at(standing, moment), 'gate': refusal_gate(record)}))
    return events


def decision_stage(record):
    """The station (or complete) a gate decision evidences, from SKILL.md 'Assign and coordinate'; None when it evidences none."""
    kind, verdict = decision_kind(record), decision_verdict(record)
    if gate_prefix(kind) == 'g1':
        return 'implementation' if verdict == 'accepted' else None
    if gate_prefix(kind) == 'g2':
        return 'review'
    if kind in MERGE_KINDS and verdict == 'merged':
        return 'verification'
    return 'complete' if kind in POST_MERGE_KINDS and verdict == 'accepted' else None


def anchor_moment(record):
    return utc_moment(record.get('updated_at')) or utc_moment(record.get('created_at'))


def latest_moment(pairs):
    """The latest moment among (stage, moment) pairs that name a stage and a valid moment, else None."""
    moments = [moment for stage, moment in pairs if stage and moment is not None]
    return max(moments, default=None)


def lower_ranked(pairs, stage):
    """The (stage, moment) pairs whose stage ranks strictly below stage."""
    return [(found, moment) for found, moment in pairs if found and STAGE_RANK[found] < STAGE_RANK[stage]]


def derived_stage_moments(source, record, decisions, stage, warnings):
    """(stage, moment) pairs the records of a delivery without history evidence, unordered; moments may be None.

    The delivery_stage anchor is timed updated_at, else created_at, but never earlier than the latest derived moment of a stage
    ranking strictly below it (stations by position, complete above all); later moments of equal or higher stages never move it.
    Without an own time it takes the latest moment of all derived pairs, and it warns only when none exists.
    Unreadable dispatched_at/merged_at warn once for the delivery; a stage-bearing decision without a readable time warns
    once for itself unless it is a refusal (refusal_events warns for those)."""
    pairs = [('investigating', utc_moment(record.get('dispatched_at'))), ('verification', utc_moment(record.get('merged_at')))]
    unreadable_delivery_time = any(record.get(field) is not None and moment is None
                                   for field, (_stage, moment) in zip(('dispatched_at', 'merged_at'), pairs))
    pairs += [(decision_stage(found), decision_moment(found)) for _, found in decisions]
    warnings += [f'{decision_source}: {MALFORMED_EVENT}' for decision_source, found in decisions
                 if decision_stage(found) and decision_moment(found) is None and not is_refusal(found)]
    own_moment = anchor_moment(record)
    if own_moment is None:
        anchor = latest_moment(pairs)
    else:
        anchor = max(filter(None, [own_moment, latest_moment(lower_ranked(pairs, stage))]))
    if unreadable_delivery_time or anchor is None:
        warnings.append(f'{source}: {MALFORMED_EVENT}')
    return pairs + [(stage, anchor)]


def derived_entries(source, record, decisions, warnings):
    """Time-ordered (rank, moment, {'stage': stage}) entries of a delivery without history; none for a stage off the floor."""
    stage = record.get('delivery_stage')
    stage = LEGACY_STAGES.get(stage, stage) if isinstance(stage, str) else None
    if stage not in STAGE_RANK:
        return []
    pairs = derived_stage_moments(source, record, decisions, stage, warnings)
    entries = [(STAGE_RANK[found], moment, {'stage': found}) for found, moment in pairs if found and moment is not None]
    return sorted(entries, key=lambda entry: (entry[1], entry[0]))


def task_events(task_id, delivery, decisions, warnings):
    """The keyed events of one task from its delivery record (source, record) and decision records."""
    source, record = delivery
    if record.get('history') is None:
        stage_part, standing, exit_moment = stage_events(task_id, derived_entries(source, record, decisions, warnings))
    else:
        stage_part, standing, exit_moment = stage_events(task_id, history_entries(source, record, warnings))
    return stage_part + refusal_events(task_id, decisions, standing, exit_moment, warnings)


def read_delivery(root, task_id, read_json, warnings):
    """(source, record) of deliveries/<task-id>.json, or None when it is absent or not a JSON object."""
    path = root / 'deliveries' / f'{task_id}.json'
    if not path.is_file():
        return None
    source, warned = relative(root, path), len(warnings)
    record = read_json(root, path, warnings)
    if isinstance(record, dict):
        return source, record
    if len(warnings) == warned:
        warnings.append(f'{source}: record is not a JSON object')
    return None


def box_of(task, newest_report, decisions):
    title = task.get('title')
    box = {'task_id': task['id'], 'title': title if isinstance(title, str) else task['id'], 'project': task.get('project'),
           'session_id': task['owner_session_id'], 'stage': task.get('delivery_stage'),
           'issue_keys': sorted(task.get('declared_issue_keys') or [])}
    if reported_blocked(task, newest_report):
        box['reported_blocked'] = True
    if block_resolved(task, newest_report, decisions):
        box['block_resolved'] = True
    return box


def lane_tasks(tasks, lanes):
    """Dashboard tasks owned by a lane's session and carrying a valid identifier, sorted by id."""
    session_ids = {lane['session_id'] for lane in lanes}
    owned = [task for task in tasks if nonempty_text(task.get('owner_session_id')) in session_ids and identifier(task.get('id'))]
    return sorted(owned, key=lambda task: task['id'])


def duplicated_task_ids(tasks):
    """Valid task ids that the dashboard lists more than once."""
    counts = Counter(task['id'] for task in tasks if identifier(task.get('id')))
    return {task_id for task_id, count in counts.items() if count > 1}


def is_exit(event):
    return event['kind'] == 'exit'


def closed_without_exit(task, keyed):
    """A closed task record whose events never reached complete stands nowhere on the floor."""
    return task.get('status') in TERMINAL_TASK_STATUSES and not any(is_exit(event) for _key, event in keyed)


def build_factory(dashboard, root, read_json, mode, open_incidents=()):
    """The GET /api/factory payload for a dashboard projection and the mailbox root."""
    warnings = []
    sessions = read_records(root, 'sessions', 0, read_json, warnings)
    messages = [found for box in MESSAGE_BOXES for found in read_records(root, box, 1, read_json, warnings)]
    lanes = lanes_from_sessions(sessions)
    newest = newest_status_reports(messages, {lane['session_id'] for lane in lanes})
    lanes = with_open_incidents(with_last_statuses(lanes, newest), open_incidents)
    boxes, keyed_events = [], []
    duplicated = duplicated_task_ids(dashboard['tasks'])
    for task in lane_tasks(dashboard['tasks'], lanes):
        if task['id'] in duplicated:
            warnings.append(f"{task['source']}: {DUPLICATE_TASK_IDENTITY}")
            continue
        task_id = task['id']
        delivery = read_delivery(root, task_id, read_json, warnings)
        if delivery is None:
            continue
        decisions = read_records(root, f'decisions/{task_id}', 0, read_json, warnings)
        task_keyed = task_events(task_id, delivery, decisions, warnings)
        if task_keyed and not closed_without_exit(task, task_keyed):
            boxes.append(box_of(task, newest.get(task['owner_session_id']), decisions))
            keyed_events += task_keyed
    events = [event for _key, event in sorted(keyed_events, key=lambda keyed: keyed[0])]
    return {'generated_at': dashboard['generated_at'], 'mode': mode, 'warnings': warnings, 'stations': list(STATIONS),
            'lanes': lanes, 'boxes': boxes, 'events': events}
