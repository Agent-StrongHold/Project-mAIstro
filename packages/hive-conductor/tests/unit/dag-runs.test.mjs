/**
 * Unit tests for canonical Run inspection & cancel helpers (`lib/dagRuns.ts`, #1036).
 *
 * Uses Node's built-in `module.registerHooks` so tests execute the real
 * TypeScript module directly under `node --test` (no mocks hiding regressions).
 */
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { createRequire, registerHooks } from "node:module";
import { dirname, resolve } from "node:path";
import { describe, it } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const _require = createRequire(
  resolve(dirname(fileURLToPath(import.meta.url)), "../../frontend/package.json"),
);
const ts = _require("typescript");

registerHooks({
  resolve(specifier, context, nextResolve) {
    if (
      (specifier.startsWith("./") || specifier.startsWith("../")) &&
      context.parentURL &&
      !specifier.endsWith(".ts") &&
      !specifier.endsWith(".js")
    ) {
      const parentDir = dirname(fileURLToPath(context.parentURL));
      const tsCandidate = resolve(parentDir, `${specifier}.ts`);
      if (existsSync(tsCandidate)) {
        return { url: pathToFileURL(tsCandidate).href, shortCircuit: true };
      }
    }
    return nextResolve(specifier, context);
  },
  load(url, context, nextLoad) {
    if (url.endsWith(".ts")) {
      const source = readFileSync(fileURLToPath(url), "utf8").replaceAll(
        "import.meta.env",
        "({ DEV: false })",
      );
      const transpiled = ts.transpileModule(source, {
        fileName: fileURLToPath(url),
        compilerOptions: {
          module: ts.ModuleKind.ESNext,
          target: ts.ScriptTarget.ES2022,
          verbatimModuleSyntax: false,
        },
      });
      return { format: "module", source: transpiled.outputText, shortCircuit: true };
    }
    return nextLoad(url, context);
  },
});

// Minimal browser globals expected by `lib/api.ts` telemetry helpers.
if (typeof globalThis.window === "undefined") {
  globalThis.window = { location: { pathname: "/dag-runs" } };
}

const dagRuns = await import("../../frontend/src/lib/dagRuns.ts");
const { ApiError } = await import("../../frontend/src/lib/api.ts");

