"""The governance projection: orchestrator decisions and the dispatch gate audit trail.

Read-only. Free text of a record (rationale, conditions, evidence, gate reason suffixes) never enters the payload.
"""
import re
from datetime import datetime, timezone

from context_graph import identifier, record_paths, relative
from factory_floor import utc_moment, utc_text

READ_CAP = 5000
ITEM_CAP = 200
VERDICT_CATEGORIES = ('accepted', 'changes_requested', 'blocked')
KIND_OR_VERDICT = re.compile(r'[a-z0-9_]{1,40}')
PROJECT_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,99}')
CANONICAL_UUID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
OPERATIONS = ('dispatch', 'validate', 'check')
OTHER_REASON = 'Other gate reason'

# (reason prefix, fixed label or None for the prefix itself); first match wins, so specific entries precede generic ones.
# Every literal reason dispatch_gate.py writes must be matched here; a test walks its source to prove it.
REASON_LABELS = (
    ('Mailbox root must be an existing non-symlink directory', None),
    ('Parent path traversal is not supported', None),
    ('Path is outside mailbox root', None),
    ('Symlink input/output is not supported: ', 'Symlink input/output is not supported'),
    ('Missing input file: ', 'Missing input file'),
    ('Unreadable file: ', 'Unreadable file'),
    ('Input exceeds 4 MB: ', 'Input exceeds 4 MB'),
    ('Duplicate JSON key in ', 'Duplicate JSON key'),
    ('Non-finite JSON: ', 'Non-finite JSON'),
    ('Invalid JSON: ', 'Invalid JSON'),
    ('Malformed session registration: ', 'Malformed session registration'),
    ('Invalid gate code input: ', 'Invalid gate code input'),
    ('Gate/projection code changed; restart this process: ', 'Gate/projection code changed; restart this process'),
    ('Malformed project registry', None),
    ('Duplicate project registry identity: ', 'Duplicate project registry identity'),
    ('Target must be tasks/<registered-project>/<canonical-UUID>.json', None),
    ('Task filename, ID and project must agree', None),
    ('Task project must have exactly one registry entry', None),
    ('Duplicate task identity in authoritative inputs: ', 'Duplicate task identity in authoritative inputs'),
    ('Duplicate task identity', None),
    ('Malformed task ownership', None),
    ('Malformed scope record: ', 'Malformed scope record'),
    ('Malformed issue parent', None),
    ('Conflicting issue parent declarations: ', 'Conflicting issue parent declarations'),
    ('Malformed ', 'Malformed declaration'),
    ('Authoritative graph warning: ', 'Authoritative graph warning'),
    ('Relevant membership cycle: ', 'Relevant membership cycle'),
    ('Unresolved membership context: ', 'Unresolved membership context'),
    ('Relevant dependency cycle: ', 'Relevant dependency cycle'),
    ('Prerequisite equals target or its membership ancestor (cycle): ', 'Prerequisite equals target or its membership ancestor (cycle)'),
    ('Unmet prerequisite: ', 'Unmet prerequisite'),
    ('Authoritative input changed during eligibility evaluation', None),
    ('Authoritative input changed before receipt publication', None),
    ('Authoritative input changed before inbox publication', None),
    ('Issue prerequisite inputs are unavailable', None),
    ('Target depends_on must be an explicit list of nonblank strings', None),
    ('Target status is an explicit hold: ', 'Target status is an explicit hold'),
    ('Target status must be pending or in_progress', None),
    ('Target has explicit blockers; dependency eligibility does not clear holds', None),
    ('Target requires a named, existing project loop skill', None),
    ('Target missing from dashboard graph', None),
    ('Target has unresolved ownership mapping: ', 'Target has unresolved ownership mapping'),
    ('Execution task is linked to several Sub-tasks (', 'Execution task is linked to several Sub-tasks'),
    ('An exact worker endpoint is required', None),
    ('Worker project is not registered', None),
    ('Worker endpoint is not self-registered for this exact project/directory', None),
    ('Worker validates an existing UUID inbox envelope only', 'Worker validates an existing UUID inbox envelope only'),
    ('Message UUID is archived or duplicated', 'Message UUID is archived or duplicated'),
    ('Unsupported or mismatched execution envelope', None),
    ('Execution envelope has no dispatch receipt', None),
    ('Only an allowed dispatch receipt can authorize a request', None),
    ('Dispatch receipt ID must be a canonical UUID', None),
    ('Receipt path/identity mismatch', None),
    ('Receipt binding mismatch: ', 'Receipt binding mismatch'),
    ('Execution envelope task/project/recipient mismatch', None),
    ('Execution envelope content hash mismatch', None),
    ('Dispatch receipt is stale: authoritative input fingerprint changed', None),
    ('Dispatch receipt is stale: worker registration changed', None),
    ('Message UUID location changed during validation or is archived/duplicated', None),
    ('Mailbox working time is unavailable', None),
    ('Mailbox work is paused outside scheduled working time.', None),
    ('Audit publication failed: ', 'Audit publication failed'),
    ('Message ID must be a canonical UUID', None),
    ('Task dispatch is already being serialized', None),
    ('Task dispatch lock is occupied by an unexpected entry', None),
    ('Message ID was already archived or has conflicting bindings', None),
    ('Existing message UUID is stale, tampered or bound to another task/worker', None),
    ('Task has an outstanding fresh execution envelope: ', 'Task has an outstanding fresh execution envelope'),
    ('Worker registration changed before inbox publication', None),
    ('Mailbox file could not be read or written', None),
    ('Mailbox record structure is malformed', None),
)


