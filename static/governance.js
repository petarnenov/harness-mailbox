'use strict';
// Governance tab. Classic script loaded before app.js: at load time it only declares.
// Text-only DOM; the payload is the read-only /api/governance projection.

const governanceTexts = {
  unavailable: 'Governance data unavailable',
  loading: 'Loading governance data…',
  factoryWide: 'Factory-wide: ignores the team, project and task filters.',
  decisionsNote: 'Decisions recorded by the orchestrator in decisions/. They are not human approval unless marked By: user.',
  noDecisions: 'No decisions recorded.',
  noDispatch: 'No dispatch gate records.',
  partial: 'Partial: newest 5000 records',
  recordedByOrchestrator: 'Recorded by the orchestrator',
  user: 'User',
  notRecorded: 'not recorded',
  allProjects: 'No project',
  allowed: 'Allowed',
  denied: 'Denied'
};
const governanceVerdictLabels = {accepted: 'Accepted', changes_requested: 'Changes requested', blocked: 'Blocked', other: 'Other'};
const governanceOperationLabels = {dispatch: 'dispatch', validate: 'validate', check: 'check', other: 'other'};
let governanceShown = false;
let governanceRequest = 0;
let governanceLoaded = false;

function governanceNode(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}

function governanceMode() {
  return document.getElementById('demo').checked ? 'demo' : 'live';
}

function governanceIsObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function governanceCount(value) {
  return Number.isFinite(value) && value >= 0 ? value : null;
}

function governanceNormalize(payload) {
  if (!governanceIsObject(payload)) return null;
  const decisions = payload.decisions;
  const audit = payload.dispatch_audit;
  if (!governanceIsObject(decisions) || !governanceIsObject(audit)) return null;
  if (!governanceIsObject(decisions.counts) || !governanceIsObject(audit.counts)) return null;
  const lists = [decisions.items, audit.items, audit.by_project, audit.by_task, audit.denial_reasons];
  if (!lists.every(Array.isArray)) return null;
  if (!lists.every(list => list.every(governanceIsObject))) return null;
  return {
    decisions,
    audit,
    warnings: Array.isArray(payload.warnings) ? payload.warnings.filter(w => typeof w === 'string') : []
  };
}

function governanceText(value) {
  return typeof value === 'string' && value ? value : governanceTexts.notRecorded;
}

function governanceTime(value) {
  return typeof value === 'string' && value ? value : governanceTexts.notRecorded;
}

function governanceChip(label, value) {
  const count = governanceCount(value);
  return governanceNode('span', label + ' ' + (count === null ? '?' : count), 'gov-chip');
}

function governanceChips(entries) {
  const row = governanceNode('div', undefined, 'gov-chips');
  entries.forEach(([label, value]) => row.append(governanceChip(label, value)));
  return row;
}

function governanceTable(headers, rows, rowClass) {
  const scroll = governanceNode('div', undefined, 'table-scroll');
  const table = document.createElement('table');
  const head = document.createElement('tr');
  headers.forEach(h => head.append(governanceNode('th', h)));
  const thead = document.createElement('thead');
  thead.append(head);
  const tbody = document.createElement('tbody');
  rows.forEach(row => {
    const tr = document.createElement('tr');
    if (rowClass && rowClass(row)) tr.className = rowClass(row);
    row.cells.forEach(cell => tr.append(governanceNode('td', cell)));
    tbody.append(tr);
  });
  table.append(thead, tbody);
  scroll.append(table);
  return scroll;
}

function governanceVerdict(item) {
  const category = governanceVerdictLabels[item.verdict] || governanceVerdictLabels.other;
  const label = typeof item.verdict_label === 'string' ? item.verdict_label : null;
  return label && label !== item.verdict ? category + ' (' + label + ')' : category;
}

function governanceDecidedBy(item) {
  return item.decided_by === 'user' ? governanceTexts.user : governanceTexts.recordedByOrchestrator;
}

function governanceDecisionRow(item) {
  return {cells: [
    governanceTime(item.decided_at), governanceText(item.folder || item.task), governanceText(item.kind),
    governanceVerdict(item), governanceDecidedBy(item), governanceText(item.path)
  ]};
}

function governanceDecisionsPanel(decisions) {
  const panel = governanceNode('section', undefined, 'panel');
  const heading = governanceNode('div', undefined, 'panel-heading');
  const title = document.createElement('div');
  title.append(governanceNode('p', 'GOVERNANCE', 'eyebrow'), governanceNode('h2', 'Orchestrator decisions'));
  heading.append(title);
  panel.append(heading, governanceNode('p', governanceTexts.decisionsNote, 'muted'));
  const counts = decisions.counts;
  panel.append(governanceChips([
    ['Accepted', counts.accepted], ['Changes requested', counts.changes_requested],
    ['Blocked', counts.blocked], ['Other', counts.other], ['Total', decisions.total]
  ]));
  if (decisions.partial === true) panel.append(governanceNode('p', governanceTexts.partial, 'muted'));
  panel.append(decisions.items.length
    ? governanceTable(['Time', 'Task / issue', 'Kind', 'Verdict', 'By', 'Record'], decisions.items.map(governanceDecisionRow))
    : governanceNode('p', governanceTexts.noDecisions, 'muted'));
  return panel;
}

