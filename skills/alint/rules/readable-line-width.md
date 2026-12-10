---
id: readable-line-width
engine: model
files: ["**/*.{tsx,jsx,vue,svelte,swift}"]
exclude: ["**/*.test.*", "**/Tests/**", "**/*Tests.swift", "**/*Metrics.swift", "**/Tokens.swift"]
source: Loki, 2026-12-10 (chat bubbles stretched to the Mac window's width; Loki has dyslexia and long lines cost him most)
---

Running text never grows with the window: a paragraph, a message bubble, a
description or an article body stops at a readable line, about 36 CJK or
72 Latin characters (`max-w-measure` on the web, a metrics value such as
`ChatMetrics.bubble` in SwiftUI). Flag a changed view where text that can
wrap sits in a box whose width follows the window or the column with no
such cap: `w-full`, `flex-1`, `.frame(maxWidth: .infinity)` on the text
itself. Labels, titles, table cells, code blocks and single-line rows are
fine. A cap on a parent that already holds the text is fine.

## Bad

`<p className="w-full text-body">{reply}</p>` in a chat transcript, or
`Text(reply).frame(maxWidth: .infinity, alignment: .leading)` in a shared bubble

## Good

`<p className="max-w-measure text-body">{reply}</p>`, or
`Text(reply).frame(maxWidth: ChatMetrics.bubble, alignment: .leading)`
