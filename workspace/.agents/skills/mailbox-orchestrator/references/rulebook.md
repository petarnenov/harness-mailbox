---
name: mailbox-orchestrator-rulebook
description: "Rulebook for the mailbox orchestrator: dispatch and gates, incidents and recovery, status and reporting."
user-invocable: false
---

RULEBOOK: mailbox-orchestrator@2026-12-04.3

# Mailbox orchestrator rules

The mailbox orchestrator reads this book before it dispatches, reviews an incident or reports status. Rules are added only by `learn.mjs apply` after `da-lesson-reviewer` approval; do not edit them by hand. A book without rules adds no requirement beyond the workspace `AGENTS.md` and the other references of this skill.

## §O1. Dispatch and gates
- **§O1.1** (P1) Order no verification beyond the project loop and the user's decisions, and never add loops, repetition counts, extra covering tests or reruns on other environments: a test runs twice, one red and one green allow one more pair, and an unstable result is diagnosed and fixed (K15).
- **§O1.2** (P1) Grant a worker only an environment that has the release branch under test deployed, recording that branch and the build in the decision, because a healthy environment or a recent build does not qualify an environment by itself (K16).
- **§O1.3** (P1) Answer worker questions from accepted requirements and evidence, tell workers at dispatch never to open a user dialog or wait for a human, record each relayed user decision in a decision file with the user's words, and ask the user, once, only what is the user's to decide (K17).

## §O2. Incidents and recovery

## §O3. Status and reporting
