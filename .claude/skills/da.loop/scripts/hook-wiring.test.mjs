import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';

const root = fileURLToPath(new URL('../../../../', import.meta.url));
const read = (file) => fs.readFileSync(path.join(root, file), 'utf8');
const NODE_MISSING = 'da.loop hook not run: node is not on PATH';

const frontmatterCommands = (file) => [...read(file).split('\n---\n')[0].matchAll(/^ +command: '(.*)'$/gm)].map((m) => m[1]);
const settingsCommands = () => {
    const { hooks } = JSON.parse(read('.claude/settings.json'));
    return [...hooks.PreToolUse, ...hooks.Stop].flatMap((group) => group.hooks.map((hook) => hook.command));
};
const jsonCommands = (file, key) => {
    const found = [];
    JSON.stringify(JSON.parse(read(file)), (name, value) => {
        if (name === key) found.push(value);
        return value;
    });
    return found;
};

const HOOK_SCRIPTS = ['g1-spec-review-hook.mjs', 'run-close-hook.mjs'];

function checkout(t, hookBody) {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'hook-wiring-test-'));
    t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
    assert.equal(spawnSync('git', ['init', '-q', dir]).status, 0);
    if (hookBody !== undefined) {
        const scripts = path.join(dir, '.claude/skills/da.loop/scripts');
        fs.mkdirSync(scripts, { recursive: true });
        for (const name of HOOK_SCRIPTS) fs.writeFileSync(path.join(scripts, name), hookBody);
    }
    return dir;
}

function binDir(t, tools) {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'hook-wiring-bin-'));
    t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
    for (const [name, target] of Object.entries(tools)) fs.symlinkSync(target, path.join(dir, name));
    return dir;
}

const which = (tool) => spawnSync('sh', ['-c', `command -v ${tool}`], { encoding: 'utf8' }).stdout.trim();
const run = (command, projectDir, bin) => spawnSync('/bin/sh', ['-c', command], {
    cwd: projectDir, input: '{}', encoding: 'utf8', env: { PATH: bin, HOME: process.env.HOME ?? os.homedir(), CLAUDE_PROJECT_DIR: projectDir },
});

test('the project settings run the same gate hooks as the skill frontmatter, so they work without the skill', () => {
    assert.deepEqual(settingsCommands(), frontmatterCommands('.claude/skills/da.loop/SKILL.md'));
    const { hooks } = JSON.parse(read('.claude/settings.json'));
    assert.deepEqual(hooks.PreToolUse.map((group) => group.matcher), ['AskUserQuestion']);
});

const everyHookCommand = () => [
    ...settingsCommands(),
    ...frontmatterCommands('.claude/skills/da.loop/SKILL.md'),
    ...jsonCommands('.codex/hooks.json', 'command').filter((command) => command.includes('.mjs')),
    ...jsonCommands('.github/hooks/da-loop.json', 'bash').filter((command) => command.includes('.mjs')),
];

test('every hook command on every host reports a missing node instead of passing silently', () => {
    const commands = everyHookCommand();
    assert.equal(commands.length, 12);
    for (const command of commands) {
        assert.ok(command.includes(`{ echo "${NODE_MISSING}" >&2; exit 1; }`), command);
        assert.ok(!command.includes('! command -v node >/dev/null ||'), command);
    }
});

test('without node every hook command exits 1 with the fixed line on stderr', (t) => {
    const bin = binDir(t, { git: which('git') });
    for (const command of everyHookCommand()) {
        const out = run(command, checkout(t, 'process.exit(0);\n'), bin);
        assert.equal(out.status, 1, command);
        assert.equal(out.stderr.trim(), NODE_MISSING, command);
        assert.equal(out.stdout, '', command);
    }
});

test('a checkout without the hook scripts lets every hook command pass silently', (t) => {
    const bin = binDir(t, { git: which('git') });
    for (const command of everyHookCommand()) {
        const out = run(command, checkout(t), bin);
        assert.equal(out.status, 0, command);
        assert.equal(out.stderr, '', command);
    }
});

