#!/usr/bin/env bun
// Checks that a repo follows the house standard for its GitHub surface:
// About (description, topics), README shape, community files, alint caller,
// release flow and version, CI on the default branch, and secret-looking
// strings in a diff. The nightly pass runs it on every repo pushed since the
// last pass; the inventory uses it for every repo of the owners.
//
//   repo-align.ts check <owner/repo>... [--json]
//   repo-align.ts inventory <owner>... [--json]
//   repo-align.ts secrets <git dir> <from> <to>
//   repo-align.ts fix <owner/repo> [--dry-run]
//
// check and inventory print one JSON object per repo with --json, else a
// table. fix opens one pull request for mechanical drift (alint caller,
// release workflow) and one issue for drift that needs judgment, both
// labelled repo-hygiene. It never changes visibility, archives or renames.
import { spawnSync } from "node:child_process";
import { mkdtempSync, writeFileSync, mkdirSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, dirname } from "node:path";

const LABEL = "repo-hygiene";
const ALINT_USES = "zyx1121/.github/.github/workflows/alint.yml";

type Check = { id: string; ok: boolean; detail: string; fix?: "pr" | "issue" | "settings" | "none" };
type Repo = {
  repo: string;
  visibility: string;
  fork: boolean;
  parent: string | null;
  archived: boolean;
  pushedAt: string;
  stars: number;
  description: string;
  topics: string[];
  homepage: string;
  license: string | null;
  openIssues: number;
  openPRs: number;
  version: string | null;
  versionFile: string | null;
  latestRelease: string | null;
  releaseFlow: boolean;
  ci: string | null;
  ciFile: string | null;
  ciText: string;
  prettier: boolean;
  checks: Check[];
  drift: string[];
};

function gh(args: string[], input?: string): string {
  const r = spawnSync("gh", args, { encoding: "utf8", input, maxBuffer: 64 << 20 });
  if (r.status !== 0) throw new Error(`gh ${args.slice(0, 3).join(" ")}: ${r.stderr.trim().slice(0, 300)}`);
  return r.stdout;
}

function graphql(query: string, vars: Record<string, string> = {}): any {
  const args = ["api", "graphql", "-f", `query=${query}`];
  for (const [k, v] of Object.entries(vars)) args.push("-f", `${k}=${v}`);
  // GitHub answers a heavy query with 502 now and then: try 3 times.
  for (let i = 0; ; i++) {
    try { return JSON.parse(gh(args)); }
    catch (e) { if (i >= 2 || !/HTTP 50[234]|timeout/i.test((e as Error).message)) throw e; Bun.sleepSync(3000 * (i + 1)); }
  }
}

const blob = (alias: string, path: string) => `${alias}: object(expression: "HEAD:${path}") { ... on Blob { text } }`;
const FIELDS = `
  nameWithOwner visibility isFork isArchived pushedAt stargazerCount description homepageUrl
  parent { nameWithOwner }
  repositoryTopics(first: 20) { nodes { topic { name } } }
  licenseInfo { spdxId }
  issues(states: OPEN) { totalCount }
  pullRequests(states: OPEN) { totalCount }
  latestRelease { tagName }
  defaultBranchRef { name target { ... on Commit { statusCheckRollup { state } } } }
  squashMergeAllowed mergeCommitAllowed rebaseMergeAllowed deleteBranchOnMerge
  root: object(expression: "HEAD:") { ... on Tree { entries { name } } }
  ghdir: object(expression: "HEAD:.github") { ... on Tree { entries { name } } }
  issueForms: object(expression: "HEAD:.github/ISSUE_TEMPLATE") { ... on Tree { entries { name } } }
  workflows: object(expression: "HEAD:.github/workflows") { ... on Tree { entries { name object { ... on Blob { text } } } } }
  ${blob("readme", "README.md")}
  ${blob("pkg", "package.json")}
  ${blob("manifest", ".release-please-manifest.json")}
  ${blob("cargo", "Cargo.toml")}
  ${blob("pyproject", "pyproject.toml")}
  ${blob("versionTxt", "version.txt")}
`;