describe("lib/dagRuns status truthfulness and cancellability (#1036)", () => {
  it("allows cancellation only for the five canonical nonterminal states", () => {
    for (const status of ["created", "queued", "running", "waiting", "paused", "RUNNING"]) {
      assert.equal(dagRuns.runIsCancellable(status), true, `expected ${status} cancellable`);
    }
    for (const status of ["completed", "failed", "cancelled", "timed_out", "", null, undefined, "weird"]) {
      assert.equal(dagRuns.runIsCancellable(status), false, `expected ${String(status)} non-cancellable`);
    }
  });

  it("refuses cancellation on noncanonical or read-only rows even when status looks active", () => {
    assert.equal(dagRuns.runIsCancellable("running", { noncanonical: true }), false);
    assert.equal(dagRuns.runIsCancellable("waiting", { readOnly: true }), false);
    assert.equal(dagRuns.runIsCancellable("running", { noncanonical: false, readOnly: false }), true);
  });

  it("renders missing or blank status truthfully as 'Status not recorded'", () => {
    assert.equal(dagRuns.describeRunStatus(undefined), "Status not recorded");
    assert.equal(dagRuns.describeRunStatus(null), "Status not recorded");
    assert.equal(dagRuns.describeRunStatus("   "), "Status not recorded");
    assert.equal(dagRuns.describeRunStatus("WAITING"), "waiting");
  });

  it("distinguishes every status_authority provenance chip truthfully", () => {
    assert.deepEqual(dagRuns.describeStatusAuthority("canonical"), {
      label: "canonical",
      tone: "canonical",
      readOnly: false,
    });
    assert.deepEqual(dagRuns.describeStatusAuthority("projection_only"), {
      label: "projection-only (read-only)",
      tone: "muted",
      readOnly: true,
    });
    assert.deepEqual(dagRuns.describeStatusAuthority("canonical_absent"), {
      label: "canonical absent (read-only)",
      tone: "warning",
      readOnly: true,
    });
    assert.deepEqual(dagRuns.describeStatusAuthority("cross_workspace_link"), {
      label: "cross-workspace link (read-only)",
      tone: "warning",
      readOnly: true,
    });
    assert.deepEqual(dagRuns.describeStatusAuthority("reader_unavailable"), {
      label: "reader unavailable — stale",
      tone: "warning",
      readOnly: true,
    });
    // Never fabricates "canonical" when backend provenance and canonical evidence are omitted.
    assert.equal(dagRuns.describeStatusAuthority(undefined).label, "unverified");
    assert.equal(dagRuns.describeStatusAuthority(undefined, false, true).label, "canonical");
    assert.equal(dagRuns.describeStatusAuthority(undefined, true, true).readOnly, true);
  });

  it("projects truthful #1242 cancel receipts without collapsing pending stops", () => {
    assert.deepEqual(
      dagRuns.describeCancelReceipt({
        run_id: "r1",
        status: "cancelled",
        cancelled: true,
        stop_confirmed: true,
        disposition: "stop_confirmed",
        cause: "requested",
        diagnosis: "stopped locally",
        attempts: [],
      }),
      { message: "Cancellation confirmed.", isPending: false },
    );

    const pending = dagRuns.describeCancelReceipt({
      run_id: "r2",
      status: "cancelled",
      cancelled: true,
      stop_confirmed: false,
      disposition: "stop_pending",
      cause: "requested",
      diagnosis: "attempt leased by remote worker",
      attempts: [],
    });
    assert.equal(pending.isPending, true);
    assert.match(pending.message, /physical stop pending/i);
    assert.match(pending.message, /remote worker/i);

    const won = dagRuns.describeCancelReceipt({
      run_id: "r3",
      status: "completed",
      cancelled: false,
      stop_confirmed: true,
      disposition: "completion_won",
      cause: "requested",
      diagnosis: "run completed before fence",
      attempts: [],
    });
    assert.equal(won.isPending, false);
    assert.match(won.message, /already settled as completed/i);
  });

  it("formats canonical Run/NodeRun/Attempt durations cleanly", () => {
    assert.equal(dagRuns.formatDurationSeconds(null, null), "—");
    assert.equal(dagRuns.formatDurationSeconds(1000, null), "in progress");
    assert.equal(dagRuns.formatDurationSeconds(1000, 1000.45), "450ms");
    assert.equal(dagRuns.formatDurationSeconds(1000, 1012.5), "12.5s");
    assert.equal(dagRuns.formatDurationSeconds(1000, 1125), "2m 5s");
  });

  it("filters runs accurately by status and noncanonical flag", () => {
    const base = {
      id: "r",
      user_id: "u",
      started_at: 1,
      finished_at: null,
      event_count: 0,
      node_states: {},
    };
    assert.equal(dagRuns.matchesStatusFilter({ ...base, status: "waiting" }, "active"), true);
    assert.equal(dagRuns.matchesStatusFilter({ ...base, status: "completed" }, "active"), false);
    assert.equal(dagRuns.matchesStatusFilter({ ...base, status: "timed_out" }, "failed"), true);
    assert.equal(
      dagRuns.matchesStatusFilter({ ...base, status: "completed", noncanonical: true }, "noncanonical"),
      true,
    );
    assert.equal(
      dagRuns.matchesStatusFilter({ ...base, status: "completed", noncanonical: false }, "noncanonical"),
      false,
    );
  });
});

describe("lib/dagRuns typed API client calls (#1036)", () => {
  it("posts cancel through /v1/dag-runs/{id}/cancel and returns typed receipt", async () => {
    const calls = [];
    const originalFetch = globalThis.fetch;
    globalThis.fetch = async (url, init) => {
      calls.push({ url, init });
      return new Response(
        JSON.stringify({
          run_id: "run-1036",
          status: "cancelled",
          cancelled: true,
          stop_confirmed: true,
          disposition: "stop_confirmed",
          cause: "requested",
          diagnosis: "stopped",
          attempts: [],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    };
    try {
      const receipt = await dagRuns.cancelDagRun("run-1036");
      assert.equal(calls.length, 1);
      assert.equal(calls[0].url, "/v1/dag-runs/run-1036/cancel");
      assert.equal(calls[0].init.method, "POST");
      assert.equal(calls[0].init.credentials, "same-origin");
      assert.equal(receipt.run_id, "run-1036");
      assert.equal(receipt.stop_confirmed, true);
      assert.equal(receipt.disposition, "stop_confirmed");
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("surfaces 404 peer/foreign refusal and 503 spine-unavailable as ApiError", async () => {
    const originalFetch = globalThis.fetch;
    try {
      for (const [status, detail] of [
        [404, "run not found"],
        [503, "canonical execution spine unavailable"],
      ]) {
        globalThis.fetch = async () =>
          new Response(JSON.stringify({ detail }), {
            status,
            headers: { "Content-Type": "application/json" },
          });
        await assert.rejects(
          () => dagRuns.cancelDagRun("run-refused"),
          (err) => {
            assert.ok(err instanceof ApiError);
            assert.equal(err.status, status);
            assert.equal(err.message, detail);
            return true;
          },
        );
      }
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});
