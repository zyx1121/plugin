# ADR-0029: Review every change at night, not before merge

- Status: accepted
- Date: 2026-12-10
- Supersedes: the review gate in ADR-0015

## Context

ADR-0015 made a two-model review the merge gate for high-risk changes. On
2026-12-10 Loki stopped it: "不要過審了，review 都先關掉，太麻煩了，以後都改成晚上
review 所有變更". The trigger was a Mac runner change of one constant that had
to wait for a review before it could merge.

## Decision

- No review blocks a merge. Every change merges on green CI plus one real run.
- One pass a night reviews everything merged to the default branch of the
  active repos since the last pass, with the `dual-review` method: Claude and
  Codex, then the four buckets. The ADR-0015 list of high-risk areas becomes
  the order: those paths are read first and hardest.
- Act-on findings become issues labelled `nightly-review`. The pass runs on
  kilo from a user timer (`scripts/nightly.sh`), with a per-night cost cap.
- Telling Loki before an action that cannot be undone or that acts outside
  (delete data, destroy, send mail, pay, a production reset) is confirmation,
  not review, and does not change.

## Consequences

- A high-risk bug can be live for up to a day before the pass sees it.
- Findings arrive as issues the next morning instead of blocking a PR.
- The on-demand review stays for when Loki asks for one, at most two rounds.
