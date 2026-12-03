---
name: egm-docs
description: "Check and review Markdown documents with Google's Elephant-Goldfish Model (EGM, plugin egm@zyx1121): drift reports between documents and code, and fresh-agent reviews against Loki's own document standards. Use when docs, a manual, a handbook, a runbook or a wiki page may be stale or unclear. Triggers on 'egm', 'goldfish review', 'drift report', '文件跟 code 對不上', '文件過時', '檢查手冊', '審文件', '審手冊', 'review the docs'. NOT writing the document; that's project-docs. NOT reviewing a code diff; that's dual-review."
---

# egm-docs: run EGM with Loki's standards

EGM is a third-party plugin, pinned in `zyx1121/marketplace` as `egm@zyx1121`. This skill adds 2 things: how Kilo runs it, and which standard each document type uses. Do not copy EGM files into this repo.

## Run an EGM skill

Every EGM skill has `disable-model-invocation: true`. The `Skill` tool refuses them.

1. Loki can type the command, for example `/egm:egm-drift-report docs/`.
2. Kilo finds the root with `claude plugin list --json`: the `installPath` of `egm@zyx1121`.
3. Kilo reads `<root>/skills/<skill>/SKILL.md` and follows it in the main thread.
4. A headless run: `claude -p "/egm:egm-drift-report docs/"` in the repo, on the sandbox.

## Pick the job

| Job | EGM skill | Notes |
|---|---|---|
| Find where docs and code disagree | `egm-drift-report <dir>` | One agent, report only, safe to run headless. |
| Review one document for a reader | `egm-review-loop` | Fresh reviewers, then fixes. Interactive. |
| Write a new design | `egm-brainstorm`, `egm-draft`, `egm-review` | Software specs only. |

## Standards for `egm-review-loop`

Pass these as absolute paths. A name with a `/` is read as a path, so no EGM file changes.

| Document | Reviewers | Standard |
|---|---|---|
| Report, runbook, device manual | `structural`, `comprehension` | `${CLAUDE_PLUGIN_ROOT}/skills/project-docs/SKILL.md` |
| Product manual, user guide | `comprehension`, `style` | `${CLAUDE_PLUGIN_ROOT}/skills/human-voice/SKILL.md` |
| Teaching article | `comprehension` | `${CLAUDE_PLUGIN_ROOT}/skills/article/SKILL.md` |
| Feature spec, implementation plan | EGM defaults | EGM's own `resources/document_standards/` |

The standards stay in their own skills. Change a rule there, not here.

## Rules

- Use at most 2 reviewers per round. Each reviewer is a fresh subagent and costs a full read.
- Run reviews on a branch. `egm-review-loop` edits the target file after Loki approves fixes.
- Wiki pages: export with the wiki MCP `get_page` to a Markdown file first. Write fixes back with `update_page`.
- Drift findings in a repo become one issue per real gap, in English. Close false positives in the report, not in an issue.
- A report is done when each finding is fixed, filed or marked as a false positive.