// Health files an owner's public .github repo gives every repo without its own.
const defaultsCache = new Map<string, Set<string>>();
function ownerDefaults(owner: string): Set<string> {
  if (defaultsCache.has(owner)) return defaultsCache.get(owner)!;
  const have = new Set<string>();
  try {
    const d = graphql(`query($o: String!) { repository(owner: $o, name: ".github") { visibility
      root: object(expression: "HEAD:") { ... on Tree { entries { name } } }
      gh: object(expression: "HEAD:.github") { ... on Tree { entries { name } } }
      forms: object(expression: "HEAD:.github/ISSUE_TEMPLATE") { ... on Tree { entries { name } } } } }`, { o: owner });
    const r = d.data.repository;
    if (r && r.visibility === "PUBLIC") {
      for (const e of [...(r.root?.entries ?? []), ...(r.gh?.entries ?? [])]) have.add(e.name.toUpperCase());
      if ((r.forms?.entries ?? []).some((e: any) => /\.ya?ml$/.test(e.name) && e.name !== "config.yml")) have.add("ISSUE_FORMS");
    }
  } catch {}
  defaultsCache.set(owner, have);
  return have;
}

const DASH = /[—–·]| - /;
const CJK = /[぀-ヿ㐀-鿿가-힯]/;
const AGENT_LABELS = ["Summary", "Type", "Interfaces", "Install", "Run", "Verify", "Config", "Secrets", "Limits"];

function readmeChecks(text: string | undefined, files: Set<string>, pub: boolean): Check[] {
  if (!text) return [{ id: "readme", ok: false, detail: "no README.md", fix: "issue" }];
  const out: Check[] = [];
  const header = /<div align="center">[\s\S]*?<h1>/.test(text.slice(0, 1500));
  out.push({ id: "readme.header", ok: header, detail: header ? "centered h1" : "no centered <h1> header", fix: "issue" });
  const agents = text.match(/^## For AI agents\n([\s\S]*?)(?=^## |(?![\s\S]))/m);
  if (!agents) out.push({ id: "readme.agents", ok: false, detail: "no 'For AI agents' section", fix: "issue" });
  else {
    const labels = [...agents[1].matchAll(/^- \*\*([^*]+)\*\*:/gm)].map((m) => m[1]);
    const ok = AGENT_LABELS.every((l, i) => labels[i] === l);
    out.push({ id: "readme.agents", ok, detail: ok ? "labels in order" : `labels ${labels.join(",") || "none"}`, fix: "issue" });
  }
  const tr = files.has("README.ZH-TW.MD") && files.has("README.ZH-CN.MD");
  if (pub) out.push({ id: "readme.translations", ok: tr, detail: tr ? "zh-TW and zh-CN" : "missing README.zh-TW.md or README.zh-CN.md", fix: "issue" });
  const ph = text.match(/\{[a-z][a-z ]{2,30}\}/i);
  out.push({ id: "readme.placeholders", ok: !ph, detail: ph ? `placeholder ${ph[0]}` : "none", fix: "issue" });
  return out;
}

function versionOf(r: any): [string | null, string | null] {
  try {
    const m = JSON.parse(r.manifest?.text ?? "null");
    if (m?.["."]) return [m["."], ".release-please-manifest.json"];
  } catch {}
  try {
    const p = JSON.parse(r.pkg?.text ?? "null");
    if (p?.version) return [p.version, "package.json"];
  } catch {}
  for (const [key, file] of [["cargo", "Cargo.toml"], ["pyproject", "pyproject.toml"]] as const) {
    const t: string | undefined = r[key]?.text;
    const v = t?.match(/^\[(?:workspace\.)?package\]|^\[project\]/m) && t.match(/^version\s*=\s*"([^"]+)"/m);
    if (v) return [v[1], file];
  }
  if (r.versionTxt?.text) return [r.versionTxt.text.trim(), "version.txt"];
  return [null, null];
}

