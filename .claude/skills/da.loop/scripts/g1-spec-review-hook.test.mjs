import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';

const script = fileURLToPath(new URL('./g1-spec-review-hook.mjs', import.meta.url));
const LOG = '2026-11-20-sample.md';
const REVIEW_LINE = 'G1-spec-review: PASS /reports/spec-review.md';

function header({ status = 'waiting-user', step = 4, start = '2026-11-20T10:00Z' } = {}) {
    return `# sample ticket: none tier: LOW start: ${start} status: ${status} step: ${step} loop: da.loop@2026-11-20.1`;
}

function repo(t) {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), 'g1-hook-test-'));
    t.after(() => fs.rmSync(root, { recursive: true, force: true }));
    assert.equal(spawnSync('git', ['init', '-q', root]).status, 0);
    const runs = path.join(root, '.claude/goal-runs');
    const writeLog = (body, name = LOG) => {
        fs.mkdirSync(runs, { recursive: true });
        fs.writeFileSync(path.join(runs, name), body);
        return path.join(runs, name);
    };
    const hook = (payload, args = []) => spawnSync(process.execPath, [script, ...args], {
        input: typeof payload === 'string' ? payload : JSON.stringify({ cwd: root, ...payload }),
        encoding: 'utf8',
        env: { ...process.env, CLAUDE_PROJECT_DIR: root },
    });
    return { root, writeLog, hook };
}

const g1Question = { questions: [{ header: 'G1', question: 'Approve the specs?' }] };
const claudeAsk = (toolInput = g1Question) => ({ hook_event_name: 'PreToolUse', tool_name: 'AskUserQuestion', tool_input: toolInput });
const codexAsk = (toolInput = g1Question) => ({ hook_event_name: 'PreToolUse', tool_name: 'request_user_input', tool_input: toolInput });
const copilotAsk = (toolArgs) => ({ toolName: 'ask_user', toolArgs });
const stop = { hook_event_name: 'Stop' };

function parsed(result) {
    assert.equal(result.status, 0, result.stderr);
    return JSON.parse(result.stdout);
}