function governanceReasons(item) {
  const reasons = Array.isArray(item.reasons) ? item.reasons.filter(r => typeof r === 'string') : [];
  return reasons.length ? reasons.join('; ') : '—';
}

function governanceAuditRow(item) {
  const allowed = item.allowed === true;
  return {
    warning: !allowed,
    cells: [
      governanceTime(item.created_at), item.project ? governanceText(item.project) : governanceTexts.allProjects,
      governanceText(item.task_id), governanceOperationLabels[item.operation] || governanceOperationLabels.other,
      allowed ? governanceTexts.allowed : governanceTexts.denied, governanceReasons(item)
    ]
  };
}

function governanceProjectTable(rows) {
  return governanceTable(['Project', 'Allowed', 'Denied'], rows.map(p => ({cells: [
    p.project ? governanceText(p.project) : governanceTexts.allProjects, String(governanceCount(p.allowed) ?? '?'), String(governanceCount(p.denied) ?? '?')
  ]})));
}

function governanceTaskTable(audit) {
  const rows = audit.by_task.map(t => ({cells: [
    governanceText(t.task_id), t.project ? governanceText(t.project) : governanceTexts.allProjects,
    String(governanceCount(t.allowed) ?? '?'), String(governanceCount(t.denied) ?? '?'), governanceTime(t.last_at)
  ]}));
  const wrap = document.createElement('div');
  wrap.append(governanceNode('h3', 'By task'), governanceTable(['Task / issue', 'Project', 'Allowed', 'Denied', 'Last record'], rows));
  const total = governanceCount(audit.by_task_total);
  if (total !== null && total > rows.length) wrap.append(governanceNode('p', 'Showing ' + rows.length + ' of ' + total + ' tasks.', 'muted'));
  return wrap;
}

function governanceDenialReasons(reasons) {
  const wrap = document.createElement('div');
  wrap.append(governanceNode('h3', 'Denial reasons'));
  if (!reasons.length) {
    wrap.append(governanceNode('p', 'No denials recorded.', 'muted'));
    return wrap;
  }
  const list = document.createElement('ul');
  reasons.forEach(r => list.append(governanceNode('li', governanceText(r.reason) + ' — ' + (governanceCount(r.count) ?? '?'))));
  wrap.append(list);
  return wrap;
}

function governanceAuditPanel(audit) {
  const panel = governanceNode('section', undefined, 'panel');
  const heading = governanceNode('div', undefined, 'panel-heading');
  const title = document.createElement('div');
  title.append(governanceNode('p', 'GOVERNANCE', 'eyebrow'), governanceNode('h2', 'Dispatch gate audit'));
  heading.append(title);
  panel.append(heading, governanceChips([['Allowed', audit.counts.allowed], ['Denied', audit.counts.denied]]));
  if (audit.partial === true) panel.append(governanceNode('p', governanceTexts.partial, 'muted'));
  if (!audit.items.length) {
    panel.append(governanceNode('p', governanceTexts.noDispatch, 'muted'));
    return panel;
  }
  panel.append(governanceNode('h3', 'By project'), governanceProjectTable(audit.by_project), governanceTaskTable(audit), governanceDenialReasons(audit.denial_reasons));
  panel.append(governanceNode('h3', 'Recent records'), governanceTable(
    ['Time', 'Project', 'Task / issue', 'Operation', 'Result', 'Reasons'], audit.items.map(governanceAuditRow), row => row.warning ? 'gov-denied' : ''));
  return panel;
}

function governanceWarnings(warnings) {
  const wrap = document.createElement('div');
  if (!warnings.length) return wrap;
  const list = document.createElement('ul');
  warnings.forEach(w => list.append(governanceNode('li', w)));
  wrap.append(governanceNode('h3', 'Data quality'), list);
  return wrap;
}

function governanceShow(content) {
  const area = document.getElementById('governance-content');
  area.replaceChildren(...content);
}

function governanceRender(payload) {
  const model = governanceNormalize(payload);
  if (!model) {
    governanceShow([governanceNode('p', governanceTexts.unavailable, 'muted')]);
    return;
  }
  governanceShow([
    governanceNode('p', governanceTexts.factoryWide, 'footnote'),
    governanceDecisionsPanel(model.decisions), governanceAuditPanel(model.audit), governanceWarnings(model.warnings)
  ]);
}

async function governanceLoad() {
  const ticket = ++governanceRequest;
  if (!governanceLoaded) governanceShow([governanceNode('p', governanceTexts.loading, 'muted')]);
  const mode = governanceMode();
  const params = new URLSearchParams({ mode });
  const mailbox = new URLSearchParams(location.search).get('mailbox');
  if (mode === 'live' && mailbox && mailbox !== 'default') params.set('mailbox', mailbox);
  let payload = null;
  try {
    const response = await fetch('/api/governance?' + params);
    if (response.ok) payload = await response.json();
  } catch (_) {
    payload = null;
  }
  if (ticket !== governanceRequest || mode !== governanceMode()) return;
  governanceLoaded = payload !== null;
  governanceRender(payload);
}

function governanceRefresh() {
  if (governanceShown) return governanceLoad();
}

function governanceSetShown(shown) {
  const opened = shown && !governanceShown;
  governanceShown = shown;
  if (opened) return governanceLoad();
}
