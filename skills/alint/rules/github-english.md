---
id: github-english
engine: model
files: ["**/*.{md,mdx,ts,tsx,js,mjs,jsx,go,py,rs,sh,yml,yaml,sql,swift}"]
exclude: ["**/*.zh-TW.md", "**/*.zh-CN.md", "**/locales/**", "**/i18n/**", "**/skills/**/*.md", "skills/**/*.md", "agents/*.md"]
source: CLAUDE.md Style (GitHub output is English)
---

Everything that lands on GitHub is English: README and docs, code comments,
commit-facing text. Flag added Chinese in code comments, docs and config
comments. Chinese is correct in user-facing UI strings of a zh-Hant app, in
translated README files, in a README's language switcher (each language
named in itself, as in `zyx1121/.github` templates/README.md), in test fixtures that check Chinese input, in the
bodies of skills and agents written for a Chinese reader, and in
skill trigger phrases. Judge the language the line is written in, not
what it talks about: an English comment that names Chinese, CJK, a script
or a font such as jf open-huninn (Huninn) is English and passes.

## Bad

`// 這裡先檢查 session 再寫入`

## Good

`// Check the session before writing.` and `<button>登入</button>`

`// Only Gaegu's Latin subset loads, so full-width punctuation falls through to Huninn, a round CJK face.`

`**English** | [繁體中文](README.zh-TW.md) | [简体中文](README.zh-CN.md)`
