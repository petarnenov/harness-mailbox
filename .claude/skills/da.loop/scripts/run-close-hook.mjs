#!/usr/bin/env node
// da.loop hook: a run never ends before its closing steps — step 9 report and step 10 retro and ledger — are done.
//
// Hosts: Claude Code (`.claude/settings.json` and skill frontmatter) and Codex (`.codex/hooks.json`) call it on Stop, Copilot CLI
// (`.github/hooks/da-loop.json`) on agentStop. Pre-flight reports the same gaps through `closingGaps()`.
// - The run is the run log under `.claude/goal-runs/` modified last, and only when modified within
//   RECENT_MS, so a session that is not driving a run is never gated by an old log.
// - `status: running` ends no turn: continue the run, or set `waiting-user`, `escalated`, `stopped` or `done`.
// - `status: done|escalated|stopped` ends no turn until `closingGaps()` is empty; in a repository that tracks ADRs,
//   a run that used the code writer also needs a final `ADR-review: PASS` line, and the checkout must be clean:
//   `git status --porcelain=v1 -uall` prints nothing (everything the run changed is committed).
// - `status: waiting-user` (a pending question or gate) passes.
// Blocks are capped at MAX_STOP_BLOCKS per run log, counted in a `<log>.closehook` side file, so a run that
// cannot be closed never traps the session. A host may run two registrations of this hook for one stop; calls within
// SAME_STOP_MS of the last counted block repeat that block without counting it. Node >= 18, no dependencies.
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { adrDirs } from './adr-gate-hook.mjs';
import { lessonDecisionGaps } from './lesson-decisions.mjs';

const MAX_STOP_BLOCKS = 3;
const SAME_STOP_MS = 5 * 1000;
const RECENT_MS = 2 * 60 * 60 * 1000;
const FINAL_STATUSES = new Set(['done', 'escalated', 'stopped']);
const STATUS = /\bstatus: ([a-z-]+)/;
const LESSONS_EVIDENCE = /\bLESSONS=(?:OK|FAIL)\b/;
const LOOP_VERSION = /\bloop: da\.loop@(\d{4}-\d{2}-\d{2})\.(\d+)/;
const G2_GATE_FROM = { date: '2026-12-03', minor: 1 };
const LESSON_DECISIONS_FROM = { date: '2026-12-29', minor: 1 };
const G2_GATE_LINE = /^\s*-?\s*G2: (?:approved|authorized)\b/m;
const OPEN_TASK = /^- \[ \] T\d+\b/m;
const ADR_VERDICT = /^ADR-review: (PASS|BLOCK)\b/gm;
const CODE_WRITER = 'da-python-writer';
const LISTED_DIRTY_PATHS = 5;

