---
name: avatar
description: "Make a character avatar for an agent or app from a sentence or a reference image: candidates, the owner's pick, state stills (idle, working, waiting, sleeping), seamless loops and an installable bundle. Use when someone wants a mascot or a status avatar. Triggers on '做頭像', '角色頭像', '做個角色', '頭像動畫', 'avatar', 'make me an avatar', 'character avatar', 'mascot', 'status avatar'. NOT a photoreal picture; that's photo-realism. NOT a 3D model or an icon set."
---

# Avatar

An avatar is one character shown in a few named states. It lives in a bundle: a folder with a manifest, one transparent still per state and one short loop per state. The format is in [BUNDLE.md](BUNDLE.md); apps read it and never generate.

The character is decided once, by the owner, from candidates. Everything after the pick is derived from that one still, so every state keeps the same character.

## Tools

All steps run through the `utils` MCP tools. Each tool that generates returns the credits it spent.

| Step | Tool | Spends |
|---|---|---|
| Candidates | `avatar_candidates` | 1 image per candidate |
| State stills | `avatar_states` | 1 image per derived state, 1 cutout per state |
| Loops | `avatar_loop` | 1 short video per state |
| Check | `avatar_check` | nothing |
| Install | `avatar_publish` | nothing |

Price check before spending, without spending: `higgsfield generate cost <model> ...`. On 2026-12-10 a full avatar (4 candidates, 4 states, 4 loops) cost about 30 credits. Prices move, so check again.

## Steps

1. **Brief.** Write who the character is in one sentence, and one style sentence. Take both from what the owner said or showed. A reference image goes in as `ref`.
2. **Candidates.** Call `avatar_candidates` with 4 candidates. Read `sheet.png` yourself and regenerate any candidate that fails the still checks below.
3. **Pick.** Show the owner the sheet: each candidate large and as a 48 pt circle, numbered. The owner picks one. Stop here until they do.
4. **States.** Call `avatar_states` with the picked still, the same style sentence, a name and a background colour that suits the character. Read `preview.png` and the returned check.
5. **Loops.** Call `avatar_loop` once per state. Read each returned check.
6. **Check.** Call `avatar_check` on the bundle. Zero issues means done.
7. **Install.** Call `avatar_publish` with the app's socket. With no app, the bundle folder is the deliverable.

Redo only the failing state: `avatar_states` takes `only`, and `avatar_loop` takes one state.

## Quality checks

Stills:

1. **Reads at 48 pt.** In the 48 px circle you still see a face and its expression. Fine detail does not count.
2. **Inside the circle.** Nothing that matters touches the corners.
3. **Transparent background.** `avatar_check` fails a still without alpha.
4. **Same character.** Colours, outline, proportions and accessories match idle in every state. Only expression and pose change. `avatar_check` flags a character that moved or resized more than 8% against idle; drift in colour or features you judge by eye on `preview.png`.
5. **States are told apart at 48 pt.** Sleeping, waiting and working each look different from idle in the small circle.

Loops:

1. **Seam.** `seam` (last frame against first) and `still_vs_first` stay under the limits `avatar_check` reports. The tool already pins frame 0 to the still and eases the tail back.
2. **Small motion.** Breathing, blinking, a nod. The character never leaves its place or changes shape.
3. **Flat background.** No new objects, no camera move.

When a generated image or loop fails a check, regenerate it. Do not patch it by hand.

## Ask the owner

Only the pick in step 3. Choose the style sentence, the background colour, the poses and the motion yourself, then show the result. When the owner corrects a pose or a motion, pass it as `pose` or `motion`, not as a new rule here.
