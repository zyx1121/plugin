---
id: ui-copy-no-filler
engine: model
files: ["**/*.{tsx,jsx,vue,svelte,html}"]
exclude: ["**/*.test.*", "components/ui/**"]
source: memory ui-copy-no-filler (2026-10-07); content scope from zyx1121/www.zyx.tw#232 (2026-11-27)
---

Interface text carries no explanatory sentences. Buttons are 1 or 2 word
verbs; a pending state adds 中…. A heading says what the thing is or asks
what to choose, with no subtitle that explains it. Flag added user-visible
strings that explain, reassure or repeat what the control already says.
Error messages, empty states that tell the next action in one short line,
and accessibility labels are fine. A third-party sign-in button keeps the
provider's required wording and logo ("Sign in with Google", "Sign in with
Apple"): its branding guidelines set that text, so it is fine. The zyx button
in the same stack follows that pattern ("Sign in with zyx", from ui.zyx.tw's
sign-in-button) so the choices read alike; a lone zyx button says `Login`
(rule ui-login-logout).
An action that takes longer than about 10 seconds may carry one short line
beside it that says how long it takes ("about 20 seconds"): the wait is the
one thing the button cannot say, and without it people leave or tap again.
Content is not interface copy: text that
comes from data, such as an article's title or summary shown where the data
is read, or the sample data a component demo feeds in, is fine. So is a
personal site's introduction of its owner: one line under the name on what
they do, and a bio of at most two sentences on the about page. That text is
what the visitor came for, not a note on how to use the screen.

## Bad

`<p>用實驗室帳號登入，就是 auth.winlab.tw 那一組。</p>` with a button
`以實驗室帳號登入`

## Good

A button `開始做` with one line `按開始做，大約 20 秒就能用。` when making takes about 20 seconds


A heading `登入` and a button `登入`

A Google sign-in button with the "G" logo and `Sign in with Google`

A note's summary rendered from data under its title: `<p>{system.line}</p>`

A personal site's home: the name as its heading, then `<p>I build
infrastructure that people and AI agents both operate.</p>`
