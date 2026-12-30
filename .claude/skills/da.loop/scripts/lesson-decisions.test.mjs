import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';
import { closingGaps } from './run-close-hook.mjs';

const learn = fileURLToPath(new URL('./learn.mjs', import.meta.url));
const LOG = '2026-12-29-sample.md';
const LEDGER = `## Runs\n| 2026-12-29 | .claude/goal-runs/${LOG} | LOW |\n\n## Lessons\n| K01 | proposed |\n`;
const REASON = 'covered by rule K7.3 of the code book';

function runLog({ review = [], pr = 'pr-review: none', retro = [], loop = 'da.loop@2026-12-29.1', status = 'done' } = {}) {
    return [`# sample ticket: none tier: LOW start: 2026-12-29T10:00:00Z status: ${status} step: 10 loop: ${loop}`,
        '## Tasks', '- [x] T1 · done', '## Evidence', 'LESSONS=OK', '## Review', ...review, ...(pr ? [pr] : []),
        '## Report', 'Changed one file.', '## Retro', 'No friction.', ...retro, 'recurred: none', ''].join('\n');
}
const gaps = (options) => closingGaps(LOG, runLog(options), LEDGER);
const F1 = 'blocking-finding: F1 the denial test passes without the guard';

test('a run without blocking findings closes without decisions', () => {
    assert.deepEqual(gaps(), []);
    assert.deepEqual(gaps({ review: ['code review: PASS, 0 blocking, 2 should-fix'] }), []);
});

test('a filed lesson or a concrete reason decides a finding', () => {
    assert.deepEqual(gaps({ review: [F1], retro: ['lesson-decision: F1 -> K01'] }), []);
    assert.deepEqual(gaps({ review: [`- ${F1}`], retro: [`- lesson-decision: F1 -> none (${REASON})`] }), []);
});

test('a finding without a decision blocks every final status', () => {
    for (const status of ['done', 'stopped', 'escalated']) {
        const found = gaps({ review: [F1], status });
        assert.equal(found.length, 1, status);
        assert.match(found[0], /finding F1 has no/);
    }
});

test('running logs and logs before the cut-over are not judged', () => {
    assert.deepEqual(gaps({ review: [F1], status: 'running' }), []);
    assert.deepEqual(gaps({ review: [F1], pr: null, loop: 'da.loop@2026-12-28.2' }), []);
});

for (const [label, options, expected] of [
    ['an empty reason', { retro: ['lesson-decision: F1 -> none ()'] }, /malformed .lesson-decision/],
    ['no reason', { retro: ['lesson-decision: F1 -> none'] }, /malformed .lesson-decision/],
    ['a placeholder reason', { retro: ['lesson-decision: F1 -> none (not reusable)'] }, /no concrete reason/],
    ['a lesson without a ledger row', { retro: ['lesson-decision: F1 -> K02'] }, /K02, which has no row/],
    ['two decisions', { retro: ['lesson-decision: F1 -> K01', `lesson-decision: F1 -> none (${REASON})`] }, /more than one/],
    ['an unknown finding', { retro: ['lesson-decision: F1 -> K01', 'lesson-decision: F2 -> K01'] }, /F2 names no listed/],
    ['a finding listed twice', { review: [F1, F1], retro: ['lesson-decision: F1 -> K01'] }, /F1 is listed twice/],
    ['a finding without an id', { review: [F1, 'blocking-finding: no id'], retro: ['lesson-decision: F1 -> K01'] }, /malformed .blocking-finding/],
]) {
    test(`${label} is a gap`, () => {
        assert.match(gaps({ review: [F1], ...options }).join('\n'), expected);
    });
}

test('reviews that report more blocking findings than are listed are a gap', () => {
    for (const line of ['code r1: BLOCK', 'VERDICT=BLOCK', 'spec review BLOCKING=1', 'round 1: 1 blocking, 3 nits', 'round 1: blocking 1']) {
        assert.match(gaps({ review: [line] }).join('\n'), /reports 1 blocking finding\(s\) but lists 0/, line);
    }
    assert.match(gaps({ review: ['BLOCKING=2', F1], retro: ['lesson-decision: F1 -> K01'] }).join('\n'), /reports 2 .* lists 1/);
});

test('every separator the review reports use keeps the count', () => {
    for (const line of ['BLOCK with 2 blocking and 5 should-fix findings', 'BLOCK, 2 blocking (first; second)', 'BLOCK (2 blocking, 7 should-fix)']) {
        assert.match(gaps({ review: [line] }).join('\n'), /reports 2 blocking/, line);
    }
});

test('a later round that repeats a finding does not raise the count', () => {
    const review = ['r1: 1 blocking', F1, 'r2: 1 blocking', 'r3: PASS'];
    assert.deepEqual(gaps({ review, retro: ['lesson-decision: F1 -> K01'] }), []);
});

