import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';
import { closingGaps, requiresAdrReview, stopReason } from './run-close-hook.mjs';

const script = fileURLToPath(new URL('./run-close-hook.mjs', import.meta.url));
const LOG = '2026-11-20-sample.md';
const LEDGER = `## Runs\n| 2026-11-20 | .claude/goal-runs/${LOG} | LOW |\n\n## Lessons\n`;

function runLog({ status = 'done', step = 10, tasks = '- [x] T1 · done', report = 'Changed one file.',
    retro = 'No friction.', recurred = ['recurred: none'], evidence = 'LESSONS=OK' } = {}) {
    return [`# sample ticket: none tier: LOW start: 2026-11-20T10:00Z status: ${status} step: ${step} loop: da.loop@2026-11-20.1`,
        '## Tasks', tasks, '## Evidence', evidence, '## Report', report, '## Retro', retro, ...recurred, ''].join('\n');
}

test('a fully closed run has no gaps', () => {
    assert.deepEqual(closingGaps(LOG, runLog(), LEDGER), []);
});

test('running and waiting-user runs are not judged by the closing contract', () => {
    assert.deepEqual(closingGaps(LOG, runLog({ status: 'running', step: 5, report: '', retro: '' }), ''), []);
    assert.deepEqual(closingGaps(LOG, runLog({ status: 'waiting-user', step: 4, report: '' }), ''), []);
});

