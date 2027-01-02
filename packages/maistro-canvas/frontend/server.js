import express from "express";
import cors from "cors";
import rateLimit from "express-rate-limit";
import pg from "pg";
import { resolveSecurityConfig, isOriginAllowed, requireToken } from "./server/security.js";
import {
  createHandoffStore,
  handoffLink,
  HANDOFF_EXPIRED,
  HANDOFF_ORIGIN_MISMATCH,
} from "./server/handoff.js";

const { Pool } = pg;
const pool = new Pool({
  host: process.env.CANVAS_DB_HOST || "127.0.0.1",  // DevSkim: ignore DS162092 until 2027-12-31
  port: Number(process.env.CANVAS_DB_PORT || 5440),
  user: process.env.CANVAS_DB_USER || "canvas",
  password: process.env.CANVAS_DB_PASSWORD || "",
  database: process.env.CANVAS_DB_NAME || "canvas_studio",
});

const security = resolveSecurityConfig();

const handoffs = createHandoffStore();

const app = express();
app.use(cors({ origin: (o, cb) => cb(null, isOriginAllowed(o, security.origins)), credentials: true }));
app.use(express.json({ limit: security.bodyLimit }));
// Every /api route touches the database, the filesystem, or an upstream
// service; none of them should be reachable at an unbounded rate from one
// client. Generous for a studio session, hostile to a loop.
app.use(
  "/api",
  rateLimit({
    windowMs: 60_000,
    limit: security.apiRateLimitPerMinute,
    standardHeaders: "draft-8",
    legacyHeaders: false,
  }),
);

// No credential this server issues may reach a third party through a header
// the browser adds on its own. `Referer` is the one that does that by default,
// and a Canvas page links out (asset hosts, docs), so the policy is set for
// every response rather than per-route (#372).
app.use((req, res, next) => {
  res.set("Referrer-Policy", "no-referrer");
  next();
});

// Unauthenticated on purpose: the handoff code IS the credential being
// presented, so requiring one to redeem it would be circular. It is safe to
// leave open because the code is single-use, expires in two minutes, and is
// bound to the origin it was minted for — and because the response says
// nothing a guesser can use (see the store's UNKNOWN reason).
//
// Mounted BEFORE the /api token guard so the redeem itself is reachable.
app.post("/api/handoff/redeem", (req, res) => {
  // A credential must never be cached by a proxy or the browser's bfcache.
  res.set("Cache-Control", "no-store");
  const result = handoffs.redeem(req.body?.code, { origin: req.get("origin") });
  if (result.ok) {
    // The code is deliberately absent from this log line. A code in a log is
    // the same exposure the URL fragment was.
    console.log("Canvas handoff redeemed; session issued");
    return res.json({ token: result.token, expiresAt: result.expiresAt });
  }
  // 401 for every rejection, with the reason only as a recovery hint. The
  // status code must not distinguish "never existed" from "already used".
  return res.status(401).json({
    error: "handoff_rejected",
    reason: result.reason,
    recovery:
      result.reason === HANDOFF_EXPIRED
        ? "This link has expired. Ask the operator for a fresh one."
        : result.reason === HANDOFF_ORIGIN_MISMATCH
          ? "This link was issued for a different Canvas deployment."
          : "This link has already been used, or is not valid. Ask the operator for a fresh one.",
  });
});

app.use("/api", requireToken(security, handoffs));

function safeKey(key) {
  return (key || "untitled").replace(/[^a-zA-Z0-9_-]/g, "_").slice(0, 80);
}

app.post("/api/books/:key", async (req, res) => {
  const key = safeKey(req.params.key);
  const payload = { ...req.body, savedAt: new Date().toISOString() };
  try {
    await pool.query(
      `INSERT INTO books (key, data, updated_at) VALUES ($1, $2, now())
       ON CONFLICT (key) DO UPDATE SET data = $2, updated_at = now()`,
      [key, JSON.stringify(payload)]
    );
    res.json({ ok: true, savedAt: payload.savedAt });
  } catch (e) {
    console.error("Save error:", e.message);
    res.status(500).json({ error: e.message });
  }
});