function assess(r: any): Repo {
  const [owner] = r.nameWithOwner.split("/");
  const files = new Set<string>((r.root?.entries ?? []).map((e: any) => e.name.toUpperCase()));
  const ghFiles = new Set<string>((r.ghdir?.entries ?? []).map((e: any) => e.name.toUpperCase()));
  const defaults = ownerDefaults(owner);
  const wf: { name: string; text: string }[] = (r.workflows?.entries ?? []).map((e: any) => ({ name: e.name, text: e.object?.text ?? "" }));
  const topics = r.repositoryTopics.nodes.map((n: any) => n.topic.name);
  const desc: string = r.description ?? "";
  const [version, versionFile] = versionOf(r);
  const latest: string | null = r.latestRelease?.tagName ?? null;
  const releaseFlow = wf.some((w) => /release-please-action/.test(w.text));
  const ci: string | null = r.defaultBranchRef?.target?.statusCheckRollup?.state ?? null;
  const pub = r.visibility === "PUBLIC";
  // The workflow that runs the repo's checks: the one a release PR dispatches.
  const ciWf = wf.find((w) => w.name === "ci.yml") ?? wf.find((w) => w.name === "check.yml")
    ?? wf.find((w) => /\bpull_request\b/.test(w.text) && !/alint|pr-title|release/.test(w.name));
  const checks: Check[] = [];

  checks.push({ id: "about.description", ok: !!desc && !CJK.test(desc) && !DASH.test(desc),
    detail: !desc ? "empty" : CJK.test(desc) ? "not English" : DASH.test(desc) ? "has a dash or middle dot" : "ok", fix: "issue" });
  checks.push({ id: "about.topics", ok: topics.length >= 3 && topics.length <= 5 && !topics.some((t: string) => CJK.test(t)),
    detail: topics.length ? topics.join(",") : "none", fix: "issue" });
  // A .github repo and a profile repo (owner/owner) are not projects: no README template, license or release.
  const special = r.nameWithOwner.endsWith("/.github") || r.nameWithOwner.split("/")[1].toLowerCase() === owner.toLowerCase();
  if (!special) checks.push(...readmeChecks(r.readme?.text, files, pub));

  const has = (name: string) => files.has(name) || ghFiles.has(name) || defaults.has(name);
  for (const [id, name] of [["community.contributing", "CONTRIBUTING.MD"], ["community.security", "SECURITY.MD"],
    ["community.conduct", "CODE_OF_CONDUCT.MD"], ["community.pr_template", "PULL_REQUEST_TEMPLATE.MD"]]) {
    const own = files.has(name) || ghFiles.has(name);
    checks.push({ id, ok: has(name), detail: own ? "own" : defaults.has(name) ? "inherited" : "missing", fix: "pr" });
  }
  const ownForms = (r.issueForms?.entries ?? []).length > 0;
  checks.push({ id: "community.issue_forms", ok: ownForms || defaults.has("ISSUE_FORMS"),
    detail: ownForms ? "own" : defaults.has("ISSUE_FORMS") ? "inherited" : "missing", fix: "pr" });
  if (pub && !special) checks.push({ id: "license", ok: r.licenseInfo?.spdxId === "MIT", detail: r.licenseInfo?.spdxId ?? "none", fix: "issue" });

  // zyx1121/.github runs alint on itself from self-alint.yml.
  const alint = wf.some((w) => w.text.includes(ALINT_USES) || w.name === "self-alint.yml");
  checks.push({ id: "alint", ok: alint, detail: alint ? "caller present" : "no alint caller", fix: "pr" });

  // Only a repo with a version file releases. No version file, nothing to release.
  checks.push({ id: "release.flow", ok: releaseFlow || !version, detail: releaseFlow ? "release-please" : "no release workflow", fix: "pr" });
  const vOk = !version || (latest !== null && latest.replace(/^v/, "") === version);
  checks.push({ id: "release.version", ok: vOk, detail: `${versionFile ?? "no version file"} ${version ?? ""} vs release ${latest ?? "none"}`.trim(), fix: "issue" });

  checks.push({ id: "ci.main", ok: ci === null || ci === "SUCCESS" || ci === "PENDING" || ci === "EXPECTED", detail: ci ?? "no checks", fix: "issue" });

  const settings = r.squashMergeAllowed && !r.mergeCommitAllowed && !r.rebaseMergeAllowed && r.deleteBranchOnMerge;
  checks.push({ id: "settings.merge", ok: settings, detail: settings ? "squash only, delete branch" : "merge settings differ", fix: "settings" });

  return {
    repo: r.nameWithOwner, visibility: r.visibility, fork: r.isFork, parent: r.parent?.nameWithOwner ?? null,
    archived: r.isArchived, pushedAt: r.pushedAt, stars: r.stargazerCount, description: desc, topics,
    homepage: r.homepageUrl ?? "", license: r.licenseInfo?.spdxId ?? null, openIssues: r.issues.totalCount,
    openPRs: r.pullRequests.totalCount, version, versionFile, latestRelease: latest, releaseFlow, ci, ciFile: ciWf?.name ?? null, ciText: ciWf?.text ?? "", prettier: /prettier/.test(r.pkg?.text ?? ""), checks,
    drift: checks.filter((c) => !c.ok).map((c) => c.id),
  };
}