test('with node every hook command runs its script with the payload, and a blocking exit code reaches the host', (t) => {
    const body = "let input = ''; process.stdin.on('data', (chunk) => { input += chunk; });\n"
        + "process.stdin.on('end', () => { console.error(input); process.exit(2); });\n";
    const bin = binDir(t, { git: which('git'), node: process.execPath });
    for (const command of everyHookCommand()) {
        const out = run(command, checkout(t, body), bin);
        assert.equal(out.status, 2, command);
        assert.equal(out.stderr.trim(), '{}', command);
    }
});

test('Copilot agentStop executes both shared gates with native stop payload', (t) => {
    const root = checkout(t);
    const scripts = path.join(root, '.claude/skills/da.loop/scripts');
    fs.mkdirSync(scripts, { recursive: true });
    for (const name of HOOK_SCRIPTS) fs.copyFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), name), path.join(scripts, name));
    const logs = path.join(root, '.claude/goal-runs');
    fs.mkdirSync(logs, { recursive: true });
    const log = path.join(logs, 'sample.md');
    fs.writeFileSync(log, '# sample start: 2026-12-04T10:00Z status: waiting-user step: 4\n');
    const hooks = JSON.parse(read('.github/hooks/da-loop.json')).hooks.agentStop;
    assert.equal(hooks.length, 2);
    const invoke = (hook) => spawnSync('/bin/sh', ['-c', hook.bash], {
        cwd: root, input: JSON.stringify({ cwd: root, sessionId: 'fixture', stop_hook_active: false }), encoding: 'utf8',
    });
    const g1 = invoke(hooks[0]);
    assert.equal(g1.status, 0, g1.stderr);
    assert.equal(JSON.parse(g1.stdout).decision, 'block');
    fs.appendFileSync(log, '## Review\nG1-spec-review: PASS /fixture/report.md\n');
    assert.equal(invoke(hooks[0]).stdout, '');
    fs.writeFileSync(log, '# sample start: 2026-12-04T10:00Z status: running step: 5\n');
    const close = invoke(hooks[1]);
    assert.equal(close.status, 0, close.stderr);
    assert.equal(JSON.parse(close.stdout).decision, 'block');
    fs.writeFileSync(log, '# sample start: 2026-12-04T10:00Z status: waiting-user step: 4\n');
    assert.equal(invoke(hooks[1]).stdout, '');
});

test('configured native path guard routes delegated roles without restricting root calls', (t) => {
    const project = checkout(t);
    const file = '.claude/hooks/path-guard.py';
    fs.mkdirSync(path.join(project, path.dirname(file)), { recursive: true });
    fs.copyFileSync(path.join(root, file), path.join(project, file));
    const codex = jsonCommands('.codex/hooks.json', 'command').find((cmd) => cmd.includes(file));
    const copilot = jsonCommands('.github/hooks/da-loop.json', 'bash').find((cmd) => cmd.includes(file));
    assert.ok(codex && copilot);
    for (const [command, payload, extract] of [
        [codex, { tool_name: 'Bash', tool_input: { command: 'touch marker' }, agent_type: 'da-python-reviewer' },
            (out) => out.hookSpecificOutput.permissionDecision],
        [copilot, { toolName: 'bash', toolArgs: { command: 'touch marker' }, agentType: 'da-python-reviewer' },
            (out) => out.permissionDecision],
    ]) {
        const invoke = () => spawnSync('/bin/sh', ['-c', command], {
            cwd: project, input: JSON.stringify(payload), encoding: 'utf8',
        });
        const denied = invoke();
        assert.equal(denied.status, 0, denied.stderr);
        assert.equal(extract(JSON.parse(denied.stdout)), 'deny');
        delete payload.agent_type;
        delete payload.agentType;
        const allowed = invoke();
        assert.equal(allowed.status, 0, allowed.stderr);
        assert.equal(allowed.stdout, '');
    }
});