app.get("/api/books/:key", async (req, res) => {
  const key = safeKey(req.params.key);
  try {
    const { rows } = await pool.query("SELECT data FROM books WHERE key = $1", [key]);
    if (rows.length === 0) return res.status(404).json({ error: "not found" });
    res.json(rows[0].data);
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});

app.get("/api/books", async (_req, res) => {
  try {
    const { rows } = await pool.query(
      "SELECT key, data->>'savedAt' as saved_at, data->>'step' as step, data->'bookSpec'->>'title' as title, data->'bookSpec'->>'premise' as premise FROM books ORDER BY updated_at DESC"
    );
    const results = rows.map((r) => ({
      key: r.key,
      title: r.title || r.premise?.slice(0, 40) || r.key,
      step: r.step,
      bookSpec: { title: r.title, premise: r.premise },
      savedAt: r.saved_at,
    }));
    res.json(results);
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});

app.delete("/api/books/:key", async (req, res) => {
  const key = safeKey(req.params.key);
  try {
    await pool.query("DELETE FROM books WHERE key = $1", [key]);
    res.json({ ok: true });
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});

app.delete("/api/books", async (_req, res) => {
  if (!security.allowTruncate) {
    return res.status(403).json({ error: "bulk delete disabled; set CANVAS_ALLOW_TRUNCATE=true" });
  }
  try {
    await pool.query("TRUNCATE books");
    res.json({ ok: true });
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});

// ── Templates ─────────────────────────────────────────────────────────────

app.get("/api/templates", async (_req, res) => {
  try {
    const { rows } = await pool.query("SELECT key, data FROM templates ORDER BY updated_at DESC");
    res.json(rows.map((r) => ({ key: r.key, ...r.data })));
  } catch (e) { res.status(500).json({ error: e.message }); }
});

app.post("/api/templates/:key", async (req, res) => {
  const key = safeKey(req.params.key);
  try {
    await pool.query(
      `INSERT INTO templates (key, data, updated_at) VALUES ($1, $2, now())
       ON CONFLICT (key) DO UPDATE SET data = $2, updated_at = now()`,
      [key, JSON.stringify(req.body)]
    );
    res.json({ ok: true });
  } catch (e) { res.status(500).json({ error: e.message }); }
});

app.delete("/api/templates/:key", async (req, res) => {
  try {
    await pool.query("DELETE FROM templates WHERE key = $1", [safeKey(req.params.key)]);
    res.json({ ok: true });
  } catch (e) { res.status(500).json({ error: e.message }); }
});

// ── Characters ─────────────────────────────────────────────────────────────

app.get("/api/characters", async (_req, res) => {
  try {
    const { rows } = await pool.query("SELECT key, data FROM characters ORDER BY updated_at DESC");
    res.json(rows.map((r) => ({ key: r.key, ...r.data })));
  } catch (e) { res.status(500).json({ error: e.message }); }
});

app.get("/api/characters/:key", async (req, res) => {
  try {
    const { rows } = await pool.query("SELECT data FROM characters WHERE key = $1", [safeKey(req.params.key)]);
    if (rows.length === 0) return res.status(404).json({ error: "not found" });
    res.json(rows[0].data);
  } catch (e) { res.status(500).json({ error: e.message }); }
});

app.post("/api/characters/:key", async (req, res) => {
  const key = safeKey(req.params.key);
  try {
    await pool.query(
      `INSERT INTO characters (key, data, updated_at) VALUES ($1, $2, now())
       ON CONFLICT (key) DO UPDATE SET data = $2, updated_at = now()`,
      [key, JSON.stringify({ ...req.body, savedAt: new Date().toISOString() })]
    );
    res.json({ ok: true });
  } catch (e) { res.status(500).json({ error: e.message }); }
});

app.delete("/api/characters/:key", async (req, res) => {
  try {
    await pool.query("DELETE FROM characters WHERE key = $1", [safeKey(req.params.key)]);
    res.json({ ok: true });
  } catch (e) { res.status(500).json({ error: e.message }); }
});

// ── Lulu Print-on-Demand ─────────────────────────────────────────────────
// The Lulu client runs as a separate Python service at LULU_SERVICE_URL.
// See server/lulu/ for the Python implementation.

const LULU_SERVICE_URL = process.env.LULU_SERVICE_URL || "http://localhost:8260";  // DevSkim: ignore DS162092 until 2027-12-31; ignore DS137138 until 2027-12-31

app.get("/api/print/packages", async (_req, res) => {
  try {
    const r = await fetch(`${LULU_SERVICE_URL}/packages`);
    if (!r.ok) throw new Error(`Lulu service ${r.status}`);
    res.json(await r.json());
  } catch (e) {
    res.status(502).json({ error: e.message });
  }
});

app.get("/api/print/shipping-cost", async (req, res) => {
  try {
    const params = new URLSearchParams(req.query).toString();
    const r = await fetch(`${LULU_SERVICE_URL}/shipping-cost?${params}`);
    if (!r.ok) throw new Error(`Lulu service ${r.status}`);
    res.json(await r.json());
  } catch (e) {
    res.status(502).json({ error: e.message });
  }
});

app.post("/api/print/order", async (req, res) => {
  try {
    const r = await fetch(`${LULU_SERVICE_URL}/order`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(req.body),
    });
    if (!r.ok) {
      const err = await r.json().catch(() => ({}));
      throw new Error(err.detail || `Lulu service ${r.status}`);
    }
    res.json(await r.json());
  } catch (e) {
    res.status(502).json({ error: e.message });
  }
});

app.get("/api/print/orders", async (_req, res) => {
  try {
    const r = await fetch(`${LULU_SERVICE_URL}/orders`);
    if (!r.ok) throw new Error(`Lulu service ${r.status}`);
    res.json(await r.json());
  } catch (e) {
    res.status(502).json({ error: e.message });
  }
});

// An order id is a path segment of an upstream request: only an identifier
// shape is forwarded, and it is encoded so it cannot carry a second segment.
const ORDER_ID = /^[A-Za-z0-9_-]{1,64}$/;
function orderId(req, res) {
  const id = String(req.params.id || "");
  if (!ORDER_ID.test(id)) {
    res.status(400).json({ error: "invalid order id" });
    return null;
  }
  return encodeURIComponent(id);
}

app.get("/api/print/orders/:id", async (req, res) => {
  const id = orderId(req, res);
  if (id === null) return;
  try {
    const r = await fetch(`${LULU_SERVICE_URL}/orders/${id}`);
    if (!r.ok) throw new Error(`Lulu service ${r.status}`);
    res.json(await r.json());
  } catch (e) {
    res.status(502).json({ error: e.message });
  }
});

app.post("/api/print/orders/:id/cancel", async (req, res) => {
  const id = orderId(req, res);
  if (id === null) return;
  try {
    const r = await fetch(`${LULU_SERVICE_URL}/orders/${id}/cancel`, { method: "POST" });
    if (!r.ok) throw new Error(`Lulu service ${r.status}`);
    res.json(await r.json());
  } catch (e) {
    res.status(502).json({ error: e.message });
  }
});

app.get("/api/print/health", async (_req, res) => {
  try {
    const r = await fetch(`${LULU_SERVICE_URL}/health`, { signal: AbortSignal.timeout(3000) });
    res.json(await r.json());
  } catch {
    res.json({ configured: false, healthy: false });
  }
});

const PORT = Number(process.env.CANVAS_PORT || 5174);

// ── Generation Attempts (training data) ──────────────────────────────────

app.post("/api/generation-attempts", async (req, res) => {
  const { book_key, scene_id, layer_id, attempt_type, prompt, model_id, quality, verdict, data } = req.body;
  if (!book_key || !scene_id || !layer_id || !attempt_type) {
    return res.status(400).json({ error: "book_key, scene_id, layer_id, attempt_type required" });
  }
  try {
    const { rows } = await pool.query(
      `INSERT INTO generation_attempts (book_key, scene_id, layer_id, attempt_type, prompt, model_id, quality, verdict, data)
       VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9) RETURNING id, created_at`,
      [book_key, scene_id, layer_id, attempt_type, prompt || "", model_id || null, quality || "draft", verdict || "pending", JSON.stringify(data || {})]
    );
    res.json({ ok: true, id: rows[0].id, created_at: rows[0].created_at });
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});

app.patch("/api/generation-attempts/:id/verdict", async (req, res) => {
  const { verdict } = req.body;
  if (!verdict) return res.status(400).json({ error: "verdict required" });
  try {
    const { rowCount } = await pool.query(
      "UPDATE generation_attempts SET verdict = $1 WHERE id = $2", [verdict, req.params.id]
    );
    if (rowCount === 0) return res.status(404).json({ error: "not found" });
    res.json({ ok: true });
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});

app.get("/api/generation-attempts", async (req, res) => {
  const { book_key, scene_id } = req.query;
  try {
    const clauses = [];
    const params = [];
    if (book_key) { params.push(book_key); clauses.push(`book_key = $${params.length}`); }
    if (scene_id) { params.push(scene_id); clauses.push(`scene_id = $${params.length}`); }
    const where = clauses.length ? `WHERE ${clauses.join(" AND ")}` : "";
    const { rows } = await pool.query(
      `SELECT id, book_key, scene_id, layer_id, attempt_type, prompt, model_id, quality, verdict, created_at FROM generation_attempts ${where} ORDER BY id DESC LIMIT 500`, params
    );
    res.json(rows);
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});

// ── Page Layout Versions (training data) ──────────────────────────────────

app.post("/api/layout-versions", async (req, res) => {
  const { book_key, scene_id, layout, diff } = req.body;
  if (!book_key || !scene_id || !layout) {
    return res.status(400).json({ error: "book_key, scene_id, layout required" });
  }
  try {
    const { rows: prev } = await pool.query(
      "SELECT version FROM page_layout_versions WHERE book_key = $1 AND scene_id = $2 ORDER BY version DESC LIMIT 1",
      [book_key, scene_id]
    );
    const version = prev.length > 0 ? prev[0].version + 1 : 1;
    const { rows } = await pool.query(
      `INSERT INTO page_layout_versions (book_key, scene_id, version, layout, diff) VALUES ($1,$2,$3,$4,$5) RETURNING id, version, created_at`,
      [book_key, scene_id, version, JSON.stringify(layout), diff ? JSON.stringify(diff) : null]
    );
    res.json({ ok: true, id: rows[0].id, version: rows[0].version, created_at: rows[0].created_at });
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});

app.get("/api/layout-versions", async (req, res) => {
  const { book_key, scene_id } = req.query;
  try {
    const clauses = [];
    const params = [];
    if (book_key) { params.push(book_key); clauses.push(`book_key = $${params.length}`); }
    if (scene_id) { params.push(scene_id); clauses.push(`scene_id = $${params.length}`); }
    const where = clauses.length ? `WHERE ${clauses.join(" AND ")}` : "";
    const { rows } = await pool.query(
      `SELECT id, book_key, scene_id, version, layout, diff, created_at FROM page_layout_versions ${where} ORDER BY id DESC LIMIT 200`, params
    );
    res.json(rows);
  } catch (e) {
    res.status(500).json({ error: e.message });
  }
});

// ── PDF Export ────────────────────────────────────────────────────────────

import { execFile } from "child_process";
import { mkdtemp, rmdir, stat } from "fs/promises";
import { join } from "path";
import { tmpdir } from "os";

const EXPORT_SCRIPT = join(import.meta.dirname, "server", "export_book.py");

// /api/export spawns a python3 process per request with a caller-supplied page
// list and a 100MB stdout buffer. Without a cap, one client can hold the box's
// entire CPU and memory budget: N concurrent requests => N python processes.
let activeExports = 0;

app.post("/api/export", async (req, res) => {
  const { mode, title, author, product_id, pages, front_cover, back_cover } = req.body;
  if (!pages?.length) return res.status(400).json({ error: "pages required" });
  if (pages.length > security.maxExportPages) {
    return res.status(413).json({
      error: `too many pages: ${pages.length} > ${security.maxExportPages} (CANVAS_MAX_EXPORT_PAGES)`,
    });
  }
  if (activeExports >= security.maxConcurrentExports) {
    return res.status(503).json({ error: "export queue full, retry shortly" });
  }
  activeExports += 1;
  let released = false;
  let tmpDir;
  let childProcess = null;
  let streamStarted = false;

  const release = () => {
    if (released) return;
    released = true;
    activeExports -= 1;
    if (tmpDir) rmdir(tmpDir, { recursive: true }).catch(() => {});
  };

  // A disconnected client must not free the slot while its renderer is still
  // consuming CPU/memory. Kill the active renderer, but let execFile's exit
  // callback/catch path release the slot only after the process is actually
  // reaped. If rendering has already finished, either the file stream owns the
  // remaining lifetime or there is nothing left to hold.
  res.on("close", () => {
    if (childProcess && childProcess.exitCode === null && !childProcess.killed) {
      childProcess.kill("SIGKILL");
      return;
    }
    if (!streamStarted) release();
  });

  try {
    tmpDir = await mkdtemp(join(tmpdir(), "canvas-export-"));
    const payload = JSON.stringify({ mode: mode || "interior", title, author, product_id, pages, front_cover, back_cover, output_dir: tmpDir });

    await new Promise((resolve, reject) => {
      childProcess = execFile("python3", [EXPORT_SCRIPT], { maxBuffer: 100 * 1024 * 1024 }, (err, stdout, stderr) => {
        childProcess = null;
        if (err) return reject(stderr || err.message);
        try {
          const result = JSON.parse(stdout.trim());
          if (!result.ok) return reject(result.error || "export failed");
          resolve(result.path);
        } catch (e) { reject(e.message); }
      });
      childProcess.stdin.write(payload);
      childProcess.stdin.end();
    });

    // The response may have disappeared just as the child exited. There is no
    // stream to own cleanup in that case, so release now and do not touch the
    // destroyed socket.
    if (res.destroyed && !res.writableEnded) {
      release();
      return;
    }

    const pdfName = mode === "cover" ? "cover.pdf" : "interior.pdf";
    const pdfPath = join(tmpDir, pdfName);
    const pdfStat = await stat(pdfPath);

    res.setHeader("Content-Type", "application/pdf");
    res.setHeader("Content-Length", pdfStat.size);
    res.setHeader("Content-Disposition", `attachment; filename="${(title || "book").replace(/[^a-zA-Z0-9_-]/g, "_")}_${pdfName}"`);

    const { createReadStream } = await import("fs");
    const stream = createReadStream(pdfPath);
    streamStarted = true;
    // Once rendering is complete, the response stream owns the slot/tempdir.
    // 'close' covers both normal completion and a torn-down pipe.
    stream.on("close", release);
    stream.on("error", release);
    stream.pipe(res);
  } catch (e) {
    release();
    console.error("Export error:", e);
    if (!res.headersSent && !res.destroyed) {
      res.status(500).json({ error: typeof e === "string" ? e : e.message });
    }
  }
});

// ── LLM / Image proxy ──────────────────────────────────────────────────────
// SECURITY: the browser never holds provider credentials. Chat and image
// generation are forwarded to maistro-server, which admits a canvas.chat or
// canvas.image Run and crosses the governed Binding/Invocation boundary.
// This process holds MAISTRO_API_KEY only; it does not hold LiteLLM, Azure,
// or Gemini keys and does not call those providers.

const MAISTRO_SERVER_URL = (process.env.MAISTRO_SERVER_URL || "").replace(/\/$/, "");
const MAISTRO_API_KEY = process.env.MAISTRO_API_KEY || "";
const GENERATION_TIMEOUT_MS = (() => {
  const raw = process.env.MAISTRO_GENERATION_TIMEOUT_MS;
  if (raw === undefined || raw === "") return 120000;
  const parsed = Number(raw);
  if (!Number.isInteger(parsed) || parsed < 1) {
    throw new Error("MAISTRO_GENERATION_TIMEOUT_MS must be a positive integer");
  }
  return parsed;
})();

class GenerationOutcomeUnknown extends Error {
  constructor(cause) {
    super("Generation outcome unknown; automatic retry suppressed", { cause });
    this.timedOut = cause.name === "TimeoutError";
  }
}

function unknownGenerationResponse(res, error) {
  return res.status(error.timedOut ? 504 : 502).json({
    error: error.message,
    outcome: "unknown",
    retry_safe: false,
  });
}

async function forwardGeneration(path, body) {
  if (!MAISTRO_SERVER_URL || !MAISTRO_API_KEY) {
    const error = new Error("MAISTRO_SERVER_URL and MAISTRO_API_KEY are required");
    error.status = 503;
    throw error;
  }
  try {
    const response = await fetch(`${MAISTRO_SERVER_URL}${path}`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${MAISTRO_API_KEY}`,
      },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(GENERATION_TIMEOUT_MS),
    });
    const text = await response.text();
    let data = {};
    try { data = text ? JSON.parse(text) : {}; } catch { data = { error: text }; }
    return { ok: response.ok, status: response.status, data };
  } catch (cause) {
    throw new GenerationOutcomeUnknown(cause);
  }
}

async function settleGeneratedImage(forwarded) {
  if (!forwarded.ok || forwarded.data?.image || forwarded.status !== 202) return forwarded;
  const assetId = forwarded.data?.asset_id;
  const workspaceId = forwarded.data?.workspace_id;
  if (!assetId || !workspaceId) return forwarded;
  const deadline = Date.now() + 120000;
  while (Date.now() < deadline) {
    const assetResponse = await fetch(
      `${MAISTRO_SERVER_URL}/v2/canvas/generated-assets/${encodeURIComponent(assetId)}?workspace_id=${encodeURIComponent(workspaceId)}`,
      { headers: { Authorization: `Bearer ${MAISTRO_API_KEY}` }, signal: AbortSignal.timeout(15000) },
    );
    if (assetResponse.status === 200) {
      const asset = await assetResponse.json();
      const blob = await fetch(`${MAISTRO_SERVER_URL}${asset.image_url}`, {
        headers: { Authorization: `Bearer ${MAISTRO_API_KEY}` },
        signal: AbortSignal.timeout(15000),
      });
      if (!blob.ok) return { ok: false, status: blob.status, data: { error: "generated image bytes are unavailable" } };
      const bytes = Buffer.from(await blob.arrayBuffer());
      return {
        ok: true,
        status: 200,
        data: {
          image: `data:image/png;base64,${bytes.toString("base64")}`,
          run_id: asset.run_id,
          asset_id: asset.asset_id,
          revision: asset.revision,
        },
      };
    }
    if (assetResponse.status !== 404) {
      return { ok: false, status: assetResponse.status, data: { error: `generation ${assetResponse.status}` } };
    }
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  const error = new Error("Generation outcome unknown; automatic retry suppressed");
  error.name = "TimeoutError";
  throw new GenerationOutcomeUnknown(error);
}

function sendForwarded(res, forwarded) {
  if (!forwarded.ok) {
    const detail = forwarded.data?.detail;
    const message = typeof detail === "string"
      ? detail
      : detail?.message || forwarded.data?.error || `generation ${forwarded.status}`;
    return res.status(forwarded.status).json({ error: message, detail });
  }
  return res.json(forwarded.data);
}

app.post("/api/llm/chat", async (req, res) => {
  try {
    return sendForwarded(res, await forwardGeneration("/v2/canvas/chat", req.body || {}));
  } catch (error) {
    if (error instanceof GenerationOutcomeUnknown) return unknownGenerationResponse(res, error);
    return res.status(error.status || 502).json({ error: error.message });
  }
});

app.post("/api/llm/image", async (req, res) => {
  const body = req.body || {};
  if (!body.prompt) return res.status(400).json({ error: "prompt required" });
  try {
    return sendForwarded(res, await settleGeneratedImage(await forwardGeneration("/v2/canvas/image", body)));
  } catch (error) {
    if (error instanceof GenerationOutcomeUnknown) return unknownGenerationResponse(res, error);
    return res.status(error.status || 502).json({ error: error.message });
  }
});

app.post("/api/llm/pipeline-image", async (req, res) => {
  const body = { ...(req.body || {}) };
  if (!body.prompt) return res.status(400).json({ error: "prompt required" });
  // The governed image contract has no tier. Draft requests keep the
  // smaller canvas the old mini-deployment path used.
  if (body.tier === "draft" && !body.size) body.size = "512x512";
  delete body.tier;
  try {
    return sendForwarded(res, await settleGeneratedImage(await forwardGeneration("/v2/canvas/image", body)));
  } catch (error) {
    if (error instanceof GenerationOutcomeUnknown) return unknownGenerationResponse(res, error);
    return res.status(error.status || 502).json({ error: error.message });
  }
});

app.post("/api/llm/image-edit", async (_req, res) => {
  return res.status(501).json({
    error: "image edit is not available on the governed image gateway",
  });
});

// Bind loopback by default. The previous hardcoded "0.0.0.0" published a server
// that forwarded model work and spawned python3 on every interface of whatever
// machine ran it, with no authentication at all.
// resolveSecurityConfig() refuses to return a non-loopback host without a token.
app.listen(PORT, security.host, () => {
  console.log(`Canvas Studio API → Postgres :5440, listening on ${security.host}:${PORT}`);
  if (!security.exposed) return;
  // One link, printed once, to the operator's own terminal — not into a chat
  // window, a ticket, or a screenshot. It carries a two-minute single-use code
  // rather than CANVAS_API_TOKEN, so a link that leaks after it is used, or
  // after two minutes, is worth nothing (#372).
  const origin = security.origins[0] || `http://${security.host}:${PORT}`;  // DevSkim: ignore DS137138 until 2027-12-31
  const { code, expiresAt } = handoffs.mint({ origin });
  const seconds = Math.round((expiresAt - Date.now()) / 1000);
  console.log(`Open Canvas within ${seconds}s: ${handoffLink(origin, code)}`);
  console.log("That link admits one browser, once. It is not the API token.");
});