function assertDeniedWithHostShape(result, host) {
    const out = parsed(result);
    const decision = host === 'copilot' ? out : out.hookSpecificOutput;
    assert.equal(decision.permissionDecision, 'deny');
    assert.match(decision.permissionDecisionReason, /^da\.loop G1 hook: the proposed specs have not been reviewed yet\./);
    assert.match(decision.permissionDecisionReason, /Record \`G1-spec-review: PASS\|BLOCK <report path>\`/);
    assert.ok(decision.permissionDecisionReason.includes(LOG));
    if (host !== 'copilot') {
        assert.equal(out.hookSpecificOutput.hookEventName, 'PreToolUse');
    }
}

test('with no goal-runs directory every host and event is allowed silently', (t) => {
    const { hook } = repo(t);
    for (const [payload, args] of [[claudeAsk(), []], [codexAsk(), []], [stop, []],
        [copilotAsk({ message: 'G1 approve?' }), ['--host', 'copilot', '--event', 'PreToolUse']]]) {
        const out = hook(payload, args);
        assert.equal(out.status, 0, out.stderr);
        assert.equal(out.stdout, '');
    }
});

test('Claude AskUserQuestion with header G1 is denied while the run has no review line', (t) => {
    const { writeLog, hook } = repo(t);
    writeLog(header());
    assertDeniedWithHostShape(hook(claudeAsk()), 'claude');
});

test('Codex request_user_input with header G1 is denied with the same message', (t) => {
    const { writeLog, hook } = repo(t);
    writeLog(header());
    assertDeniedWithHostShape(hook(codexAsk()), 'codex');
});

test('Copilot ask_user whose message starts with G1 gets a flat deny, for object and JSON-string toolArgs', (t) => {
    const { writeLog, hook } = repo(t);
    writeLog(header());
    const args = ['--host', 'copilot', '--event', 'PreToolUse'];
    assertDeniedWithHostShape(hook(copilotAsk({ message: 'G1: approve the specs?' }), args), 'copilot');
    assertDeniedWithHostShape(hook(copilotAsk(JSON.stringify({ message: 'G1 approve?' })), args), 'copilot');
});

test('a Copilot payload is recognised without flags and defaults to PreToolUse', (t) => {
    const { writeLog, hook } = repo(t);
    writeLog(header());
    assertDeniedWithHostShape(hook(copilotAsk({ message: 'G1 approve?' })), 'copilot');
});

test('non-G1 Copilot questions pass; malformed arguments are denied while review is missing', (t) => {
    const { writeLog, hook } = repo(t);
    writeLog(header());
    const args = ['--host', 'copilot', '--event', 'PreToolUse'];
    assert.equal(hook(copilotAsk({ message: 'Which G1 option?' }), args).stdout, '');
    assert.equal(hook(copilotAsk({ message: 'G10 cleanup?' }), args).stdout, '');
    assertDeniedWithHostShape(hook(copilotAsk('{not json'), args), 'copilot');
    assertDeniedWithHostShape(hook(codexAsk({ questions: {} })), 'codex');
    assertDeniedWithHostShape(hook(claudeAsk({ questions: [null] })), 'claude');
});

test('a recorded review line (PASS or BLOCK) lets the G1 request through on every host', (t) => {
    const { writeLog, hook } = repo(t);
    for (const line of [REVIEW_LINE, 'G1-spec-review: BLOCK /reports/r.md']) {
        writeLog(header() + '\n## Review\n' + line + '\n');
        assert.equal(hook(claudeAsk()).stdout, '', line);
        assert.equal(hook(codexAsk()).stdout, '', line);
        assert.equal(hook(copilotAsk({ message: 'G1 approve?' }), ['--host', 'copilot', '--event', 'PreToolUse']).stdout, '', line);
    }
});

test('a review line with another verdict or not at the line start does not count', (t) => {
    const { writeLog, hook } = repo(t);
    for (const body of ['G1-spec-review: MAYBE /r.md', '  G1-spec-review: PASS /r.md', 'see G1-spec-review: PASS']) {
        writeLog(header() + '\n' + body + '\n');
        assertDeniedWithHostShape(hook(claudeAsk()), 'claude');
    }
});

test('only a question whose header is G1 is the gate', (t) => {
    const { writeLog, hook } = repo(t);
    writeLog(header());
    const other = { questions: [{ header: 'Scope', question: 'Does G1 look right?' }] };
    assert.equal(hook(claudeAsk(other)).stdout, '');
    assert.equal(hook(claudeAsk({ questions: [{ header: 'G1 review' }] })).stdout, '');
    assert.equal(hook(claudeAsk({ questions: [{ question: 'Pick one' }] })).stdout, '');
    assertDeniedWithHostShape(hook(claudeAsk({ questions: [{ header: 'g1' }] })), 'claude');
    assertDeniedWithHostShape(hook(claudeAsk({ questions: [{ header: 'Scope' }, { header: ' G1 ' }] })), 'claude');
});

test('a headerless question whose text starts with G1 is the gate, and a flat top-level question counts', (t) => {
    const { writeLog, hook } = repo(t);
    writeLog(header());
    assertDeniedWithHostShape(hook(claudeAsk({ questions: [{ question: 'G1: approve?' }] })), 'claude');
    assertDeniedWithHostShape(hook(claudeAsk({ header: 'G1' })), 'claude');
});

test('tools that are not user-question tools are never gated', (t) => {
    const { writeLog, hook } = repo(t);
    writeLog(header());
    const out = hook({ hook_event_name: 'PreToolUse', tool_name: 'Bash', tool_input: g1Question });
    assert.equal(out.status, 0, out.stderr);
    assert.equal(out.stdout, '');
});

test('events other than PreToolUse and Stop pass silently', (t) => {
    const { writeLog, hook } = repo(t);
    writeLog(header());
    assert.equal(hook({ ...claudeAsk(), hook_event_name: 'PostToolUse' }).stdout, '');
    assert.equal(hook({ tool_name: 'AskUserQuestion', tool_input: g1Question }).stdout, '');
});

test('--event overrides the payload event name', (t) => {
    const { writeLog, hook } = repo(t);
    writeLog(header());
    assertDeniedWithHostShape(hook({ ...claudeAsk(), hook_event_name: 'Other' }, ['--event', 'PreToolUse']), 'claude');
});

test('the Stop hook blocks a turn that ends waiting for G1 at step 4, at most twice, counting in a side file', (t) => {
    const { writeLog, hook } = repo(t);
    const log = writeLog(header());
    for (let i = 0; i < 2; i++) {
        const out = parsed(hook(stop));
        assert.equal(out.decision, 'block');
        assert.match(out.reason, /^da\.loop G1 hook: the proposed specs have not been reviewed yet\./);
        assert.ok(out.reason.includes(log));
    }
    assert.equal(hook(stop).stdout, '');
    assert.equal(fs.readFileSync(log + '.g1hook', 'utf8'), '2');
});

test('the Stop counter is per run log', (t) => {
    const { writeLog, hook } = repo(t);
    writeLog(header({ start: '2026-11-20T10:00Z' }), 'a.md');
    for (let i = 0; i < 3; i++) hook(stop);
    writeLog(header({ start: '2026-11-21T10:00Z' }), 'b.md');
    assert.equal(parsed(hook(stop)).decision, 'block');
});

test('a corrupt Stop counter is treated as zero', (t) => {
    const { writeLog, hook } = repo(t);
    const log = writeLog(header());
    fs.writeFileSync(log + '.g1hook', 'garbage');
    assert.equal(parsed(hook(stop)).decision, 'block');
    assert.equal(fs.readFileSync(log + '.g1hook', 'utf8'), '1');
});

test('the Stop hook allows a recorded review, another step, and a running run; it writes no counter then', (t) => {
    const { writeLog, hook } = repo(t);
    const reviewed = writeLog(header() + '\n' + REVIEW_LINE + '\n');
    assert.equal(hook(stop).stdout, '');
    assert.equal(fs.existsSync(reviewed + '.g1hook'), false);
    const step5 = writeLog(header({ step: 5 }));
    assert.equal(hook(stop).stdout, '');
    const running = writeLog(header({ status: 'running', step: 4 }));
    assert.equal(hook(stop).stdout, '');
    assert.equal(fs.existsSync(step5 + '.g1hook') || fs.existsSync(running + '.g1hook'), false);
});

test('the Stop hook does not match step 40 as step 4', (t) => {
    const { writeLog, hook } = repo(t);
    writeLog(header({ step: 40 }));
    assert.equal(hook(stop).stdout, '');
});

test('a running run at any step still gates the G1 question', (t) => {
    const { writeLog, hook } = repo(t);
    writeLog(header({ status: 'running', step: 3 }));
    assertDeniedWithHostShape(hook(claudeAsk()), 'claude');
});

test('escalated, stopped and done runs do not gate', (t) => {
    const { writeLog, hook } = repo(t);
    for (const status of ['escalated', 'stopped', 'done']) {
        writeLog(header({ status }));
        assert.equal(hook(claudeAsk()).stdout, '', status);
        assert.equal(hook(stop).stdout, '', status);
    }
});

test('among active runs the one with the newest start is the gate, even when an older one holds the review', (t) => {
    const { writeLog, hook } = repo(t);
    writeLog(header({ start: '2026-11-19T10:00Z' }) + '\n' + REVIEW_LINE + '\n', 'old.md');
    writeLog(header({ start: '2026-11-21T10:00Z' }), 'new.md');
    const reason = parsed(hook(claudeAsk())).hookSpecificOutput.permissionDecisionReason;
    assert.ok(reason.includes('new.md'));
    assert.ok(!reason.includes('old.md'));
});

test('non-markdown files and an empty goal-runs directory are ignored', (t) => {
    const { writeLog, hook } = repo(t);
    writeLog(header(), 'notes.txt');
    assert.equal(hook(claudeAsk()).stdout, '');
});

test('the run log is found from the checkout root when the session starts in a subdirectory', (t) => {
    const { root, writeLog, hook } = repo(t);
    writeLog(header());
    const sub = path.join(root, 'deep/er');
    fs.mkdirSync(sub, { recursive: true });
    const out = spawnSync(process.execPath, [script], {
        input: JSON.stringify({ ...claudeAsk(), cwd: sub }), encoding: 'utf8',
        env: { ...process.env, CLAUDE_PROJECT_DIR: '' },
    });
    assertDeniedWithHostShape(out, 'claude');
    assertDeniedWithHostShape(hook({ ...claudeAsk(), cwd: sub }), 'claude');
});

test('malformed stdin JSON fails the hook with a non-zero exit and prints no decision', (t) => {
    const { writeLog, hook } = repo(t);
    writeLog(header());
    for (const input of ['{not json', '']) {
        const out = hook(input);
        assert.notEqual(out.status, 0);
        assert.equal(out.stdout, '');
        assert.match(out.stderr, /SyntaxError/);
    }
});


test('Codex asynchronous G1 question is gated by the same review', (t) => {
    const { writeLog, hook } = repo(t);
    writeLog(header());
    const payload = { hook_event_name: 'PreToolUse', tool_name: 'request_user_input_async',
        tool_input: { questions: [{ title: 'G1 approve the specs?', options: ['Approve', 'Reject'] }] } };
    assertDeniedWithHostShape(hook(payload), 'codex');
    writeLog(header() + '\n## Review\n' + REVIEW_LINE);
    assert.equal(hook(payload).stdout, '');
});
