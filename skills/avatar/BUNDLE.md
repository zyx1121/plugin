# Avatar bundle v1

The format an avatar is stored and shipped in. The `avatar_*` tools write it, `avatar_check` validates it, and an app only reads it. Agreed with the Kilo app on 2026-12-10; kilod validates against this file.

## Layout

One folder:

```text
manifest.json
idle.png  idle.mp4
working.png  working.mp4
waiting.png  waiting.mp4
sleeping.png  sleeping.mp4
preview.png      optional, ignored by apps
```

```json
{
  "v": 1,
  "name": "Kilo",
  "style": "Flat vector mascot, thick dark outlines, two flat colours plus white.",
  "background": "#F4F1EA",
  "states": {
    "idle":     { "still": "idle.png",     "loop": "idle.mp4" },
    "working":  { "still": "working.png",  "loop": "working.mp4" },
    "waiting":  { "still": "waiting.png",  "loop": "waiting.mp4" },
    "sleeping": { "still": "sleeping.png", "loop": "sleeping.mp4" }
  }
}
```

## Fields

| Field | Required | Rule |
|---|---|---|
| `v` | yes | `1` |
| `name` | yes | Display name of the character |
| `background` | yes | `#RRGGBB`. The app fills this colour, then draws the still on top. Loops have it baked in. |
| `style` | no | The art-style sentence the stills came from. Apps ignore it; the generator reuses it so new states match. |
| `states.idle.still` | yes | Everything else is optional. A missing state or loop falls back to `idle.still`. |

## Files

- **still**: square PNG, 1024 x 1024, transparent background. The character sits inside the centre circle (apps crop to a circle) and still reads as a character at 48 pt.
- **loop**: square MP4, H.264, no audio, 512 x 512, 2 to 4 seconds, at most 1 MB. Frame 0 equals the still composited on `background`, and the last frame flows back into frame 0.
- **names**: `[a-z0-9-]+` plus `.png` or `.mp4`.
- **total**: at most 8 MB.

## States

| State | Meaning |
|---|---|
| `idle` | Nothing to do |
| `working` | Working, in the foreground or the background |
| `waiting` | Waiting for the owner |
| `sleeping` | Idle for a long time |

## Install

An app that installs bundles listens on a Unix socket and accepts one JSON line: `{"avatar_set": "<absolute folder path>"}`. It validates, copies the folder into its own storage and replies `{"ok": true, "id": "<sha>"}` or `{"ok": false, "error": "..."}`. kilod listens at `/run/kilo/kilo.sock` and returns the current manifest for `{"avatar": true}`.