function fetchRepo(full: string): Repo {
  const [o, n] = full.split("/");
  const d = graphql(`query($o: String!, $n: String!) { repository(owner: $o, name: $n) { ${FIELDS} } }`, { o, n });
  return assess(d.data.repository);
}

function fetchOwner(owner: string): Repo[] {
  const out: Repo[] = [];
  let after = "";
  for (;;) {
    const q = `query($o: String!${after ? ", $a: String!" : ""}) { repositoryOwner(login: $o) {
      repositories(first: 6, ownerAffiliations: OWNER, orderBy: {field: PUSHED_AT, direction: DESC}${after ? ", after: $a" : ""}) {
        pageInfo { hasNextPage endCursor } nodes { ${FIELDS} } } } }`;
    const d = graphql(q, after ? { o: owner, a: after } : { o: owner });
    const page = d.data.repositoryOwner.repositories;
    for (const r of page.nodes) out.push(assess(r));
    if (!page.pageInfo.hasNextPage) break;
    after = page.pageInfo.endCursor;
  }
  return out;
}

// Added lines that look like credentials. Prints `file:line kind` only, never the match.
const SECRET_RES: [string, RegExp][] = [
  ["private key", /-----BEGIN [A-Z ]*PRIVATE KEY-----/],
  ["github token", /\b(gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{60,})\b/],
  ["anthropic key", /\bsk-ant-[A-Za-z0-9_-]{20,}/],
  ["openai key", /\bsk-(proj-)?[A-Za-z0-9]{32,}/],
  ["aws key", /\bAKIA[0-9A-Z]{16}\b/],
  ["slack token", /\bxox[baprs]-[A-Za-z0-9-]{10,}/],
  ["google key", /\bAIza[0-9A-Za-z_-]{35}\b/],
  ["assigned secret", /\b(password|passwd|secret|token|api[_-]?key)\s*[:=]\s*["'][^"'\s$<{]{12,}["']/i],
];
function secrets(dir: string, from: string, to: string): string[] {
  const r = spawnSync("git", ["-C", dir, "diff", "--unified=0", "--no-color", from, to], { encoding: "utf8", maxBuffer: 256 << 20 });
  if (r.status !== 0) throw new Error(`git diff: ${r.stderr.trim()}`);
  const hits: string[] = [];
  let file = "", line = 0;
  for (const l of r.stdout.split("\n")) {
    if (l.startsWith("+++ ")) { file = l.slice(6); continue; }
    const h = l.match(/^@@ -\S+ \+(\d+)/);
    if (h) { line = Number(h[1]); continue; }
    if (l.startsWith("+")) {
      if (!/\.(lock|lockb|sum)$|package-lock\.json$/.test(file) && !/(example|test|fixture)/i.test(file))
        for (const [kind, re] of SECRET_RES) if (re.test(l)) { hits.push(`${file}:${line} ${kind}`); break; }
      line++;
    }
  }
  return hits;
}

