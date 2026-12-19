#!/usr/bin/env node
// The deterministic half of alint. Reads the diff against a base, loads the
// rules (this skill's rules/ plus the repo's .alint/rules/, repo wins on the
// same id), runs every `engine: grep` rule on the added lines, and lists the
// `engine: model` rules that apply to the changed files. An `engine: path`
// rule tests its pattern on the name of each changed file. Prints JSON.
//
//   node alint.mjs [--base main] [--repo .] [--ci]
//
// --ci loads the repo rules from the merge base, not the working tree. It
// also prints GitHub annotations and exits 1 on any grep finding. CI can
// not dispatch the model rules, so it only lists them as a notice.
// No dependencies: Node 22 or later.
import { execFileSync } from "node:child_process";
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const args = process.argv.slice(2);
const opt = (name, fallback) => {
  const i = args.indexOf(`--${name}`);
  return i >= 0 ? args[i + 1] : fallback;
};
const repo = opt("repo", ".");
const base = opt("base", "main");
const ci = args.includes("--ci");
const skillRules = join(dirname(fileURLToPath(import.meta.url)), "..", "rules");

/** `**` crosses folders, `*` does not, `{a,b}` picks one. */
export function globToRegExp(glob) {
  let out = "";
  let depth = 0;
  for (let i = 0; i < glob.length; i++) {
    const c = glob[i];
    if (c === "*" && glob[i + 1] === "*") {
      out += glob[i + 2] === "/" ? "(?:.*/)?" : ".*";
      i += glob[i + 2] === "/" ? 2 : 1;
    } else if (c === "*") out += "[^/]*";
    else if (c === "?") out += "[^/]";
    else if (c === "{") {
      depth++;
      out += "(?:";
    } else if (c === "}" && depth > 0) {
      depth--;
      out += ")";
    } else if (c === "," && depth > 0) out += "|";
    else out += c.replace(/[.+^$()|[\]\\]/g, "\\$&");
  }
  return new RegExp(`^${out}$`);
}

