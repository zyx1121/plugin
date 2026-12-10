---
id: ime-enter-guard
engine: grep
files: ["**/*.{ts,tsx,js,jsx,mjs,vue,svelte,html,swift}"]
exclude: ["**/*.test.*", "**/Tests/**", "**/*Tests.swift", "**/node_modules/**"]
pattern: '^(?!.*(isComposing|229|hasMarkedText|[cC]omposing)).*(\b(key|code)\s*===?\s*["'']Enter["'']|\b(keyCode|which)\s*===?\s*13\b|onKeyPress\(\.return\b|keyCode == 36\b)'
source: Loki, 2026-12-10 (on the Mac the field did not follow Chinese text being composed; Enter must not submit it either)
---

The Enter that picks a CJK input method's candidate is not a submit. A key
handler that acts on Enter checks composition in the same condition. On the
web that is `isComposing || keyCode === 229`: Safari sends the confirming
Enter with `isComposing` false, and `keyCode` 229 is its only mark. In
AppKit or UIKit check `hasMarkedText()`. Keep the check on the line that
tests for Enter, so a reader and this rule both see it.

## Bad

`if (event.key === "Enter" && !event.shiftKey) send()`

## Good

`if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing && event.keyCode !== 229) send()`
