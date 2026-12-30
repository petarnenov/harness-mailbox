import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';
import { GATES, HOSTS, formatHookMatrix, hookMatrix } from './hook-matrix.mjs';

const repoRoot = fileURLToPath(new URL('../../../../', import.meta.url));
const preflight = fileURLToPath(new URL('./preflight.mjs', import.meta.url));

function wiredCheckout(t) {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), 'hook-matrix-test-'));
    t.after(() => fs.rmSync(root, { recursive: true, force: true }));
    assert.equal(spawnSync('git', ['init', '-q', root]).status, 0);
    const texts = new Map();
    for (const hosts of Object.values(GATES)) {
        for (const checks of Object.values(hosts)) {
            for (const [file, text] of checks ?? []) {
                texts.set(file, `${texts.get(file) ?? ''}${text}\n`);
            }
        }
    }
    for (const [file, text] of texts) {
        fs.mkdirSync(path.dirname(path.join(root, file)), { recursive: true });
        fs.writeFileSync(path.join(root, file), text);
    }
    return root;
}

const states = (matrix) => Object.fromEntries(matrix.map(({ gate, cells }) => [gate, HOSTS.map((host) => cells[host].state)]));

test('a checkout that names every hook is wired wherever the host has the gate and none elsewhere', (t) => {
    assert.deepEqual(states(hookMatrix(wiredCheckout(t))), {
        'g1-spec-review': ['wired', 'wired', 'wired'],
        'run-close': ['wired', 'wired', 'wired'],
        adr: ['wired', 'none', 'none'],
        'path-guard': ['wired', 'none', 'none'],
    });
});

test('a file that lost its hook, or is missing, makes only that cell missing and names the file', (t) => {
    const root = wiredCheckout(t);
    fs.writeFileSync(path.join(root, '.claude/agents/da-python-writer.md'), 'path-guard.py\n');
    fs.rmSync(path.join(root, '.codex/hooks.json'));
    const matrix = hookMatrix(root);
    const cells = Object.fromEntries(matrix.map(({ gate, cells: byHost }) => [gate, byHost]));
    assert.deepEqual(cells.adr.claude, { state: 'missing', missing: ['.claude/agents/da-python-writer.md'] });
    assert.deepEqual(cells['g1-spec-review'].codex, { state: 'missing', missing: ['.codex/hooks.json'] });
    assert.equal(cells['path-guard'].claude.state, 'wired');
    const { ok, lines } = formatHookMatrix(matrix);
    assert.equal(ok, false);
    assert.equal(lines[0], 'HOOKS=MISSING');
    assert.ok(lines.includes('missing  adr on claude: .claude/agents/da-python-writer.md'));
    assert.ok(lines.includes('missing  run-close on codex: .codex/hooks.json'));
});

test('a directory in place of a hook file counts as missing', (t) => {
    const root = wiredCheckout(t);
    fs.rmSync(path.join(root, '.github/hooks/da-loop.json'));
    fs.mkdirSync(path.join(root, '.github/hooks/da-loop.json'));
    assert.equal(states(hookMatrix(root))['g1-spec-review'][2], 'missing');
});

test('the report prints one aligned row per gate under the host header', (t) => {
    const { ok, lines } = formatHookMatrix(hookMatrix(wiredCheckout(t)));
    assert.equal(ok, true);
    assert.deepEqual(lines, [
        'HOOKS=OK',
        'gate            claude   codex    copilot',
        'g1-spec-review  wired    wired    wired',
        'run-close       wired    wired    wired',
        'adr             wired    none     none',
        'path-guard      wired    none     none',
    ]);
});

test('this repository is fully wired', () => {
    assert.equal(formatHookMatrix(hookMatrix(repoRoot)).ok, true);
});

test('preflight --hooks prints only the matrix and exits 0 when wired, 1 when a hook is missing', (t) => {
    const root = wiredCheckout(t);
    const wired = spawnSync(process.execPath, [preflight, '--hooks'], { cwd: root, encoding: 'utf8' });
    assert.equal(wired.status, 0);
    assert.equal(wired.stdout.split('\n')[0], 'HOOKS=OK');
    assert.ok(!wired.stdout.includes('PREFLIGHT='));
    fs.writeFileSync(path.join(root, '.claude/settings.json'), '{}\n');
    const missing = spawnSync(process.execPath, [preflight, '--hooks'], { cwd: root, encoding: 'utf8' });
    assert.equal(missing.status, 1);
    assert.equal(missing.stdout.split('\n')[0], 'HOOKS=MISSING');
    assert.match(missing.stdout, /^missing {2}g1-spec-review on claude: \.claude\/settings\.json$/m);
});
