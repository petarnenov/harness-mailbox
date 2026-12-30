// Every blocking finding of a run gets one recorded lesson decision.
// Shared by the close hook, pre-flight and learn.mjs check.
const FINDING = /^\s*(?:- )?blocking-finding\s*:/;
const FINDING_LINE = /^(?:- )?blocking-finding: (F[1-9]\d*) (?:(PR) )?(\S.*)$/;
const DECISION = /^\s*(?:- )?lesson-decision\s*:/;
const DECISION_LINE = /^(?:- )?lesson-decision: (F[1-9]\d*) -> (?:(K\d{2})|none \((.+)\))\s*$/;
const PR_REVIEW = /^\s*(?:- )?pr-review\s*:/;
const PR_REVIEW_LINE = /^(?:- )?pr-review: (?:none|#\d+ blocking=(\d+)|#\d+ unavailable \((.+)\))\s*$/;
// The label must name the Pull Request; who wrote the review does not matter.
const PR_SUMMARY = new RegExp([/^\s*(?:- )?(?:the )?(?:automated )?(?:PR|Pull Request)\b/,
    /^\s*(?:- )?[\w@.-]+ (?:PR|Pull Request) review\b/,
    /^[^:]*\breview (?:of|on|for) (?:the )?(?:PR|Pull Request)\b/].map(({ source }) => source).join('|'), 'i');
const REPORTED_COUNTS = [/\bBLOCKING=(\d+)/gi, /(?<![\w#.])(\d+) blocking(?= (?:findings?|and)\b|\s*(?:[,;.:()]|$))/gi,
    /\bblocking (\d+)(?=\s*(?:[,;.):]|$))/gi];
const BLOCK_VERDICT = /(?:: |\bVERDICT=)BLOCK\b/;
const LESSON_ROW = /^\|\s*(K\d{2})\s*\|/;
const PLACEHOLDER = /^(?:none|n\/a|todo|tbd|unknown|pending|placeholder|not reusable|no lesson|one-off)\b[\s.!]*$/i;
const REASON_MIN = 15;

function linesUnder(lines, heading) {
    const collected = [];
    let inside = false;
    for (const line of lines) {
        if (/^#{1,2}\s/.test(line)) {
            inside = line.trimEnd() === heading;
        } else if (inside) {
            collected.push(line);
        }
    }
    return collected;
}

const concrete = (reason) => reason.trim().length >= REASON_MIN && !PLACEHOLDER.test(reason.trim());
const duplicates = (ids) => [...new Set(ids.filter((id, index) => ids.indexOf(id) !== index))];
const lessonIds = (ledger) => new Set(linesUnder(ledger.split(/\r?\n/), '## Lessons')
    .map((line) => line.match(LESSON_ROW)?.[1]).filter(Boolean));

function parseFindings(review) {
    const claims = review.filter((line) => FINDING.test(line));
    const findings = claims.map((line) => line.match(FINDING_LINE)).filter(Boolean)
        .map(([, id, source]) => ({ id, fromPr: source === 'PR' }));
    return { findings, malformed: claims.length - findings.length };
}

function parseDecisions(retro) {
    const claims = retro.filter((line) => DECISION.test(line));
    const decisions = claims.map((line) => line.match(DECISION_LINE)).filter(Boolean)
        .map(([, id, lesson, reason]) => ({ id, lesson, reason }));
    return { decisions, malformed: claims.length - decisions.length };
}

// A review line may repeat an earlier round, so only its own count is
// certain: the run has at least as many findings as the largest one.
function reportedBlocking(line) {
    const counts = REPORTED_COUNTS.flatMap((pattern) => [...line.matchAll(pattern)].map((match) => Number(match[1])));
    return counts.length ? Math.max(...counts) : Number(BLOCK_VERDICT.test(line));
}

const largestReport = (review) => Math.max(0, ...review
    .filter((line) => !FINDING.test(line) && !PR_REVIEW.test(line)).map(reportedBlocking));

function findingGaps({ findings, malformed }, review) {
    const gaps = [];
    if (malformed) {
        gaps.push(`${malformed} malformed \`blocking-finding:\` line(s); expected \`blocking-finding: F1 <text>\` (step 7)`);
    }
    duplicates(findings.map(({ id }) => id)).forEach((id) => gaps.push(`finding ${id} is listed twice (step 7)`));
    const reported = largestReport(review.filter((line) => !PR_SUMMARY.test(line)));
    const listed = findings.filter(({ fromPr }) => !fromPr).length;
    if (listed < reported) {
        gaps.push(`\`## Review\` reports ${reported} blocking finding(s) but lists ${listed} \`blocking-finding:\` line(s) (step 7)`);
    }
    return gaps;
}

function decisionGaps({ decisions, malformed }, findings, lessons) {
    const gaps = [];
    if (malformed) {
        gaps.push(`${malformed} malformed \`lesson-decision:\` line(s); expected \`F1 -> K01\` or \`F1 -> none (<reason>)\` (step 10.2)`);
    }
    const found = new Set(findings.map(({ id }) => id));
    const decided = decisions.map(({ id }) => id);
    [...found].filter((id) => !decided.includes(id))
        .forEach((id) => gaps.push(`blocking finding ${id} has no \`lesson-decision:\` line in \`## Retro\` (step 10.2)`));
    duplicates(decided).forEach((id) => gaps.push(`finding ${id} has more than one lesson decision (step 10.2)`));
    for (const { id, lesson, reason } of decisions) {
        if (!found.has(id)) {
            gaps.push(`lesson decision ${id} names no listed blocking finding (step 10.2)`);
        }
        if (lesson && !lessons.has(lesson)) {
            gaps.push(`lesson decision ${id} names ${lesson}, which has no row under \`## Lessons\` (step 10.2)`);
        }
        if (!lesson && !concrete(reason)) {
            gaps.push(`lesson decision ${id} gives no concrete reason for \`none\` (step 10.2)`);
        }
    }
    return gaps;
}

// A review of a Pull Request arrives after it is opened.
function prReviewGaps(review, findings) {
    const claims = review.filter((line) => PR_REVIEW.test(line));
    if (claims.length !== 1) {
        return [`expected exactly one \`pr-review:\` line under \`## Review\`, found ${claims.length} (step 10.1)`];
    }
    const match = claims[0].match(PR_REVIEW_LINE);
    if (!match || (match[2] !== undefined && !concrete(match[2]))) {
        return ['malformed `pr-review:` line; expected `none`, `#1 blocking=0` or `#1 unavailable (<reason>)` (step 10.1)'];
    }
    const listed = findings.filter(({ fromPr }) => fromPr).length;
    const reported = Number(match[1] ?? 0);
    return listed === reported ? []
        : [`\`pr-review:\` reports ${reported} blocking finding(s) but ${listed} \`blocking-finding: F.. PR\` line(s) exist (step 10.1)`];
}

// Lines come from visibleLines(), so fenced examples do not count.
export function lessonDecisionGaps(lines, ledger) {
    const review = linesUnder(lines, '## Review');
    const parsed = parseFindings(review);
    return [
        ...findingGaps(parsed, review),
        ...prReviewGaps(review, parsed.findings),
        ...decisionGaps(parseDecisions(linesUnder(lines, '## Retro')), parsed.findings, lessonIds(ledger)),
    ];
}

// Logs older than the finding lines count what their reviews reported.
export function lessonDecisionCounts(lines) {
    const review = linesUnder(lines, '## Review');
    const { findings } = parseFindings(review);
    const { decisions } = parseDecisions(linesUnder(lines, '## Retro'));
    return {
        blocking: findings.length || largestReport(review),
        decided: decisions.length,
        filed: decisions.filter(({ lesson }) => lesson).length,
    };
}