// --- fix: mechanical drift as one PR, the rest as one issue ---------------
const RELEASE_TEMPLATE = (ci: string) => `name: release-please

# Publishing is a merge, not a command. Every push to main hands the commit log
# to Release Please, which keeps one open pull request holding the next version
# and the changelog. Merging that pull request is the release: it tags
# \`v<version>\` and cuts the GitHub release with the notes. Any other push only
# refreshes the pending pull request.
on:
  push:
    branches: [main]
  workflow_dispatch:

concurrency:
  group: release-please-\${{ github.ref }}
  cancel-in-progress: false

jobs:
  release-please:
    runs-on: ubuntu-latest
    permissions:
      contents: write
      pull-requests: write
      actions: write
    steps:
      - uses: googleapis/release-please-action@v4
        id: release
        with:
          token: \${{ secrets.GITHUB_TOKEN }}
          config-file: release-please-config.json
          manifest-file: .release-please-manifest.json
${ci ? `
      # A pull request opened by GITHUB_TOKEN starts no workflow, so CI is
      # asked for by name on the release branch (workflow_dispatch is exempt).
      - name: Run CI on the release pull request
        if: steps.release.outputs.pr != ''
        env:
          GH_TOKEN: \${{ github.token }}
          GH_REPO: \${{ github.repository }}
          BRANCH: \${{ fromJSON(steps.release.outputs.pr || '{}').headBranchName }}
        run: gh workflow run ${ci} --ref "$BRANCH"
` : ""}`;

const ALINT_CALLER = () => `name: alint

on:
  pull_request:

jobs:
  alint:
    uses: ${ALINT_USES}@main
    secrets:
      ANTHROPIC_API_KEY: \${{ secrets.ANTHROPIC_API_KEY }}
`;

function releaseConfig(type: string) {
  const sections = [["feat", "Features"], ["fix", "Bug fixes"], ["perf", "Performance"], ["refactor", "Refactoring", 1], ["docs", "Documentation", 1],
    ["ci", "Continuous integration", 1], ["chore", "Chores", 1], ["test", "Tests", 1], ["build", "Build", 1], ["revert", "Reverts", 1]]
    .map(([t, s, h]) => (h ? { type: t, section: s, hidden: true } : { type: t, section: s }));
  return JSON.stringify({
    $schema: "https://raw.githubusercontent.com/googleapis/release-please/main/schemas/config.json",
    "release-type": type, "bump-minor-pre-major": true, "bump-patch-for-minor-pre-major": false,
    "include-component-in-tag": false, "include-v-in-tag": true, "changelog-path": "CHANGELOG.md",
    "changelog-sections": sections, packages: { ".": {} },
  }, null, 2) + "\n";
}

function ensureLabel(repo: string) {
  try { gh(["label", "create", LABEL, "-R", repo, "--color", "c5def5", "--description", "Drift from the house repo standard", "--force"]); } catch {}
}