test('a done run stopped after step 9 reports every missing closing step', () => {
    const gaps = closingGaps(LOG, runLog({ step: 9, report: '', retro: '', recurred: [], evidence: '' }), '## Runs\n');
    assert.equal(gaps.length, 6);
    assert.match(gaps.join('\n'), /step: 10/);
    assert.match(gaps.join('\n'), /## Report/);
    assert.match(gaps.join('\n'), /## Retro/);
    assert.match(gaps.join('\n'), /found 0/);
    assert.match(gaps.join('\n'), /## Runs/);
    assert.match(gaps.join('\n'), /LESSONS=/);
});

test('a retro holding only the recurred marker is not a retro', () => {
    assert.deepEqual(closingGaps(LOG, runLog({ retro: '' }), LEDGER), ['`## Retro` has no retro text (step 10.1)']);
});

test('two recurred markers are a gap', () => {
    const gaps = closingGaps(LOG, runLog({ recurred: ['recurred: none', 'recurred: K12'] }), LEDGER);
    assert.deepEqual(gaps, ['expected exactly one `recurred: none|K..` line, found 2 (step 10.1)']);
});

test('the ledger row must sit under ## Runs, not elsewhere', () => {
    const ledger = `## Runs\n\n## Lessons\n| K1 | evidence .claude/goal-runs/${LOG} |\n`;
    assert.deepEqual(closingGaps(LOG, runLog(), ledger), ['no row under `## Runs` in lessons.md (step 10.2)']);
});

test('protect: a row naming the run log, bare or in a table cell, registers it', () => {
    for (const row of [LOG, `| 2026-11-20 | ${LOG} | LOW |`, `- \`.claude/goal-runs/${LOG}\``]) {
        assert.deepEqual(closingGaps(LOG, runLog(), `## Runs\n${row}\n\n## Lessons\n`), [], row);
    }
});

test('a row for a longer log name does not register a run log whose name is a substring of it', () => {
    const ledger = '## Runs\n| 2026-11-20 | .claude/goal-runs/team-setup.md | LOW |\n\n## Lessons\n';
    assert.deepEqual(closingGaps('setup.md', runLog(), ledger), ['no row under `## Runs` in lessons.md (step 10.2)']);
});

test('a row for a shorter log name does not register a run log whose name contains it', () => {
    const ledger = '## Runs\n| 2026-11-20 | .claude/goal-runs/setup.md | LOW |\n\n## Lessons\n';
    assert.deepEqual(closingGaps('team-setup.md', runLog(), ledger), ['no row under `## Runs` in lessons.md (step 10.2)']);
});

test('a row ending with the log name and a sentence period registers it', () => {
    assert.deepEqual(closingGaps('setup.md', runLog(), '## Runs\n| 2026-11-20 | closed in setup.md.\n\n## Lessons\n'), []);
});

test('a row naming a backup of the log does not register the log', () => {
    const gaps = closingGaps('setup.md', runLog(), '## Runs\n| 2026-11-20 | .claude/goal-runs/setup.md.bak | LOW |\n\n## Lessons\n');
    assert.deepEqual(gaps, ['no row under `## Runs` in lessons.md (step 10.2)']);
});

test('letters of any script count as name characters when matching a row', () => {
    const named = (row) => closingGaps('ревю.md', runLog(), `## Runs\n| 2026-11-20 | ${row} | LOW |\n\n## Lessons\n`);
    assert.deepEqual(named('проверкаревю.md'), ['no row under `## Runs` in lessons.md (step 10.2)']);
    assert.deepEqual(named('.claude/goal-runs/ревю.md'), []);
});

test('done needs every task ticked; escalated and stopped runs may leave tasks open', () => {
    const open = '- [x] T1 · done\n- [ ] T2 · blocked';
    assert.deepEqual(closingGaps(LOG, runLog({ tasks: open }), LEDGER), ['`status: done` with an unticked task (step 9)']);
    assert.deepEqual(closingGaps(LOG, runLog({ status: 'escalated', tasks: open }), LEDGER), []);
    assert.deepEqual(closingGaps(LOG, runLog({ status: 'stopped', tasks: open }), LEDGER), []);
});

test('an escalated run still needs its report and retro', () => {
    const gaps = closingGaps(LOG, runLog({ status: 'escalated', report: '', retro: '' }), LEDGER);
    assert.deepEqual(gaps, ['`## Report` is missing or empty (step 9)', '`## Retro` has no retro text (step 10.1)']);
});

test('a finished run that leaves a dirty working tree names the dirty paths as a gap', () => {
    const dirty = { dirtyPaths: ['.claude/skills/da.loop/lessons.md', 'notes.txt'] };
    for (const status of ['done', 'escalated', 'stopped']) {
        const gaps = closingGaps(LOG, runLog({ status }), LEDGER, dirty);
        assert.equal(gaps.length, 1, status);
        assert.match(gaps[0], /working tree is not clean \(2 paths: \.claude\/skills\/da\.loop\/lessons\.md, notes\.txt\)/);
    }
});

test('protect: a clean tree adds no gap, and running or waiting-user runs ignore a dirty tree', () => {
    const dirty = { dirtyPaths: ['notes.txt'] };
    assert.deepEqual(closingGaps(LOG, runLog(), LEDGER, { dirtyPaths: [] }), []);
    assert.deepEqual(closingGaps(LOG, runLog({ status: 'running', step: 5 }), LEDGER, dirty), []);
    assert.deepEqual(closingGaps(LOG, runLog({ status: 'waiting-user', step: 4 }), LEDGER, dirty), []);
    assert.equal(stopReason(`/r/${LOG}`, runLog({ status: 'waiting-user', step: 4 }), LEDGER, dirty), null);
});

test('a dirty-tree gap lists at most five paths and counts the rest', () => {
    const dirtyPaths = ['a', 'b', 'c', 'd', 'e', 'f', 'g'];
    const [gap] = closingGaps(LOG, runLog(), LEDGER, { dirtyPaths });
    assert.match(gap, /\(7 paths: a, b, c, d, e, \+2 more\)/);
});

test('stopReason blocks a running run and an unclosed finished run, and passes a closed one', () => {
    assert.match(stopReason(`/r/${LOG}`, runLog({ status: 'running', step: 6 }), LEDGER), /still `status: running`/);
    assert.match(stopReason(`/r/${LOG}`, runLog({ report: '' }), LEDGER), /closing steps are incomplete: `## Report`/);
    assert.equal(stopReason(`/r/${LOG}`, runLog(), LEDGER), null);
    assert.equal(stopReason(`/r/${LOG}`, runLog({ status: 'waiting-user', step: 4 }), ''), null);
});

function repo(t) {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), 'close-hook-test-'));
    t.after(() => fs.rmSync(root, { recursive: true, force: true }));
    assert.equal(spawnSync('git', ['init', '-q', root]).status, 0);
    fs.mkdirSync(path.join(root, '.claude/goal-runs'), { recursive: true });
    fs.mkdirSync(path.join(root, '.claude/skills/da.loop'), { recursive: true });
    fs.writeFileSync(path.join(root, '.claude/skills/da.loop/lessons.md'), LEDGER);
    fs.writeFileSync(path.join(root, '.gitignore'), '.claude/goal-runs/\n');
    for (const args of [['add', '-A'], ['-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'base']]) {
        assert.equal(spawnSync('git', ['-C', root, ...args]).status, 0);
    }
    const hook = () => spawnSync(process.execPath, [script], {
        input: JSON.stringify({ hook_event_name: 'Stop', cwd: root }), encoding: 'utf8',
        env: { ...process.env, CLAUDE_PROJECT_DIR: root },
    });
    return { root, hook };
}

function age(counter) {
    const earlier = new Date(Date.now() - 60 * 1000);
    fs.utimesSync(counter, earlier, earlier);
}

test('the Stop hook blocks an unclosed recent run at most three times', (t) => {
    const { root, hook } = repo(t);
    fs.writeFileSync(path.join(root, '.claude/goal-runs', LOG), runLog({ report: '' }));
    const counter = path.join(root, '.claude/goal-runs', LOG + '.closehook');
    for (let i = 0; i < 3; i++) {
        const out = hook();
        assert.equal(out.status, 0, out.stderr);
        assert.equal(JSON.parse(out.stdout).decision, 'block');
        age(counter);
    }
    assert.equal(hook().stdout, '');
    assert.equal(fs.readFileSync(counter, 'utf8'), '3');
});

test('two registrations of the hook that answer the same stop both block and use one block', (t) => {
    const { root, hook } = repo(t);
    fs.writeFileSync(path.join(root, '.claude/goal-runs', LOG), runLog({ report: '' }));
    const counter = path.join(root, '.claude/goal-runs', LOG + '.closehook');
    for (const used of ['1', '2', '3']) {
        for (const registration of ['.claude/settings.json', '.github/hooks/da-loop.json']) {
            const out = hook();
            assert.equal(out.status, 0, out.stderr);
            assert.equal(JSON.parse(out.stdout).decision, 'block', registration);
            assert.equal(fs.readFileSync(counter, 'utf8'), used, registration);
        }
        age(counter);
    }
    assert.equal(hook().stdout, '');
});

test('the Stop hook blocks a closed run while the checkout has uncommitted files, and passes once it is clean', (t) => {
    const { root, hook } = repo(t);
    fs.writeFileSync(path.join(root, '.claude/goal-runs', LOG), runLog());
    fs.writeFileSync(path.join(root, 'left-behind.txt'), 'x');
    const blocked = hook();
    assert.equal(blocked.status, 0, blocked.stderr);
    assert.equal(JSON.parse(blocked.stdout).decision, 'block');
    assert.match(JSON.parse(blocked.stdout).reason, /working tree is not clean \(.*left-behind\.txt/);
    const git = (...args) => assert.equal(spawnSync('git', ['-C', root, ...args]).status, 0);
    git('add', '-A');
    git('-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'close');
    assert.equal(hook().stdout, '');
});

test('the Stop hook ignores a run log not touched within two hours, and a closed run', (t) => {
    const { root, hook } = repo(t);
    const log = path.join(root, '.claude/goal-runs', LOG);
    fs.writeFileSync(log, runLog());
    assert.equal(hook().stdout, '');
    fs.writeFileSync(log, runLog({ status: 'running', step: 5 }));
    const old = new Date(Date.now() - 3 * 60 * 60 * 1000);
    fs.utimesSync(log, old, old);
    assert.equal(hook().stdout, '');
});

test('a run that needs the ADR review closes only when its last ADR verdict is PASS', () => {
    const adr = { adrRequired: true };
    const gap = ['the last `ADR-review:` line is not `PASS` (code writer used in a repository with ADRs)'];
    assert.deepEqual(closingGaps(LOG, runLog(), LEDGER, adr), gap);
    assert.deepEqual(closingGaps(LOG, runLog({ evidence: 'LESSONS=OK\nADR-review: BLOCK /r1' }), LEDGER, adr), gap);
    const passed = runLog({ evidence: 'LESSONS=OK\nADR-review: BLOCK /r1\nADR-review: PASS /r2' });
    assert.deepEqual(closingGaps(LOG, passed, LEDGER, adr), []);
    assert.deepEqual(closingGaps(LOG, runLog(), LEDGER), []);
});

test('requiresAdrReview needs both tracked ADRs and a code writer delegation', (t) => {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), 'close-adr-test-'));
    t.after(() => fs.rmSync(root, { recursive: true, force: true }));
    assert.equal(spawnSync('git', ['init', '-q', root]).status, 0);
    const withWriter = '# x status: done\n## Delegations\n- da-python-writer T1 done\n## Review\n';
    assert.equal(requiresAdrReview(root, withWriter), false);
    fs.mkdirSync(path.join(root, 'docs/adr'), { recursive: true });
    fs.writeFileSync(path.join(root, 'docs/adr/0001.md'), 'status: accepted\n');
    spawnSync('git', ['-C', root, 'add', 'docs']);
    assert.equal(requiresAdrReview(root, withWriter), true);
    assert.equal(requiresAdrReview(root, '# x status: done\n## Delegations\nnone\n## Review\nda-python-writer\n'), false);
});

const G2_GAP = '`tier: HIGH` run without a `G2: approved|authorized` line under `## Gates` (step 9)';
function g2Log({ tier = 'HIGH', status = 'done', loop = 'da.loop@2026-12-03.1', gates = ['- G2: approved by the user'], heading = 'Gates' } = {}) {
    return [`# sample ticket: none tier: ${tier} start: 2026-12-03T10:00Z status: ${status} step: 10 loop: ${loop}`,
        '## Tasks', '- [x] T1 · done', '## Review', 'pr-review: none', ...(heading === null ? [] : [`## ${heading}`, ...gates]), '## Evidence', 'LESSONS=OK',
        '## Report', 'Changed one file.', '## Retro', 'No friction.', 'recurred: none', ''].join('\n');
}
test('C10 a done HIGH run at da.loop@2026-12-03.1 without a G2 line has the G2 gap', () => {
    assert.deepEqual(closingGaps(LOG, g2Log({ gates: ['- G1: approved'] }), LEDGER), [G2_GAP]);
});
test('C10 a G2 line of the form "- G2: approved" or "G2: authorized" closes the gap', () => {
    for (const line of ['- G2: approved', 'G2: authorized by the user on 2026-12-03', '  - G2: approved', '- G2: approved; ticket none']) {
        assert.deepEqual(closingGaps(LOG, g2Log({ gates: ['- G1: approved', line] }), LEDGER), [], line);
    }
});
test('C10 a G2 line that does not say approved or authorized does not close the gap', () => {
    for (const line of ['- G2: pending', '- G2: unapproved', '- G2:approved', '- G2 approved', '- g2: approved', '- G22: approved', '- not G2: approved']) {
        assert.deepEqual(closingGaps(LOG, g2Log({ gates: [line] }), LEDGER), [G2_GAP], line);
    }
});
test('C10 a run at an older loop version is not asked for a G2 line', () => {
    for (const loop of ['da.loop@2026-12-02.3', 'da.loop@2026-12-02.99', 'da.loop@2026-11-30.1', 'da.loop@2025-12-03.5']) {
        assert.deepEqual(closingGaps(LOG, g2Log({ loop, gates: [] }), LEDGER), [], loop);
    }
});
test('C10 loop versions at or after the cut-over are asked for a G2 line, compared numerically', () => {
    for (const loop of ['da.loop@2026-12-03.1', 'da.loop@2026-12-03.2', 'da.loop@2026-12-03.9', 'da.loop@2026-12-03.10',
        'da.loop@2026-12-03.100', 'da.loop@2026-12-04.1', 'da.loop@2027-01-01.1', 'da.loop@2026-12-04.0']) {
        assert.deepEqual(closingGaps(LOG, g2Log({ loop, gates: [] }), LEDGER), [G2_GAP], loop);
    }
});
test('C10 minor 0 on the cut-over date is older than minor 1', () => {
    assert.deepEqual(closingGaps(LOG, g2Log({ loop: 'da.loop@2026-12-03.0', gates: [] }), LEDGER), []);
});
test('C10 a run without a readable loop version is not asked for a G2 line', () => {
    for (const loop of ['none', 'da.loop@unknown', 'da.loop@2026-12-03']) {
        assert.deepEqual(closingGaps(LOG, g2Log({ loop, gates: [] }), LEDGER), [], loop);
    }
});
test('C10 only a done HIGH run needs a G2 line: other tiers and statuses are not asked', () => {
    for (const tier of ['MEDIUM', 'LOW', 'HIGHER']) {
        assert.deepEqual(closingGaps(LOG, g2Log({ tier, gates: [] }), LEDGER), [], tier);
    }
    for (const status of ['stopped', 'escalated']) {
        assert.deepEqual(closingGaps(LOG, g2Log({ status, gates: [] }), LEDGER), [], status);
    }
    assert.deepEqual(closingGaps(LOG, g2Log({ status: 'running', gates: [] }), LEDGER), []);
    assert.deepEqual(closingGaps(LOG, g2Log({ status: 'waiting-user', gates: [] }), LEDGER), []);
});
test('C10 a G2 line in another section does not count', () => {
    for (const heading of ['Report', 'Evidence', 'Retro', 'Tasks']) {
        const text = g2Log({ gates: [] }).replace(`## ${heading}\n`, `## ${heading}\n- G2: approved\n`);
        assert.deepEqual(closingGaps(LOG, text, LEDGER), [G2_GAP], heading);
    }
});
test('C10 a G2 line after the next heading does not count for ## Gates', () => {
    assert.deepEqual(closingGaps(LOG, g2Log({ gates: ['- G1: approved'] }).replace('## Evidence', '## Evidence\n- G2: approved'), LEDGER), [G2_GAP]);
});
test('C10 a G2 line under a heading that only starts with Gates does not count', () => {
    assert.deepEqual(closingGaps(LOG, g2Log({ heading: 'Gates old' }), LEDGER), [G2_GAP]);
});
test('C10 a run log without a ## Gates section has the G2 gap', () => {
    assert.deepEqual(closingGaps(LOG, g2Log({ heading: null }), LEDGER), [G2_GAP]);
});
test('C10 an empty ## Gates section has the G2 gap', () => {
    assert.deepEqual(closingGaps(LOG, g2Log({ gates: [] }), LEDGER), [G2_GAP]);
});
test('C10 the G2 gap is reported next to other gaps, not instead of them', () => {
    const gaps = closingGaps(LOG, g2Log({ gates: [] }).replace('- [x] T1', '- [ ] T1'), LEDGER, { dirtyPaths: ['a'] });
    assert.equal(gaps.length, 3); assert.ok(gaps.includes(G2_GAP));
});
test('C10 stopReason blocks a done HIGH run without G2 and passes it with one', () => {
    assert.match(stopReason(`/r/${LOG}`, g2Log({ gates: [] }), LEDGER), /G2: approved\|authorized/);
    assert.equal(stopReason(`/r/${LOG}`, g2Log(), LEDGER), null);
});
test('protect: a LOW done run at the previous loop version stays closed without Gates', () => {
    assert.deepEqual(closingGaps(LOG, runLog(), LEDGER), []);
});

for (const [label, opts] of [
    ['fenced marker', { recurred: ['~~~', 'recurred: none', '~~~'] }],
    ['adjacent comments', { recurred: ['<!-- first', '--> <!-- second', 'recurred: K30', '-->'] }],
    ['hidden marker', { recurred: ['<!--', 'recurred: K30', '-->'] }],
    ['misplaced marker', { report: 'Changed one file.\nrecurred: none', recurred: [] }],
    ['duplicate Retro', { retro: 'First.\n## Retro\nSecond.' }],
    ['invalid id', { recurred: ['recurred: K3'] }],
    ['invalid companion', { recurred: ['recurred: none', 'recurred: unknown'] }],
]) {
    test(`review: closing rejects ${label}`, () => {
        assert.match(closingGaps(LOG, runLog(opts), LEDGER).join('\n'), /recurred|Retro/);
    });
}

for (const example of ['~~~\nrecurred: K30\n~~~', '<!--\nrecurred: K30\n-->']) {
    test(`review: closing ignores a ${example.startsWith('~') ? 'fenced' : 'hidden'} example beside a real marker`, () => {
        assert.deepEqual(closingGaps(LOG, runLog({ retro: `No friction.\n${example}` }), LEDGER), []);
    });
}

test('the Copilot agentStop hook is wired and its payload keeps a running run open', (t) => {
    const config = fileURLToPath(new URL('../../../../.github/hooks/da-loop.json', import.meta.url));
    const { agentStop } = JSON.parse(fs.readFileSync(config, 'utf8')).hooks;
    assert.equal(agentStop.length, 1);
    assert.match(agentStop[0].bash, /run-close-hook\.mjs/);
    const root = fs.mkdtempSync(path.join(os.tmpdir(), 'copilot-stop-test-'));
    t.after(() => fs.rmSync(root, { recursive: true, force: true }));
    assert.equal(spawnSync('git', ['init', '-q', root]).status, 0);
    fs.mkdirSync(path.join(root, '.claude/goal-runs'), { recursive: true });
    fs.writeFileSync(path.join(root, '.claude/goal-runs', LOG), runLog({ status: 'running' }));
    const { CLAUDE_PROJECT_DIR: _inherited, ...env } = process.env;
    const input = JSON.stringify({ sessionId: 's1', timestamp: 1, cwd: root, transcriptPath: '', stopReason: 'end_turn', stop_hook_active: false });
    const out = spawnSync(process.execPath, [script], { input, encoding: 'utf8', cwd: os.tmpdir(), env });
    assert.equal(out.status, 0, out.stderr);
    const { decision, reason } = JSON.parse(out.stdout);
    assert.equal(decision, 'block');
    assert.match(reason, /still `status: running`/);
});
