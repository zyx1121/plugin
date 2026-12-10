---
id: web-layout-literals
engine: grep
files: ["**/components/**/*.{tsx,jsx,css}", "registry/**/*.{tsx,jsx,css}"]
exclude: ["**/*.test.*", "**/*.stories.*", "**/og-image.*", "**/{tokens,theme,globals}.css"]
pattern: '\b-?(p[xytrbl]?|m[xytrbl]?|gap(-[xy])?|space-[xy]|[wh]|min-[wh]|max-[wh]|size|top|right|bottom|left|inset(-[xy])?|text|leading|rounded(-[a-z]+)?|basis)-\[-?([2-9]|[1-9]\d)|(?<![-\w])(padding|margin|gap|width|height|maxWidth|minWidth|maxHeight|minHeight|fontSize|lineHeight)(Top|Right|Bottom|Left|Inline|Block)?: *["'']?([2-9]|[1-9]\d)(?![\d.]*(%|[sdl]?v[hw]|fr))|^\s*(padding|margin|gap|width|height|max-width|min-width|max-height|min-height|font-size|line-height|inset|top|right|bottom|left)(-[a-z]+)?\s*:[^;]*\b([2-9]|[1-9]\d)(\.\d+)?(px|rem|em)\b'
source: Loki, 2026-12-10 (sizes tuned for one screen leaked onto another; the same rule as swift-layout-metrics, for the web)
---

A shared component takes spacing, sizes, gaps, widths and type sizes from
the design tokens: the Tailwind scale and the theme's named tokens
(`max-w-measure`, `text-body`, `rounded-control`), or a CSS variable. It
never writes a pixel value of its own, in an arbitrary class, an inline
style or a CSS rule. A value that differs by screen comes from a breakpoint
or a container query on a token, defined in the theme. Token files
(`globals.css`, `theme.css`, `tokens.css`) and `--name: value` lines are
where literals belong. 0 and 1px (hairlines) are allowed.

## Bad

`<div className="max-w-[640px] p-[18px]">` or `style={{ width: 640 }}`

## Good

`<div className="max-w-measure p-4">`, with `--container-measure: 72ch` in
the theme
