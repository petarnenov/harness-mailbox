// da.loop hook matrix: which gate is wired on which host, as the repository files declare it.
//
// `preflight.mjs --hooks` prints it. A cell is `wired` when every file that host needs names the gate's hook,
// `missing` when one of them does not, and `none` where the host has no hook for that gate by design
// (references/hosts.md). Wired means configured, not running: hook trust and host state are checked in the host.
import fs from 'node:fs';
import path from 'node:path';

export const HOSTS = ['claude', 'codex', 'copilot'];
const SKILL = '.claude/skills/da.loop/SKILL.md';
const SETTINGS = '.claude/settings.json';
const AGENTS = ['da-python-writer', 'da-python-test-writer', 'da-python-reviewer', 'da-lesson-reviewer'];

// gate -> host -> list of [file, text the file must contain]; null = no hook on that host by design.
export const GATES = {
    'g1-spec-review': {
        claude: [[SETTINGS, 'g1-spec-review-hook.mjs'], [SKILL, 'g1-spec-review-hook.mjs']],
        codex: [['.codex/hooks.json', 'g1-spec-review-hook.mjs']],
        copilot: [['.github/hooks/da-loop.json', 'g1-spec-review-hook.mjs']],
    },
    'run-close': {
        claude: [[SETTINGS, 'run-close-hook.mjs'], [SKILL, 'run-close-hook.mjs']],
        codex: [['.codex/hooks.json', 'run-close-hook.mjs']],
        copilot: [['.github/hooks/da-loop.json', 'run-close-hook.mjs']],
    },
    adr: {
        claude: [[SETTINGS, 'adr-gate-hook.mjs'], [SKILL, 'adr-gate-hook.mjs'],
            ['.claude/agents/da-python-writer.md', '--event writer-done']],
        codex: null,
        copilot: null,
    },
    'path-guard': {
        claude: AGENTS.map((agent) => [`.claude/agents/${agent}.md`, 'path-guard.py']),
        codex: null,
        copilot: null,
    },
};

const contains = (root, file, text) => {
    const full = path.join(root, file);
    return fs.existsSync(full) && fs.statSync(full).isFile() && fs.readFileSync(full, 'utf8').includes(text);
};

/**
 * The wiring state of every gate on every host.
 * @param {string} root checkout root
 * @returns {{gate: string, cells: Record<string, {state: 'wired'|'missing'|'none', missing: string[]}>}[]}
 */
export function hookMatrix(root) {
    return Object.entries(GATES).map(([gate, hosts]) => ({
        gate,
        cells: Object.fromEntries(HOSTS.map((host) => {
            if (hosts[host] === null) {
                return [host, { state: 'none', missing: [] }];
            }
            const missing = hosts[host].filter(([file, text]) => !contains(root, file, text)).map(([file]) => file);
            return [host, { state: missing.length ? 'missing' : 'wired', missing }];
        })),
    }));
}

/**
 * The printable report: `HOOKS=OK|MISSING`, a header and one row per gate, then the files a missing cell needs.
 * @param {ReturnType<typeof hookMatrix>} matrix
 * @returns {{ok: boolean, lines: string[]}}
 */
export function formatHookMatrix(matrix) {
    const ok = matrix.every(({ cells }) => HOSTS.every((host) => cells[host].state !== 'missing'));
    const row = (cols) => cols.map((col, index) => (index === 0 ? col.padEnd(16) : col.padEnd(9))).join('').trimEnd();
    const lines = [`HOOKS=${ok ? 'OK' : 'MISSING'}`, row(['gate', ...HOSTS])];
    for (const { gate, cells } of matrix) {
        lines.push(row([gate, ...HOSTS.map((host) => cells[host].state)]));
    }
    for (const { gate, cells } of matrix) {
        for (const host of HOSTS) {
            for (const file of cells[host].missing) {
                lines.push(`missing  ${gate} on ${host}: ${file}`);
            }
        }
    }
    return { ok, lines };
}
