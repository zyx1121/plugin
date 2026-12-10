import { describe, expect, test } from "bun:test";
import { readdirSync, statSync } from "node:fs";
import { join } from "node:path";

const SCRIPTS_DIR = join(import.meta.dir, "..", "..", "scripts");

describe("utils scripts", () => {
  test("every script is executable, since the server spawns it directly", () => {
    const scripts = readdirSync(SCRIPTS_DIR).filter((name) => /\.(py|sh)$/.test(name));
    const notExecutable = scripts.filter((name) => (statSync(join(SCRIPTS_DIR, name)).mode & 0o111) === 0);

    expect(scripts.length).toBeGreaterThan(0);
    expect(notExecutable, "run git update-index --chmod=+x on these").toEqual([]);
  });
});
