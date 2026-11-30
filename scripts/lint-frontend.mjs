#!/usr/bin/env node
/**
 * Run a frontend ESLint config with a checked-in warning baseline.
 *
 * ESLint's max-warnings is a single package-wide ceiling: one new warning can
 * hide another warning disappearing elsewhere. This ratchet compares each
 * file/rule pair instead, so a new accessibility or security finding cannot
 * replace old debt. The baseline metadata carries the accountable owner and
 * expiry required for temporary debt.
 */
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { relative, resolve } from "node:path";
import { spawnSync } from "node:child_process";

const args = process.argv.slice(2);
const update = args.includes("--write-baseline");
const eslintArgs = [".", "--format", "json"];
const result = spawnSync("eslint", eslintArgs, { encoding: "utf8" });
if (result.error) {
  console.error(`Unable to run eslint: ${result.error.message}`);
  process.exit(1);
}

let reports;
try {
  reports = JSON.parse(result.stdout);
} catch {
  console.error(result.stdout || result.stderr || "ESLint did not return JSON output");
  process.exit(1);
}

const baselinePath = resolve("accessibility-baseline.json");
const findings = new Map();
const errors = [];
for (const report of reports) {
  for (const message of report.messages) {
    const key = `${relative(process.cwd(), report.filePath)}:${message.ruleId || "<config>"}`;
    if (message.severity === 2) errors.push({ key, message });
    if (message.severity === 1) findings.set(key, (findings.get(key) || 0) + 1);
  }
}

if (update) {
  const counts = Object.fromEntries([...findings.entries()].sort(([a], [b]) => a.localeCompare(b)));
  writeFileSync(
    baselinePath,
    `${JSON.stringify({ owner: "frontend-platform", expires: "2026-12-31", counts }, null, 2)}\n`,
  );
  console.log(`Wrote ${findings.size} warning baselines to ${baselinePath}`);
  process.exit(errors.length ? 1 : 0);
}

if (!existsSync(baselinePath)) {
  console.error(`Missing ${baselinePath}; create it with --write-baseline after review.`);
  process.exit(1);
}
const baseline = JSON.parse(readFileSync(baselinePath, "utf8"));
if (baseline.owner !== "frontend-platform" || baseline.expires !== "2026-12-31") {
  console.error(`${baselinePath} must name owner frontend-platform and expiry 2026-12-31`);
  process.exit(1);
}
if (new Date(`${baseline.expires}T23:59:59Z`) < new Date()) {
  console.error(`${baselinePath} expired on ${baseline.expires}; reduce the debt or renew it explicitly`);
  process.exit(1);
}

const newWarnings = [];
for (const [key, count] of findings) {
  if (count > (baseline.counts[key] || 0)) {
    newWarnings.push(`${key}: ${count} findings (baseline ${baseline.counts[key] || 0})`);
  }
}
// A decrease must be recorded in the same PR. Merely logging it leaves the
// old allowance available for a later PR to reintroduce cleared warning debt.
const staleBaselines = [];
for (const [key, count] of Object.entries(baseline.counts)) {
  const actual = findings.get(key) || 0;
  if (actual < count) {
    staleBaselines.push(`${key}: ${actual} findings (baseline ${count})`);
  }
}

for (const { key, message } of errors) {
  console.error(`${key}:${message.line}:${message.column} ${message.message}`);
}
for (const warning of newWarnings) console.error(`new warning: ${warning}`);
for (const stale of staleBaselines) console.error(`stale baseline: ${stale}`);
if (staleBaselines.length) {
  console.error("Reduce cleared warning allowances with npm run lint -- --write-baseline and review the diff.");
}
if (errors.length || newWarnings.length || staleBaselines.length) process.exit(1);
console.log(`Frontend ESLint clean; ${findings.size} baselined warning groups remain.`);
