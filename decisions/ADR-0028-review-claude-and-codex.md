# ADR-0028: Review with Claude and Codex only

- Status: accepted
- Date: 2026-12-09
- Supersedes: ADR-0024

## Context

ADR-0024 added Gemini as a third leg of `dual-review`. Loki turned it off on
2026-12-09: the high-risk review runs the Claude reviewer and Codex only.

## Decision

- `dual-review` runs two legs: the `zyx:reviewer` agent and `review.sh codex`.
- `review.sh gemini` and the `gemini` agent stay for one-off questions,
  long reads and video or audio. They are not part of the review.

## Consequences

- One fewer model per review, so findings that both legs raise carry the
  signal that two or more used to.
