---
id: ui-login-logout
engine: grep
files: ["**/*.{tsx,jsx,js,mjs,vue,svelte,html,swift,go}"]
exclude: ["**/*.test.*", "**/*_test.go", "**/tests/**", "**/e2e/**", "**/node_modules/**"]
pattern: "(>|[\"'`])\s*([Ss]ign(ed)?[ -]([Ii]n|[Oo]ut)\b(?! with)|[Ll]og[ -]([Ii]n|[Oo]ut)\b)"
source: zyx-tw/ui#65 (Loki, 2026-12-19)
---

English interface text says `Login` and `Logout`, one word each. Buttons,
links, menu items, headings, page titles and short messages use them:
`Login`, `Logout`, `Login failed`, `Logged in`, `Logged out`. The pair
always matches, so a screen never shows `Login` beside `Sign out`. A
provider button in a stack of sign-in choices keeps the provider's
wording (`Sign in with Google`, `Sign in with Apple`), and the zyx or
WinLab button beside it follows that pattern (`Sign in with zyx`).
Chinese interface text stays 登入 and 登出. Routes and identifiers such as
`/signin` or `signOut()` are not interface text.

## Bad

`<button>Sign out</button>`, `toast.error("Sign-in failed")`,
`<h1>Log in</h1>`

## Good

`<button>Logout</button>`, `toast.error("Login failed")`, `<h1>Login</h1>`,
`Sign in with Google`
