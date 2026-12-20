// core.shell boundary gate tests (issue #2862).
//
// scripts/check-shell-boundary.mjs makes a shell import of package UI a
// build error. These tests pin its actual decision procedure on fixture
// trees — resolution against the importing file's directory, the single
// sanctioned seam, and package-internal imports — so the gate cannot rot
// into a convention. Run with: node --test tests/ci/shell-boundary.test.cjs
// (wired into the CI step that already runs node --test).
const { test } = require("node:test");
const assert = require("node:assert");
const { execFileSync } = require("node:child_process");
const { mkdtempSync, mkdirSync, writeFileSync, rmSync } = require("node:fs");
const { tmpdir } = require("node:os");
const { join } = require("node:path");

const SCRIPT = join(__dirname, "..", "..", "packages", "hive-conductor", "frontend", "scripts", "check-shell-boundary.mjs");

function makeTree(files) {
  const root = mkdtempSync(join(tmpdir(), "shell-boundary-"));
  mkdirSync(join(root, "src"), { recursive: true });
  for (const [rel, content] of Object.entries(files)) {
    const full = join(root, rel);
    mkdirSync(join(full, ".."), { recursive: true });
    writeFileSync(full, content);
  }
  return root;
}

function run(root) {
  try {
    const stdout = execFileSync("node", [SCRIPT, root], { encoding: "utf8" });
    return { code: 0, stdout };
  } catch (err) {
    return { code: err.status ?? 1, stdout: String(err.stdout ?? "") + String(err.stderr ?? "") };
  }
}

test("clean shell tree passes", () => {
  const root = makeTree({
    "src/pages/Home.tsx": 'import { apiGet } from "../lib/api";\nexport const x = apiGet;\n',
    "src/lib/api.ts": "export const apiGet = 1;\n",
    "src/packageRegistry.ts": 'import { lazy } from "react";\nexport const c = lazy(() => import("./packages/canvas/DesignStudio"));\n',
    "src/packages/canvas/DesignStudio.tsx": 'import { apiGet } from "../../lib/api";\nimport { helper } from "./lib/helper";\nexport default apiGet && helper;\n',
    "src/packages/canvas/lib/helper.ts": "export const helper = 1;\n",
  });
  try {
    const result = run(root);
    assert.equal(result.code, 0, `expected clean pass, got: ${result.stdout}`);
    assert.match(result.stdout, /boundary ok/);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test("a shell file importing package UI fails the build", () => {
  const root = makeTree({
    "src/pages/Home.tsx": 'import DesignStudio from "../packages/canvas/DesignStudio";\nexport default DesignStudio;\n',
    "src/packages/canvas/DesignStudio.tsx": "export default 1;\n",
  });
  try {
    const result = run(root);
    assert.equal(result.code, 1);
    assert.match(result.stdout, /core\.shell boundary violation/);
    assert.match(result.stdout, /src\/pages\/Home\.tsx imports "\.\.\/packages\/canvas\/DesignStudio"/);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test("a shell file importing package UI via dynamic import() fails", () => {
  const root = makeTree({
    "src/App.tsx": 'export const y = () => import("./packages/canvas/DeckBuilder");\n',
    "src/packages/canvas/DeckBuilder.tsx": "export default 1;\n",
  });
  try {
    const result = run(root);
    assert.equal(result.code, 1);
    assert.match(result.stdout, /import\("\.\/packages\/canvas\/DeckBuilder"\)|imports "\.\/packages\/canvas\/DeckBuilder"/);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test("a relative specifier that does not resolve into src/packages is not a violation", () => {
  // `./packages/x` from src/pages/ resolves to src/pages/packages/x — the
  // gate resolves like the bundler, not by string matching.
  const root = makeTree({
    "src/pages/Home.tsx": 'export const y = () => import("./packages/nowhere");\n',
  });
  try {
    const result = run(root);
    assert.equal(result.code, 0, `unexpected violation: ${result.stdout}`);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test("package-internal imports never violate, and the seam is exempt", () => {
  const root = makeTree({
    "src/packageRegistry.ts": 'export const c = () => import("./packages/canvas/DeckBuilder");\n',
    "src/packages/canvas/DeckBuilder.tsx": 'import { h } from "./lib/h";\nexport const d = h;\n',
    "src/packages/canvas/lib/h.ts": 'export const h = () => import("../other");\n',
    "src/packages/other.ts": "export const o = 1;\n",
  });
  try {
    const result = run(root);
    assert.equal(result.code, 0, `unexpected violation: ${result.stdout}`);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});
