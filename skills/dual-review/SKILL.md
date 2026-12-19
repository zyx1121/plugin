---
name: dual-review
description: "Review changes with two models (the zyx reviewer agent and Codex) and sort findings into four buckets: the method of the nightly review of everything merged, not a merge gate. Use when Loki asks for a review, or to run or change the nightly pass. Triggers on 'dual review', 'review this', '審一下', '雙模型審', 'codex review', 'adversarial review', 'nightly review', '夜間審查'. NOT a step before merging: changes merge on green CI plus one real run."
---

# dual-review

Two models review the same change: Claude and Codex. Findings that both
raise are the strongest signal. The name stays `dual-review`.
The lead sorts every finding into one of four buckets.

No review blocks a merge (ADR-0029, Loki 2026-12-10). By day a change
merges on green CI plus one real run. At night one pass reviews everything
merged since the last pass, high-risk areas first and hardest: auth,
permissions and secrets; migrations, deletes and save paths; the lab door;
money; email; writes to third-party systems; DNS, certificates and platform
moves. Act-on findings become issues. Telling Loki before an action that
cannot be undone or that acts outside (delete data, destroy, send mail, pay)
is confirmation, not review, and stays.

Sections 1 to 5 are the on-demand review, when Loki asks for one. It needs
the Agent tool. Section 6 is the nightly pass, which runs the same method
without a person.

## 1. Scope and intent

1. Commit the change on a branch and push it. Codex reviews the
   pushed commit on the sandbox, so local work is invisible to them.
2. Make a private directory for this review (`D=$(mktemp -d)`) and write
   the intent in one paragraph to `$D/intent.md`: what the change must do,
   and the risk that made it high-risk. Every reviewer gets this paragraph.
3. Note the CI state. Checks that are already green are not rerun.

## 2. Run both reviewers in one message

Send the two calls in the same response so they run in parallel.

Codex, as its own Bash call with `run_in_background: true`,
from the repo root. `$SKILL_DIR` is this skill's base directory, shown when
the skill loads; stop if `review.sh` is not there.

```bash
R="$SKILL_DIR/scripts/review.sh"  # D is the review dir from step 1
bash "$R" codex --intent "$D/intent.md" --base main > "$D/codex.json"
```

- The run makes a fresh clone of the pushed commit on the sandbox under
  `~/p/<org>/<repo>/review-<branch>-<hash>/<model>/`. The hash includes the
  name of `$D`, so keep the same `$D` for round 2 and use a new one for a
  separate review of the same branch (or pass `--review-id`). `claim --reap` deletes
  it after 24 hours idle.
- The reviewer runs in a bwrap jail: it sees the checkout and its own
  sign-in, nothing else in the home directory. Inside it may run commands and
  tests and edit files to prove an exploit. Nothing is pushed back.
  Its writable trees are size-capped tmpfs (checkout 2 GiB), so a runaway test
  cannot fill the sandbox disk.
- Codex runs `codex exec`. Add `--effort xhigh` for the riskiest changes.
- Gemini is off as a reviewer (Loki, 2026-12-09). `review.sh gemini` still
  works for a one-off second opinion, but it is not a leg of this review.
- The jail has no network of its own. Model traffic goes through a loopback
  relay to an allowlist proxy outside (`scripts/allowed-hosts.txt`), so the
  reviewer cannot reach sandbox loopback services or other hosts.
- It returns one JSON object that follows `scripts/finding.schema.json`:
  a verdict and findings with severity, status, file, line, failure and fix,
  plus `model`, `sha` and `round`.
- Use `--base <branch>` when the branch is not cut from `main`. The base
  must be a branch on origin, not a tag.
- If the Codex leg fails, the script says why. A host the allowlist blocks
  shows in the proxy deny log (`proxy.log` in the `<model>.state`
  directory of the review). Continue with the reviewer alone and say so
  in the report.
- `review.sh preflight codex` checks, without reviewing, that the leg can
  start on the sandbox: bun, the proxy, the jail, the CLI and its sign-in.

Claude, through the Agent tool:

- `subagent_type: zyx:reviewer`, with the same intent paragraph, the
  acceptance criteria, the risk level, the round number and the CI state.
- State where to run tests (the sandbox by default) in the prompt.
- If the repo has a verify skill (`.claude/skills/verify/SKILL.md`), point
  the reviewer at it so it drives the real app the same way.

## 3. Sort the findings

List the Codex findings sorted by file and line:

```bash
jq -s -r --arg sha "$(git rev-parse HEAD)" '
  if all(.[]; .sha == $sha) then . else error("report from another commit") end
  | [.[] | .model as $m | .findings[] | . + {model: $m}] | sort_by(.file, .line)[]
  | "\(.file):\(.line)  \(.model)  \(.severity)  \(.status)  \(.title)"' "$D/codex.json"
```

Add the reviewer's findings by hand next to them. Merge findings that
describe the same problem and mark which models raised each. Then put each one in exactly one
bucket:

| Bucket | What goes in | Effect |
|---|---|---|
| Act on | Security hole, data loss or corruption, wrong external side effect, broken existing feature, crash on a common path | Must be fixed: before round 2 on demand, as an issue at night |
| Consider | Real, but the cost of fixing now may outweigh it | Ask Loki only if it changes a business rule; else open an issue |
| Noted | Valid but not actionable now | One line in the report |
| Dismissed | Wrong, a nitpick, or missing context | One line with the reason |

Rules for sorting:

- A finding both models raised goes to Act on unless the lead can show it
  is wrong. Write that proof in Dismissed.
- A finding from one model only needs the lead to reproduce it or trace the
  code path before it goes to Act on.
- Wording, formatting, lint and style never go to Act on. CI owns lint.
- The reviewer's `blocking` items are candidates for Act on, not automatic
  ones. Its `issues` start in Consider or Noted.

## 4. Round 2

- Fix every Act on item, commit, then resume the same `zyx:reviewer` with the
  list. It confirms each fix and checks that the fix broke nothing else.
- Push the fixes, then run Codex again with `--round 2`. It
  resumes its round 1 conversation, so it checks its own findings against
  the new HEAD and marks each `fixed` or `still_open`.
- A new finding in round 2 blocks only for a security hole or data loss. The
  rest become issues. There is no round 3.

## 5. Report

```
intent:     one paragraph
reviewers:  reviewer (Claude) N, Codex N findings
act on:     [item, raised by, where, status after fix]
consider:   [item, raised by, trade-off, issue link]
noted:      [one line each]
dismissed:  [item, reason]
agreement:  where the models agreed or split, and what that says
```

On demand, fix the Act on items before or after the merge, as Loki asked.
An on-demand review has at most two rounds.

## 6. The nightly pass

`scripts/nightly.sh` runs on kilo from the user timer `nightly-review.timer`
at 04:00 Taiwan time. Install or update it with `scripts/nightly-install.sh`,
which copies the scripts to `~/.local/share/nightly-review`.

- Input: every repo in zyx-tw, zyx1121 and NYCU-WinLab with a push since the
  last pass (NYCU-WinLab only where Loki or Kilo pushed). A cursor per repo in
  `~/.local/state/nightly-review/cursors/` holds the last reviewed commit, so
  a missed night is caught up and nothing is reviewed twice. Release, lock
  and changelog-only ranges are skipped.
- Order: repos by risk score (high-risk paths changed, high-risk repos),
  highest first, one at a time.
- Method: per repo, the range as one change. Codex runs on the sandbox with
  `review.sh codex --repo --from --to`; Claude runs here in a detached
  checkout, read-only (Read, Grep, Glob and git log, diff, show, blame). A
  third Claude call sorts both reports into the four buckets with the rules
  of section 3.
- Output: one issue per Act-on finding, labelled `nightly-review`, with the
  commit and a file:line link, at most 3 per repo and 12 per night. A
  security finding in a public repo is filed in the private `zyx-tw/ops`
  (`NIGHTLY_OPS_REPO`), titled with the repo. Other findings stay in their
  repo, in general terms, where the night shift fixes them. Findings over a cap stay in the run's
  `held.jsonl` on kilo and the summary points at it. The cursor moves only
  after every issue is filed. No fix PRs yet.
- Cost: the summary reports Claude spend (API equivalent) and Codex tokens (uncached input plus output).
  Caps: Claude 30 USD and Codex 3M uncached tokens a night, 6 USD of Claude a repo.
  Over a cap, the lowest-risk repos left wait for the next pass with their
  cursors unmoved.
- Preflight: before the first repo, `review.sh preflight codex`. If it
  fails, the pass reviews nothing, moves no cursor, reports the reason to
  home and exits non-zero. A Codex leg that fails on a single repo is
  counted in the summary.
- Codex quota: when a leg fails with Codex's usage limit, the pass records
  the reset time in `codex-quota-until` and runs Claude only until then. The
  summary says so once, and each range Codex missed goes to
  `codex-missed.tsv` in the state directory for one catch-up run with
  `review.sh codex --repo --from --to` after the reset.
- Report: one short summary to home through `kilo-report`, nothing when
  nothing was merged. If kilod does not take it, it waits in the spool for
  the next pass.
- Run by hand: `nightly.sh --dry-run --only <owner/repo>` reviews and writes
  `would-file.md` in the run directory, and files and moves nothing.
- Alignment: after the review, every zyx1121 and zyx-tw repo pushed since the
  last pass runs through `scripts/repo-align.ts` against the house repo
  standard (zyx1121/.github README): English About with 3 to 5 topics, the
  README template, community files (own or inherited), the alint caller,
  Release Please with the latest release equal to the version, CI green on the
  default branch, merge settings, and secret-looking strings in the reviewed
  range. Mechanical drift (alint caller, release workflow) becomes one PR per
  repo; merge settings change in place; the rest becomes one issue per repo.
  Both carry the label `repo-hygiene`. A secret hit goes only to the summary.
  Visibility, archive state and names are never changed. The summary gains
  one line: repos checked, repos with drift, links.
- Alignment by hand: `nightly.sh --dry-run --align-only` checks today's repos
  without the model review. `repo-align.ts inventory zyx1121 zyx-tw --json`
  prints every repo of both owners.