function fix(full: string, dry: boolean): { pr?: string; issue?: string; planned: string[] } {
  const r = fetchRepo(full);
  if (r.archived || r.fork) return { planned: [] };
  const planned: string[] = [];
  const writes: [string, string][] = [];
  const bad = new Set(r.drift);
  const [owner] = full.split("/");
  // The alint caller needs ANTHROPIC_API_KEY: an org secret for zyx-tw, a repo
  // secret for zyx1121. Without it the PR could never go green, so it is an issue.
  const hasKey = owner !== "zyx1121" || gh(["secret", "list", "-R", full, "--json", "name", "-q", ".[].name"]).split("\n").includes("ANTHROPIC_API_KEY");
  if (bad.has("alint") && !hasKey) r.checks.find((c) => c.id === "alint")!.fix = "issue";
  // Repo settings from the standard, changed in place: merge style, and Actions
  // may open the release pull request. Never visibility, archive or name.
  if (bad.has("settings.merge")) planned.push("set squash-only merge and delete branch on merge");
  if (bad.has("alint") && hasKey) { writes.push([".github/workflows/alint.yml", ALINT_CALLER()]); planned.push("add the alint caller"); }
  if (bad.has("release.flow") && r.version) {
    planned.push("let Actions open pull requests");
    const type = r.versionFile === "package.json" ? "node" : "simple";
    writes.push([".github/workflows/release-please.yml", RELEASE_TEMPLATE(r.ciFile ?? "")]);
    if (r.ciFile && !/^  workflow_dispatch:/m.test(r.ciText) && /^on:\n/m.test(r.ciText))
      writes.push([`.github/workflows/${r.ciFile}`, r.ciText.replace(/^on:\n/m, "on:\n  workflow_dispatch:\n")]);
    writes.push(["release-please-config.json", releaseConfig(type)]);
    const seed = r.latestRelease ? r.latestRelease.replace(/^v/, "") : r.version;
    writes.push([".release-please-manifest.json", JSON.stringify({ ".": seed }) + "\n"]);
    // Release Please writes its manifest as compact JSON, which a Prettier check rejects.
    if (r.prettier) {
      let ignore = "";
      try { ignore = Buffer.from(gh(["api", `repos/${full}/contents/.prettierignore`, "--jq", ".content"]), "base64").toString(); } catch {}
      const add = [".release-please-manifest.json", "CHANGELOG.md"].filter((f) => !ignore.split("\n").includes(f));
      if (add.length) writes.push([".prettierignore", `${ignore}${ignore && !ignore.endsWith("\n") ? "\n" : ""}# Release Please writes these; its JSON is compact.\n${add.join("\n")}\n`]);
    }
    planned.push(`add Release Please (${type}, manifest ${seed})`);
  }
  // A missing community file means the owner's .github gives no default: a decision, not a copy.
  const addsRelease = writes.some(([p]) => p.endsWith("release-please.yml"));
  // The release PR settles release.version, so it is not an issue as well.
  const judgment = r.checks.filter((c) => !c.ok && (c.fix === "issue" || c.id.startsWith("community.")) && !(addsRelease && c.id === "release.version"));
  const backfill = bad.has("release.flow") && r.version && r.latestRelease?.replace(/^v/, "") !== r.version
    ? `\n\nThe latest release (${r.latestRelease ?? "none"}) is not the version. Merge with \`Release-As: ${r.version}\` in the squash commit body, so the first release pull request backfills v${r.version}.` : "";
  const out: { pr?: string; issue?: string; planned: string[] } = { planned };
  if (judgment.length) planned.push(`issue: ${judgment.map((c) => c.id).join(", ")}`);
  if (dry) return out;
  if (bad.has("settings.merge"))
    gh(["api", "-X", "PATCH", `repos/${full}`, "-F", "allow_squash_merge=true", "-F", "allow_merge_commit=false", "-F", "allow_rebase_merge=false", "-F", "delete_branch_on_merge=true"]);
  if (bad.has("release.flow") && r.version)
    gh(["api", "-X", "PUT", `repos/${full}/actions/permissions/workflow`, "-f", "default_workflow_permissions=read", "-F", "can_approve_pull_request_reviews=true"]);
  if (writes.length || judgment.length) ensureLabel(full);

  if (writes.length) {
    const branch = "chore/repo-hygiene";
    const open = gh(["pr", "list", "-R", full, "--head", branch, "--json", "url", "-q", ".[0].url"]).trim();
    if (open) out.pr = open;
    else {
      const dir = mkdtempSync(join(tmpdir(), "repo-align-"));
      try {
        const git = (...a: string[]) => {
          const x = spawnSync("git", ["-C", dir, ...a], { encoding: "utf8" });
          if (x.status !== 0) throw new Error(`git ${a[0]}: ${x.stderr.trim()}`);
          return x.stdout;
        };
        gh(["repo", "clone", full, dir, "--", "-q", "--depth", "1"]);
        git("checkout", "-q", "-b", branch);
        for (const [p, body] of writes) { mkdirSync(join(dir, dirname(p)), { recursive: true }); writeFileSync(join(dir, p), body); git("add", "--", p); }
        git("commit", "-q", "-m", `ci: align with the house repo standard\n\n${planned.filter((p) => !p.startsWith("issue")).map((p) => `- ${p}`).join("\n")}`);
        git("push", "-q", "-u", "origin", branch);
        out.pr = gh(["pr", "create", "-R", full, "--head", branch, "--label", LABEL, "--title", "ci: align with the house repo standard",
          "--body", `The nightly alignment check found mechanical drift:\n\n${planned.filter((p) => !p.startsWith("issue")).map((p) => `- ${p}`).join("\n")}${backfill}\n\nMerge on green CI. Visibility, archive state and names are never changed here.`]).trim();
      } finally { rmSync(dir, { recursive: true, force: true }); }
    }
  }
  if (judgment.length) {
    const title = "Repo hygiene: drift from the house standard";
    const open = gh(["issue", "list", "-R", full, "--label", LABEL, "--state", "open", "--json", "url,title", "-q", `.[] | select(.title == "${title}") | .url`]).trim();
    const body = `The nightly alignment check found drift that needs a decision:\n\n| Check | Found |\n|---|---|\n${judgment.map((c) => `| \`${c.id}\` | ${c.detail.replace(/\|/g, "\\|")} |`).join("\n")}\n\nThe standard: https://github.com/zyx1121/.github#readme`;
    if (open) { gh(["issue", "comment", open.split("\n")[0], "--body", body]); out.issue = open.split("\n")[0]; }
    else out.issue = gh(["issue", "create", "-R", full, "--label", LABEL, "--title", title, "--body", body]).trim();
  }
  return out;
}