def reason_label(reason):
    """The fixed label of one gate reason; the variable suffix after the matched prefix is dropped."""
    for prefix, label in REASON_LABELS:
        if reason.startswith(prefix):
            return label or prefix
    return OTHER_REASON


def reason_labels(reasons):
    """Distinct fixed labels, in order, for the string reasons of a record."""
    if not isinstance(reasons, list):
        return []
    return list(dict.fromkeys(reason_label(reason) for reason in reasons if isinstance(reason, str)))


def pattern_match(pattern, value):
    return value if isinstance(value, str) and pattern.fullmatch(value) else None


def record_id(record, stem):
    return pattern_match(CANONICAL_UUID, record.get('id')) or pattern_match(CANONICAL_UUID, stem)


def stamp(record, *fields):
    """The first readable timezone-aware field of the record as UTC seconds text, else None."""
    for field in fields:
        moment = utc_moment(record.get(field))
        if moment is not None:
            return utc_text(moment.replace(microsecond=0))
    return None


def modified_time(path):
    try:
        return path.lstat().st_mtime
    except OSError:
        return float('-inf')


def supported_names(path):
    return identifier(path.parent.name) is not None and identifier(path.stem) is not None


def candidate_paths(root, folder, warnings):
    """Newest-published first record paths of folder/<name>/<file>.json whose names pass the identifier rule."""
    paths = record_paths(root, folder, 1, warnings)
    kept = [path for path in paths if supported_names(path)]
    if len(kept) < len(paths):
        warnings.append(f'{folder}: {len(paths) - len(kept)} entries with unsupported names skipped')
    return sorted(kept, key=lambda path: (-modified_time(path), relative(root, path)))


def read_folder(root, folder, read_json, warnings):
    """((path, record) for the newest READ_CAP readable JSON objects of the folder, partial)."""
    paths = candidate_paths(root, folder, warnings)
    partial = len(paths) > READ_CAP
    if partial:
        warnings.append(f'{folder}: more than {READ_CAP} records; counts cover the newest {READ_CAP}')
    records = []
    for path in paths[:READ_CAP]:
        if not path.is_file() and not path.is_symlink():
            continue
        warned = len(warnings)
        data = read_json(root, path, warnings)
        if isinstance(data, dict):
            records.append((path, data))
        elif len(warnings) == warned:
            warnings.append(f'{relative(root, path)}: record is not a JSON object')
    return records, partial


def newest_first(items, time_key):
    """Newest first by the item's time, undated items last, equal times in path order."""
    ordered = sorted(items, key=lambda item: item['path'])
    dated = sorted((item for item in ordered if item[time_key] is not None), key=lambda item: item[time_key], reverse=True)
    return dated + [item for item in ordered if item[time_key] is None]


def lowered_text(value):
    return value.lower() if isinstance(value, str) else None


def decision_kind(record):
    kinds = (pattern_match(KIND_OR_VERDICT, lowered_text(record.get(field))) for field in ('decision_type', 'gate', 'type'))
    return next((kind for kind in kinds if kind is not None), None)


def raw_verdict(record):
    first = lowered_text(record.get('verdict'))
    return first if first is not None else lowered_text(record.get('decision'))