/** Front matter of a rule file: flat `key: value` lines and `[a, b]` lists. */
export function parseRule(text, path) {
  const match = text.match(/^---\n([\s\S]*?)\n---\n?([\s\S]*)$/);
  if (!match) throw new Error(`${path}: no front matter`);
  const meta = {};
  for (const line of match[1].split("\n")) {
    const kv = line.match(/^(\w+):\s*(.*)$/);
    if (!kv) continue;
    let value = kv[2].trim();
    if (value.startsWith("[")) {
      // Items are quoted, so commas inside a glob's {a,b} stay put.
      value = [...value.slice(1, -1).matchAll(/"([^"]*)"|'([^']*)'/g)].map(
        (m) => m[1] ?? m[2]
      );
    } else value = value.replace(/^["']|["']$/g, "");
    meta[kv[1]] = value;
  }
  for (const key of ["id", "engine", "files"]) {
    if (!meta[key]) throw new Error(`${path}: missing ${key}`);
  }
  if ((meta.engine === "grep" || meta.engine === "path") && !meta.pattern) {
    throw new Error(`${path}: a ${meta.engine} rule needs a pattern`);
  }
  return { ...meta, body: match[2].trim(), path };
}

function loadRules(dir) {
  if (!existsSync(dir)) return [];
  return readdirSync(dir)
    .filter((name) => name.endsWith(".md"))
    .map((name) => parseRule(readFileSync(join(dir, name), "utf8"), join(dir, name)));
}

/** Repo rules as committed at `ref`, so a change under review cannot edit them. */
export function loadRulesFromGit(repo, ref, dir) {
  const names = execFileSync("git", ["-C", repo, "ls-tree", "--name-only", ref, `${dir}/`], {
    encoding: "utf8",
  })
    .split("\n")
    .filter((name) => name.endsWith(".md"));
  return names.map((name) =>
    parseRule(execFileSync("git", ["-C", repo, "show", `${ref}:${name}`], { encoding: "utf8" }), name)
  );
}

/** Added lines of a unified diff with zero context: file, line, text. */
export function addedLines(diff) {
  const lines = [];
  let file = null;
  let line = 0;
  for (const raw of diff.split("\n")) {
    if (raw.startsWith("+++ ")) {
      // Git ends the name with a tab when it holds a space.
      file = raw === "+++ /dev/null" ? null : raw.slice(6).replace(/\t$/, "");
    } else if (raw.startsWith("@@")) {
      line = Number(raw.match(/\+(\d+)/)[1]);
    } else if (file && raw.startsWith("+")) {
      lines.push({ file, line, text: raw.slice(1) });
      line++;
    }
  }
  return lines;
}

const matches = (rule, file) =>
  rule.files.some((glob) => globToRegExp(glob).test(file)) &&
  !(rule.exclude ?? []).some((glob) => globToRegExp(glob).test(file));

/** Binary files a diff adds or changes; they have no added lines. */
export function binaryFiles(diff) {
  return [...diff.matchAll(/^Binary files .* and b\/(.*) differ$/gm)].map((m) => m[1]);
}

/**
 * New names of files a diff renames or copies. A pure rename has no hunk and
 * no `+++` line, so only its `rename to` line carries the new name.
 */
export function renamedFiles(diff) {
  return [...diff.matchAll(/^(?:rename|copy) to (.*)$/gm)].map((m) => m[1]);
}

// A rule with `visibility: public` judges public repos only. An unknown
// visibility counts as public, so a check that cannot tell still warns.
const visible = (rule, visibility) =>
  !rule.visibility || visibility === "unknown" || rule.visibility === visibility;

export function run({ rules, diff, exists, visibility = "unknown" }) {
  const added = addedLines(diff);
  const changed = [...new Set([...added.map((a) => a.file), ...binaryFiles(diff)])];
  const active = rules.filter(
    (rule) => (!rule.requires || exists(rule.requires)) && visible(rule, visibility)
  );
  const findings = [];
  for (const rule of active.filter((r) => r.engine === "grep")) {
    const re = new RegExp(rule.pattern);
    for (const a of added) {
      if (matches(rule, a.file) && re.test(a.text)) {
        findings.push({ rule: rule.id, file: a.file, line: a.line, text: a.text.trim() });
      }
    }
  }
  // Path rules also judge the new name of a renamed or copied file.
  const names = [...new Set([...changed, ...renamedFiles(diff)])];
  for (const rule of active.filter((r) => r.engine === "path")) {
    const re = new RegExp(rule.pattern);
    for (const file of names) {
      if (matches(rule, file) && re.test(file)) {
        findings.push({ rule: rule.id, file, line: 1, text: file });
      }
    }
  }
  const model = active
    .filter((r) => r.engine === "model")
    .map((rule) => ({
      id: rule.id,
      path: rule.path,
      files: changed.filter((file) => matches(rule, file)),
    }))
    .filter((r) => r.files.length > 0);
  return { changed, grep: findings, model };
}

/** GitHub workflow commands for a result: an error per grep finding. */
export function annotations({ grep, model }) {
  const esc = (text) => text.replace(/%/g, "%25").replace(/\r/g, "%0D").replace(/\n/g, "%0A");
  const lines = grep.map(
    (f) => `::error file=${f.file},line=${f.line},title=alint ${f.rule}::${esc(f.text)}`
  );
  for (const rule of model) {
    lines.push(`::notice title=alint ${rule.id}::model rule on ${rule.files.length} file(s): CI runs it when the repo passes ANTHROPIC_API_KEY, else run the zyx:alint agent`);
  }
  return lines;
}

/**
 * The repo's visibility: `public`, `private` or `unknown`. ALINT_VISIBILITY
 * wins; in GitHub Actions the event's `repository.private` says; else gh asks.
 */
export function repoVisibility(repo, env = process.env) {
  if (env.ALINT_VISIBILITY) return env.ALINT_VISIBILITY;
  try {
    if (env.GITHUB_EVENT_PATH) {
      const event = JSON.parse(readFileSync(env.GITHUB_EVENT_PATH, "utf8"));
      if (typeof event.repository?.private === "boolean") {
        return event.repository.private ? "private" : "public";
      }
    }
  } catch {}
  try {
    const out = execFileSync("gh", ["repo", "view", "--json", "visibility", "-q", ".visibility"], {
      cwd: repo,
      encoding: "utf8",
      stdio: ["ignore", "pipe", "ignore"],
      timeout: 15000,
    }).trim().toLowerCase();
    if (out === "public" || out === "private" || out === "internal") {
      return out === "public" ? "public" : "private";
    }
  } catch {}
  return "unknown";
}

/** Rules, the diff against the merge base and the result for a repo. */
// Files marked generated in .gitattributes (`linguist-generated` or
// `linguist-generated=true`), such as a committed bundle, are build output:
// no rule judges them, and the model check would only hit its size limit.
export const SKIP_GENERATED = ["--", ".", ":(exclude,attr:linguist-generated=true)", ":(exclude,attr:linguist-generated)"];

export function collect({ repo, base, ci = false }) {
  const mergeBase = execFileSync("git", ["-C", repo, "merge-base", base, "HEAD"], {
    encoding: "utf8",
  }).trim();
  // In CI the repo rules come from the merge base, so a pull request cannot
  // replace a rule it is judged by. Rule changes apply after they merge.
  const repoRules = ci
    ? loadRulesFromGit(repo, mergeBase, ".alint/rules")
    : loadRules(join(repo, ".alint", "rules"));
  const byId = new Map();
  for (const rule of [...loadRules(skillRules), ...repoRules]) {
    byId.set(rule.id, rule);
  }
  // The working tree against the merge base, so uncommitted work counts too.
  // Renames are found even when diff.renames is off, and names stay unquoted.
  const diff = execFileSync(
    "git",
    ["-C", repo, "-c", "core.quotepath=false", "diff", "--unified=0", "--no-color", "--no-ext-diff", "--find-renames", mergeBase, ...SKIP_GENERATED],
    { encoding: "utf8", maxBuffer: 64 * 1024 * 1024 }
  );
  // New files that are not staged yet are not in that diff: add each as a
  // diff from /dev/null. `git diff --no-index` exits 1 when files differ.
  const untracked = execFileSync(
    "git",
    ["-C", repo, "ls-files", "--others", "--exclude-standard", ...SKIP_GENERATED],
    { encoding: "utf8" }
  )
    .split("\n")
    .filter(Boolean)
    .map((file) => {
      try {
        execFileSync("git", ["-C", repo, "diff", "--no-index", "--unified=0", "--no-color", "/dev/null", file]);
        return "";
      } catch (error) {
        return error.stdout?.toString() ?? "";
      }
    });
  const rules = [...byId.values()];
  const result = run({
    rules,
    diff: [diff, ...untracked].join("\n"),
    exists: (path) => existsSync(join(repo, path)),
    visibility: repoVisibility(repo),
  });
  return { rules, mergeBase, result };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const { mergeBase, result } = collect({ repo, base, ci });
  console.log(JSON.stringify({ base, mergeBase, ...result }, null, 2));
  if (ci) {
    for (const line of annotations(result)) console.log(line);
    if (result.grep.length > 0) process.exitCode = 1;
  }
}