// Ignore documentation examples without joining the lines on either side of them.
// In particular an approval must still occupy three consecutive lines.
export function visibleLines(text) {
    let fence = null;
    let comment = false;
    return text.split(/\r?\n/).map(line => {
        const delimiter = line.match(/^\s*(`{3,}|~{3,})(.*)$/);
        if (fence) {
            if (delimiter && delimiter[1][0] === fence[0] && delimiter[1].length >= fence.length
                && !delimiter[2].trim()) fence = null;
            return '';
        }
        if (!comment && delimiter) {
            fence = delimiter[1];
            return '';
        }
        // A closing delimiter can be followed by another opening on the same line.
        let cursor = 0;
        const hidden = comment || line.includes('<!--');
        while (cursor < line.length) {
            const token = comment ? '-->' : '<!--';
            const index = line.indexOf(token, cursor);
            if (index < 0) break;
            comment = !comment;
            cursor = index + token.length;
        }
        return hidden ? '' : line;
    });
}

// Stop, preflight and learning must agree about which marker the author recorded.
export function lessonSections(lines) {
    const evidence = [];
    const retro = [];
    const markers = [];
    let evidenceSections = 0;
    let retroSections = 0;
    let section = null;
    let markerSection = null;
    for (const line of lines) {
        if (/^#{1,2}\s/.test(line)) {
            section = line.trimEnd();
            if (section === '## Evidence') evidenceSections++;
            if (section === '## Retro') retroSections++;
        } else if (section === '## Evidence') {
            evidence.push(line);
        } else if (section === '## Retro' && line.trim()) {
            retro.push(line);
        }
        if (/^\s*recurred\s*:/.test(line)) {
            markerSection = section;
            markers.push(line.match(/^recurred: (none|K\d{2}(?:,\s*K\d{2})*)\s*$/)?.[1] ?? null);
        }
    }
    const inRetro = retroSections === 1 && markerSection === '## Retro';
    return {
        evidence: evidenceSections === 1 ? evidence : [],
        retro,
        markers: markers.length,
        // The validator also reads sectionless historical logs. Closing still requires a Retro.
        recurred: markers.length === 1 && (section === null || inRetro) ? markers[0] : null,
    };
}

// Lines under `## <name>` up to the next `## ` heading; null when the heading is missing.
function sectionLines(text, name) {
    const lines = text.split('\n');
    const start = lines.findIndex((line) => line.trim() === `## ${name}`);
    if (start === -1) {
        return null;
    }
    const end = lines.findIndex((line, index) => index > start && line.startsWith('## '));
    return lines.slice(start + 1, end === -1 ? lines.length : end).filter((line) => line.trim() !== '');
}

const runsSection = (ledger) => (sectionLines(ledger, 'Runs') ?? []).join('\n');

const NAME_CHAR = '[\\p{L}\\p{N}_.-]';

/** True when the whole run-log name appears in the text; a period before whitespace or the end is punctuation. */
export const mentionsLogName = (text, logName) => {
    const escaped = logName.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    return new RegExp(`(?<!${NAME_CHAR})${escaped}(?![\\p{L}\\p{N}_-])(?!\\.${NAME_CHAR})`, 'u').test(text);
};

/**
 * Whether the closing contract needs a final ADR review: the repository tracks ADRs and the run used a code writer.
 * @param {string} root checkout root
 * @param {string} text run log content
 */
export function requiresAdrReview(root, text) {
    return (sectionLines(text, 'Delegations') ?? []).join('\n').includes(CODE_WRITER) && adrDirs(root).length > 0;
}

// Numeric compare on the date, then on the minor.
function loopVersionAtLeast(header, from) {
    const match = header.match(LOOP_VERSION);
    if (!match) {
        return false;
    }
    const [, date, minor] = match;
    return date !== from.date ? date > from.date : Number(minor) >= from.minor;
}

// Presence check only: it proves a G2 line was written, not that the user's approval was real.
const needsG2Line = (header, status) => status === 'done' && /\btier: HIGH\b/.test(header)
    && loopVersionAtLeast(header, G2_GATE_FROM);

// Older logs carry no machine-readable findings and are not judged.
export const needsLessonDecisions = (header) => loopVersionAtLeast(header, LESSON_DECISIONS_FROM);

const lastAdrVerdict = (text) => [...text.matchAll(ADR_VERDICT)].map((match) => match[1]).pop();

/**
 * The closing steps a finished run log still misses; empty when the run is closed or not finished.
 * @param {string} logName file name of the run log, as the `## Runs` row of `lessons.md` cites it
 * @param {string} text run log content
 * @param {string} ledger `lessons.md` content
 * @param {{adrRequired?: boolean, dirtyPaths?: string[]}} [options] adrRequired: the run must end with
 *   `ADR-review: PASS`; dirtyPaths: paths `git status` reports in the checkout, which a closed run must not leave
 * @returns {string[]}
 */
export function closingGaps(logName, text, ledger, { adrRequired = false, dirtyPaths = [] } = {}) {
    const header = text.split('\n', 1)[0];
    const status = (header.match(STATUS) || [])[1];
    if (!FINAL_STATUSES.has(status)) {
        return [];
    }
    const gaps = [];
    if (!/\bstep: 10\b/.test(header)) {
        gaps.push('header is not at `step: 10`');
    }
    if (!(sectionLines(text, 'Report') ?? []).length) {
        gaps.push('`## Report` is missing or empty (step 9)');
    }
    const visible = visibleLines(text).slice(1);
    const { retro, markers, recurred } = lessonSections(visible);
    if (!retro.some((line) => !/^\s*(?:recurred:|(?:- )?lesson-decision:)/.test(line))) {
        gaps.push('`## Retro` has no retro text (step 10.1)');
    }
    if (markers !== 1) {
        gaps.push(`expected exactly one \`recurred: none|K..\` line, found ${markers} (step 10.1)`);
    } else if (recurred === null) {
        gaps.push('expected a valid `recurred:` line in a single `## Retro` section (step 10.1)');
    }
    if (needsLessonDecisions(header)) {
        gaps.push(...lessonDecisionGaps(visible, ledger));
    }
    if (!mentionsLogName(runsSection(ledger), logName)) {
        gaps.push('no row under `## Runs` in lessons.md (step 10.2)');
    }
    if (!LESSONS_EVIDENCE.test((sectionLines(text, 'Evidence') ?? []).join('\n'))) {
        gaps.push('no `LESSONS=OK|FAIL` line under `## Evidence` (step 10.5)');
    }
    if (adrRequired && lastAdrVerdict(text) !== 'PASS') {
        gaps.push('the last `ADR-review:` line is not `PASS` (code writer used in a repository with ADRs)');
    }
    if (needsG2Line(header, status) && !G2_GATE_LINE.test((sectionLines(text, 'Gates') ?? []).join('\n'))) {
        gaps.push('`tier: HIGH` run without a `G2: approved|authorized` line under `## Gates` (step 9)');
    }
    if (status === 'done' && OPEN_TASK.test((sectionLines(text, 'Tasks') ?? []).join('\n'))) {
        gaps.push('`status: done` with an unticked task (step 9)');
    }
    if (dirtyPaths.length) {
        gaps.push(`working tree is not clean (${describePaths(dirtyPaths)}): commit everything the run changed (step 10.8)`);
    }
    return gaps;
}

function describePaths(paths) {
    const listed = paths.slice(0, LISTED_DIRTY_PATHS);
    const rest = paths.length - listed.length;
    return `${paths.length} paths: ${listed.join(', ')}${rest ? `, +${rest} more` : ''}`;
}

/**
 * Why the turn must not end yet, or null when it may.
 * @param {string} logPath absolute run log path (used in the message)
 * @param {string} text run log content
 * @param {string} ledger `lessons.md` content
 * @param {{adrRequired?: boolean, dirtyPaths?: string[]}} [options] passed to closingGaps
 * @returns {string|null}
 */
export function stopReason(logPath, text, ledger, options = {}) {
    const status = (text.split('\n', 1)[0].match(STATUS) || [])[1];
    if (status === 'running') {
        return `da.loop close hook: ${logPath} is still \`status: running\`. Continue the run; if it now waits for `
            + 'the user set `status: waiting-user`; if it is finished, blocked or stopped set `done`, `escalated` '
            + 'or `stopped` and complete steps 9 and 10 (report and retro) before ending the turn.';
    }
    const gaps = closingGaps(path.basename(logPath), text, ledger, options);
    if (!gaps.length) {
        return null;
    }
    return `da.loop close hook: ${logPath} is \`status: ${status}\` but its closing steps are incomplete: `
        + gaps.join('; ') + '. Finish steps 9 and 10 of SKILL.md now (an escalated or stopped run also gets its '
        + 'report and retro), then end the turn.';
}

function repoRoot(cwd) {
    const project = process.env.CLAUDE_PROJECT_DIR || cwd || process.cwd();
    const top = spawnSync('git', ['-C', project, 'rev-parse', '--show-toplevel'], { encoding: 'utf8' });
    return top.status === 0 ? top.stdout.trim() : project;
}

// Paths `git status` reports as changed or untracked; empty when git cannot tell.
function dirtyPaths(root) {
    const status = spawnSync('git', ['-C', root, 'status', '--porcelain=v1', '-uall'], { encoding: 'utf8' });
    return status.status === 0 ? status.stdout.split('\n').filter(Boolean).map((line) => line.slice(3)) : [];
}

// The run log this session is most likely driving: the one modified last, if modified recently.
function currentRunLog(root, now) {
    const dir = path.join(root, '.claude/goal-runs');
    if (!fs.existsSync(dir)) {
        return null;
    }
    const newest = fs.readdirSync(dir)
        .filter((name) => name.endsWith('.md'))
        .map((name) => path.join(dir, name))
        .map((log) => ({ log, mtime: fs.statSync(log).mtimeMs }))
        .sort((a, b) => b.mtime - a.mtime)[0];
    return newest && now - newest.mtime <= RECENT_MS ? newest.log : null;
}

// True while this run log has blocks left; counts the block it grants.
function answersCountedStop(counter) {
    return fs.existsSync(counter) && Math.abs(Date.now() - fs.statSync(counter).mtimeMs) < SAME_STOP_MS;
}

function takeStopBlock(log) {
    const counter = log + '.closehook';
    if (answersCountedStop(counter)) {
        return true;
    }
    const used = fs.existsSync(counter) ? Number(fs.readFileSync(counter, 'utf8')) || 0 : 0;
    if (used >= MAX_STOP_BLOCKS) {
        return false;
    }
    fs.writeFileSync(counter, String(used + 1));
    return true;
}

function main() {
    const raw = JSON.parse(fs.readFileSync(0, 'utf8') || '{}');
    if ((raw.hook_event_name ?? 'Stop') !== 'Stop') {
        return;
    }
    const root = repoRoot(raw.cwd);
    const log = currentRunLog(root, Date.now());
    if (!log) {
        return;
    }
    const ledgerFile = path.join(root, '.claude/skills/da.loop/lessons.md');
    const ledger = fs.existsSync(ledgerFile) ? fs.readFileSync(ledgerFile, 'utf8') : '';
    const text = fs.readFileSync(log, 'utf8');
    const reason = stopReason(log, text, ledger, { adrRequired: requiresAdrReview(root, text), dirtyPaths: dirtyPaths(root) });
    if (reason && takeStopBlock(log)) {
        console.log(JSON.stringify({ decision: 'block', reason }));
    }
}

if (process.argv[1] && fs.realpathSync(process.argv[1]) === fs.realpathSync(fileURLToPath(import.meta.url))) {
    main();
}
