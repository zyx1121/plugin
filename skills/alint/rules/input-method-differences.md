---
id: input-method-differences
engine: model
files: ["**/*.{tsx,jsx,vue,svelte,swift}"]
exclude: ["**/*.test.*", "**/Tests/**", "**/*Tests.swift"]
source: Loki, 2026-12-10 (input bar and badge sizes tuned for the iPhone landed on the Mac; the Mac field did not grow while Chinese was composed)
---

Touch, a pointer, a hardware keyboard and an input method each need their
own handling, on purpose. Flag a changed view that adds or changes input
handling and misses one of these:

1. Something shown only on hover, with no focus or touch path to it.
2. A tap target under 40px (web) or 44pt (iOS) on a touch screen.
3. A field fixed to the bottom with no safe area or software keyboard
   handling (`safeAreaInset`, `interactive-widget`, `visualViewport`).
4. A growing field that sizes on committed text only, so it does not grow
   while an input method composes (`setMarkedText` in AppKit; on the web a
   height computed from state that updates only on `compositionend`).
5. A key handler that submits on Enter without a composition check.
6. A gesture that maps one input to another device's meaning, such as a
   trackpad scroll handled as a touch drag.

Each fix comes with a test of that input: a composition event, a wheel
event or a touch in pw, or a unit test on marked text.

## Bad

`<button className="opacity-0 group-hover:opacity-100">刪除</button>` in a
list that runs on the phone

## Good

`<button className="opacity-0 group-hover:opacity-100 group-focus-within:opacity-100 pointer-coarse:opacity-100">刪除</button>`