// --- main --------------------------------------------------------------------
const [cmd, ...rest] = process.argv.slice(2);
const json = rest.includes("--json");
const dry = rest.includes("--dry-run");
const args = rest.filter((a) => !a.startsWith("--"));

function print(repos: Repo[]) {
  if (json) { for (const { ciText, prettier, ...r } of repos) console.log(JSON.stringify(r)); return; }
  for (const r of repos) console.log(`${r.repo}\t${r.visibility}\t${r.drift.length ? r.drift.join(",") : "aligned"}`);
}

try {
  if (cmd === "check" && args.length) print(args.map(fetchRepo));
  else if (cmd === "inventory" && args.length) print(args.flatMap(fetchOwner));
  else if (cmd === "secrets" && args.length === 3) { const h = secrets(args[0], args[1], args[2]); if (h.length) console.log(h.join("\n")); process.exit(h.length ? 1 : 0); }
  else if (cmd === "fix" && args.length === 1) console.log(JSON.stringify(fix(args[0], dry)));
  else { console.error("usage: repo-align.ts check <owner/repo>... | inventory <owner>... [--json] | secrets <dir> <from> <to> | fix <owner/repo> [--dry-run]"); process.exit(2); }
} catch (e) { console.error(`repo-align: ${(e as Error).message}`); process.exit(1); }