test('a summary of the Pull Request review is not a finding of another review', () => {
    const pr = 'pr-review: #22 blocking=1';
    const finding = 'blocking-finding: F1 PR strategies run without a bound';
    const retro = ['lesson-decision: F1 -> K01'];
    const summaries = ['PR review: 1 blocking', '- the Pull Request review: 1 blocking', '- PR #22: 1 blocking',
        ...['Copilot', 'Claude', 'Codex', 'Maria'].flatMap((reviewer) => [`${reviewer} review of PR #22: 1 blocking`,
            `- ${reviewer} PR review: 1 blocking`, `${reviewer} review on the Pull Request: 1 blocking`])];
    for (const summary of summaries) {
        assert.deepEqual(gaps({ pr, review: [summary, finding], retro }), [], summary);
    }
    assert.match(gaps({ pr, review: ['code r1: 1 blocking', finding], retro }).join('\n'), /reports 1 .* lists 0/);
});

test('a review that does not name the Pull Request counts as a review of the run, whoever wrote it', () => {
    const labels = ['Copilot review', 'Claude review', 'Codex review', 'code review', 'pre-PR review', 'review before the PR'];
    for (const label of labels) {
        assert.match(gaps({ review: [`${label}: 1 blocking`] }).join('\n'), /reports 1 .* lists 0/, label);
    }
});

test('prose about blocking work is not a finding count', () => {
    assert.deepEqual(gaps({ review: ['the pool holds 8 blocking threads', 'no BLOCK rounds'] }), []);
});

test('decisions in a fence or outside the retro do not count', () => {
    const decision = 'lesson-decision: F1 -> K01';
    assert.match(gaps({ review: [F1], retro: ['~~~', decision, '~~~'] }).join('\n'), /F1 has no/);
    assert.match(gaps({ review: [F1, decision] }).join('\n'), /F1 has no/);
});

test('decision lines alone are not a retro', () => {
    const text = runLog({ review: [F1], retro: ['lesson-decision: F1 -> K01'] }).replace('No friction.\n', '');
    assert.deepEqual(closingGaps(LOG, text, LEDGER), ['`## Retro` has no retro text (step 10.1)']);
});

test('the result of the Pull Request review is recorded exactly once', () => {
    assert.match(gaps({ pr: null }).join('\n'), /exactly one .pr-review:. line .* found 0/);
    assert.match(gaps({ review: ['pr-review: none'] }).join('\n'), /found 2/);
    for (const line of ['pr-review: pending', 'pr-review: #22', 'pr-review: #22 unavailable (none)']) {
        assert.match(gaps({ pr: line }).join('\n'), /malformed .pr-review/, line);
    }
    assert.deepEqual(gaps({ pr: 'pr-review: #22 blocking=0' }), []);
    assert.deepEqual(gaps({ pr: 'pr-review: #22 unavailable (no review within 10 minutes)' }), []);
});

test('blocking comments of the Pull Request review need findings and decisions', () => {
    const pr = 'pr-review: #22 blocking=1';
    assert.match(gaps({ pr }).join('\n'), /reports 1 blocking finding\(s\) but 0/);
    const review = ['blocking-finding: F1 PR strategies run without a bound'];
    assert.match(gaps({ pr, review }).join('\n'), /F1 has no/);
    assert.deepEqual(gaps({ pr, review, retro: ['lesson-decision: F1 -> K01'] }), []);
});

function checkedRepository(t, text) {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), 'lesson-decisions-'));
    t.after(() => fs.rmSync(root, { recursive: true, force: true }));
    assert.equal(spawnSync('git', ['init', '-q', root]).status, 0);
    const put = (file, content) => {
        fs.mkdirSync(path.dirname(path.join(root, file)), { recursive: true });
        fs.writeFileSync(path.join(root, file), content);
    };
    put('.claude/skills/da.loop/lessons.md', LEDGER.replace('| K01 | proposed |\n', ''));
    put(`.claude/goal-runs/${LOG}`, text);
    return spawnSync(process.execPath, [learn, 'check'], { cwd: root, encoding: 'utf8' }).stdout;
}

test('learn.mjs check prints the totals and fails on a missing decision', (t) => {
    const undecided = checkedRepository(t, runLog({ review: [F1] }));
    assert.match(undecided, /^LESSONS=FAIL .* blocking=1 decided=0 filed=0$/m);
    assert.match(undecided, /^error .*2026-12-29-sample\.md: blocking finding F1 has no/m);
    const decided = checkedRepository(t, runLog({ review: [F1], retro: [`lesson-decision: F1 -> none (${REASON})`] }));
    assert.match(decided, /^LESSONS=\S+ .* blocking=1 decided=1 filed=0$/m);
    assert.doesNotMatch(decided, /has no .lesson-decision/);
});

test('learn.mjs check counts the reported findings of older logs without failing them', (t) => {
    const output = checkedRepository(t, runLog({ review: ['r1: 2 blocking', 'r2: 2 blocking', 'r3: PASS'], pr: null, loop: 'da.loop@2026-12-28.2' }));
    assert.match(output, / blocking=2 decided=0 filed=0$/m);
    assert.doesNotMatch(output, /2026-12-29-sample\.md: /);
});
