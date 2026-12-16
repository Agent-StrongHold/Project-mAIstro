#!/usr/bin/env node
/**
 * core.shell boundary gate (issue #2862 DoD: "the boundary enforced by a
 * failing build when violated").
 *
 * The Workshop shell (`packages/hive-conductor/frontend/src`, minus the
 * package-contributed tree and its single sanctioned seam) must not import
 * package UI. Package surfaces live under `src/packages/<id>/` and reach the
 * shell only through `src/packageRegistry.ts`, which attaches their lazy
 * loaders. Anything else importing `src/packages/**` compiles package code
 * into the shell's eager graph and fails this gate — wired into
 * `npm run build` and `npm run lint`, and covered by
 * tests/ci/shell-boundary.test.cjs (node --test).
 *
 * Usage: node scripts/check-shell-boundary.mjs [rootDir]
 *   rootDir defaults to the frontend package root (a directory containing
 *   src/). Exits 0 clean, 1 with a violation list on stderr.
 */
import { readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, isAbsolute, join, relative, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(process.cwd(), process.argv[2] ?? ".");
const srcDir = isAbsolute(process.argv[2] ?? "")
  ? resolve(process.argv[2], "src")
  : join(root, "src");

const allowedRoot = join(srcDir, "packages");
const seamFile = resolve(srcDir, "packageRegistry.ts");

function* walk(dir) {
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    const st = statSync(full);
    if (st.isDirectory()) yield* walk(full);
    else if (/\.(ts|tsx)$/.test(entry)) yield full;
  }
}

// Import specifiers from a module's source: static imports/re-exports,
// dynamic import(), and require(). String-concatenated specifiers cannot
// resolve and are intentionally invisible to a static gate.
function importSpecifiers(source) {
  const specs = [];
  const patterns = [
    /\bimport\s+(?:type\s+)?[^;'"]*?\bfrom\s*["']([^"']+)["']/g,
    /\bimport\s*["']([^"']+)["']/g,
    /\bimport\s*\(\s*["']([^"']+)["']\s*\)/g,
    /\bexport\s+[^;'"]*?\bfrom\s*["']([^"']+)["']/g,
    /\brequire\s*\(\s*["']([^"']+)["']\s*\)/g,
  ];
  for (const re of patterns) {
    for (const match of source.matchAll(re)) specs.push(match[1]);
  }
  return specs;
}

function resolvesIntoPackages(fromFile, spec) {
  if (!spec.startsWith(".")) return false; // bare specifier / alias — not src/packages
  const target = resolve(dirname(fromFile), spec);
  const rel = relative(allowedRoot, target);
  // Inside packages/ iff the relative path does not climb out with ../
  return rel !== "" && !rel.startsWith(`..${sep}`) && !isAbsolute(rel);
}

const violations = [];
for (const file of walk(srcDir)) {
  if (file === seamFile) continue; // the one sanctioned seam
  if (file.startsWith(allowedRoot + sep)) continue; // package-internal imports are fine
  const source = readFileSync(file, "utf8");
  for (const spec of importSpecifiers(source)) {
    if (resolvesIntoPackages(file, spec)) {
      violations.push(`${relative(root, file)} imports "${spec}"`);
    }
  }
}

if (violations.length > 0) {
  console.error(
    [
      "core.shell boundary violation (issue #2862): shell code imports package UI.",
      "Package surfaces under src/packages/** reach the shell only through",
      "src/packageRegistry.ts. Violations:",
      ...violations.map((v) => `  - ${v}`),
    ].join("\n"),
  );
  process.exit(1);
}
console.log("core.shell boundary ok: no shell file imports src/packages/** outside packageRegistry.ts");