def decision_item(root, path, record):
    raw = raw_verdict(record)
    by_user = record.get('decided_by') == 'user' or record.get('type') == 'user_decision'
    return {
        'id': record_id(record, path.stem),
        'task': identifier(record.get('task_id')) or path.parent.name,
        'folder': path.parent.name,
        'kind': decision_kind(record),
        'verdict': raw if raw in VERDICT_CATEGORIES else 'other',
        'verdict_label': pattern_match(KIND_OR_VERDICT, raw),
        'decided_by': 'user' if by_user else 'orchestrator',
        'decided_at': stamp(record, 'decided_at', 'created_at'),
        'path': relative(root, path),
    }


def build_decisions(root, read_json, warnings):
    records, partial = read_folder(root, 'decisions', read_json, warnings)
    items = [decision_item(root, path, record) for path, record in records]
    counts = {category: sum(item['verdict'] == category for item in items) for category in (*VERDICT_CATEGORIES, 'other')}
    return {'counts': counts, 'total': len(items), 'partial': partial,
            'items': newest_first(items, 'decided_at')[:ITEM_CAP]}


def dispatch_item(root, path, record):
    operation = record.get('operation')
    return {
        'id': record_id(record, path.stem),
        'task_id': identifier(record.get('task_id')) or path.parent.name,
        'project': pattern_match(PROJECT_NAME, record.get('project')),
        'operation': operation if operation in OPERATIONS else 'other',
        'allowed': record['allowed'],
        'created_at': stamp(record, 'created_at'),
        'reasons': reason_labels(record.get('reasons')),
        'path': relative(root, path),
    }


def dispatch_items(root, records, warnings):
    items = []
    for path, record in records:
        if isinstance(record.get('allowed'), bool):
            items.append(dispatch_item(root, path, record))
        else:
            warnings.append(f'{relative(root, path)}: allowed flag is not a boolean; skipped')
    return items


def project_totals(items):
    totals = {}
    for item in items:
        entry = totals.setdefault(item['project'], {'project': item['project'], 'allowed': 0, 'denied': 0})
        entry['allowed' if item['allowed'] else 'denied'] += 1
    named = sorted((entry for entry in totals.values() if entry['project'] is not None), key=lambda entry: entry['project'])
    return named + [entry for entry in totals.values() if entry['project'] is None]


def denial_reason_counts(items):
    counts = {}
    for item in items:
        if not item['allowed']:
            for reason in item['reasons']:
                counts[reason] = counts.get(reason, 0) + 1
    return [{'reason': reason, 'count': count} for reason, count in sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))]


def task_totals(items):
    tasks = {}
    for item in newest_first(items, 'created_at'):
        entry = tasks.setdefault(item['task_id'], {'task_id': item['task_id'], 'project': None, 'allowed': 0, 'denied': 0, 'last_at': item['created_at']})
        entry['project'] = entry['project'] or item['project']
        entry['allowed' if item['allowed'] else 'denied'] += 1
    ordered = sorted(tasks.values(), key=lambda entry: entry['task_id'])
    dated = sorted((entry for entry in ordered if entry['last_at'] is not None), key=lambda entry: entry['last_at'], reverse=True)
    return dated + [entry for entry in ordered if entry['last_at'] is None]


def build_dispatch_audit(root, read_json, warnings):
    records, partial = read_folder(root, 'dispatch-gates', read_json, warnings)
    items = dispatch_items(root, records, warnings)
    tasks = task_totals(items)
    allowed = sum(item['allowed'] for item in items)
    return {'counts': {'allowed': allowed, 'denied': len(items) - allowed}, 'partial': partial,
            'by_project': project_totals(items), 'denial_reasons': denial_reason_counts(items),
            'by_task': tasks[:ITEM_CAP], 'by_task_total': len(tasks),
            'items': newest_first(items, 'created_at')[:ITEM_CAP]}


def build_governance(root, mode, read_json, now=None):
    """The GET /api/governance payload for the mailbox root."""
    warnings = []
    decisions = build_decisions(root, read_json, warnings)
    dispatch_audit = build_dispatch_audit(root, read_json, warnings)
    generated = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).replace(microsecond=0)
    return {'generated_at': utc_text(generated), 'mode': mode, 'warnings': warnings,
            'decisions': decisions, 'dispatch_audit': dispatch_audit}
