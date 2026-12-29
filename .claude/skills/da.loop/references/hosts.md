# da.loop host wiring

The workflow in `SKILL.md` is shared across supported hosts. This file records repository-owned paths and wiring; host CLI behavior and available integrations may vary by installation, so verify them in the current host before relying on a hook or connector.

| | Claude Code | Codex CLI | GitHub Copilot CLI |
|---|---|---|---|
| invoke | `/da.loop <goal>` | `$da.loop <goal>` | `/da.loop <goal>` |
| canonical skills | `.claude/skills/` | `.claude/skills/` through `.agents/skills/` symlinks | `.claude/skills/` |
| repo guidance | `CLAUDE.md` and `AGENTS.md` | `AGENTS.md` | `AGENTS.md` and, if supported, `CLAUDE.md` |
| canonical agents | `.claude/agents/*.md` | `.claude/agents/*.md`, rendered into `.codex/agents/` | `.claude/agents/*.md`, rendered into `.github/agents/` |
| renderer | `.claude/skills/da.loop/scripts/render-agents.mjs` | same renderer | same renderer |
| G1 hook config | `.claude/settings.json`, skill frontmatter and `.claude/skills/da.loop/scripts/g1-spec-review-hook.mjs` | `.codex/hooks.json` | `.github/hooks/da-loop.json` |
| run close hook | `.claude/settings.json` and skill frontmatter (Stop) and `.claude/skills/da.loop/scripts/run-close-hook.mjs` | `.codex/hooks.json` (Stop), trust once with `/hooks` | `.github/hooks/da-loop.json` (`agentStop`) |
| ADR gate | writer agent Stop hook (`.claude/skills/da.loop/scripts/adr-gate-hook.mjs --event writer-done`) marks the run; `.claude/settings.json` and skill PreToolUse (`Agent\|AskUserQuestion`) and Stop gate it | none (no per-agent hook); step 5 text and closing contract (`ADR-review: PASS`) | none (no per-agent hook); step 5 text and closing contract on `agentStop` |
| path guard | `.claude/hooks/path-guard.py` | role boundary in the agent prompt plus diff review | role boundary in the agent prompt plus diff review |
| run logs | `.claude/goal-runs/` | same | same |

All three hosts follow the lesson evidence format in `SKILL.md` (Durable state) and run the same
`sh .claude/skills/da.loop/scripts/da-node.sh learn.mjs validate` after preflight. The main conversation
records applicability, actual use, observed results and recurrence. No hook supplies or infers evidence.
Copilot CLI ends a turn with the `agentStop` event and accepts the same `decision: block` answer as the other hosts (GitHub
hooks reference, read 2026-12-29; not yet confirmed in a live Copilot session). The same reference says that Copilot CLI
also reads `.claude/settings.json`; if it runs both registrations, the hook counts one block for that stop.

Canonical agents are maintained in `.claude/agents/`. After changing an agent, run the repository renderer from the root and review generated adapters. Do not edit rendered adapters by hand. Preserve existing host configuration when merging hook or agent registrations.

The project package contains Jira helpers, but the availability and authentication of issue-tracker tools are host-specific. Read helper instructions before any external write; comments and estimates require their documented confirmation gates. If a required read-only integration is unavailable, record that limitation and continue with repository evidence where possible.

Claude Code runs the gate hooks from `.claude/settings.json` in every session, whether or not the skill is loaded; the identical commands in the skill frontmatter are deduplicated. Every hook command exits 1 with `da.loop hook not run: node is not on PATH` when `node` is missing, instead of passing silently.

`sh .claude/skills/da.loop/scripts/da-node.sh preflight.mjs --hooks` prints this table as a host × gate matrix from the repository files (`wired`, `missing` or `none` by design) and exits 1 when a wiring is missing.

Accepted limitation (user decision, 2026-12-03): `.claude/hooks/path-guard.py` recognises shell writes with regular expressions, and the test runners it allows for a role can run arbitrary code, so the guard does not stop a determined bypass. The compensating controls are the role boundary in the agent prompt, the main conversation's `git diff --name-only` check of each delegation and the reviewer, which treats a crossed boundary as a finding.

Do not claim a hook is active because its config file exists. Check the running host's hook/trust state. Where a hook is unavailable, the written G1 and role-boundary rules still apply.
