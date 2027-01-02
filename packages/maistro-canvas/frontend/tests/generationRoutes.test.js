// @vitest-environment node
import { afterEach, describe, expect, it } from "vitest";
import { createServer } from "node:http";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { fileURLToPath } from "node:url";

const cleanup = [];
afterEach(async () => {
  for (const close of cleanup.splice(0).reverse()) await close();
});

async function listen(server) {
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  return server.address().port;
}

async function fixture(mode) {
  const calls = [];
  const upstream = createServer(async (req, res) => {
    let body = "";
    for await (const chunk of req) body += chunk;
    calls.push({ url: req.url, body, authorization: req.headers.authorization });
    if (mode === "disconnect") return req.socket.destroy();
    if (mode === "timeout") return;
    res.setHeader("Content-Type", "application/json");
    res.end(JSON.stringify(req.url.includes("/chat")
      ? { choices: [{ message: { content: "recorded" } }] }
      : { image: "data:image/png;base64,aW1hZ2U=" }));
  });
  const upstreamPort = await listen(upstream);
  cleanup.push(() => new Promise(resolve => {
    upstream.closeAllConnections();
    upstream.close(resolve);
  }));
  const reservation = createServer();
  const port = await listen(reservation);
  await new Promise(resolve => reservation.close(resolve));
  const child = spawn(process.execPath, ["server.js"], {
    cwd: fileURLToPath(new URL("..", import.meta.url)),
    env: {
      ...process.env,
      CANVAS_PORT: String(port), CANVAS_HOST: "127.0.0.1",
      CANVAS_API_TOKEN: "test-session", CANVAS_DB_PASSWORD: "",
      MAISTRO_SERVER_URL: `http://127.0.0.1:${upstreamPort}`,
      MAISTRO_API_KEY: "test-maistro",
      MAISTRO_GENERATION_TIMEOUT_MS: mode === "timeout" ? "200" : "120000",
      LITELLM_URL: "http://127.0.0.1:9", LITELLM_KEY: "should-not-be-used",
    },
    stdio: ["ignore", "pipe", "pipe"],
  });
  cleanup.push(async () => {
    if (child.exitCode !== null) return;
    const exited = once(child, "exit");
    child.kill();
    await exited;
  });
  await new Promise((resolve, reject) => {
    let output = "";
    const timer = setTimeout(() => reject(new Error(`Server startup: ${output}`)), 10000);
    child.stdout.on("data", chunk => {
      output += chunk;
      if (output.includes("listening on")) { clearTimeout(timer); resolve(); }
    });
    child.stderr.on("data", chunk => { output += chunk; });
    child.once("exit", code => { clearTimeout(timer); reject(new Error(`Server exit ${code}: ${output}`)); });
  });
  return {
    calls,
    post: (route, body, token = "test-session") => fetch(`http://127.0.0.1:${port}/api/llm/${route}`, {
      method: "POST", headers: {
        "Content-Type": "application/json",
        ...(token === null ? {} : { Authorization: `Bearer ${token}` }),
      },
      body: JSON.stringify(body), signal: AbortSignal.timeout(10000),
    }),
  };
}

describe("standalone generation routes forward to maistro-server", () => {
  it("refuses a missing session before contacting maistro-server", async () => {
    const { post, calls } = await fixture("success");
    expect((await post("chat", { messages: [] }, null)).status).toBe(401);
    expect(calls).toHaveLength(0);
  });

  it("forwards chat and image once and never calls a model gateway", async () => {
    const { post, calls } = await fixture("success");
    const chat = await post("chat", { messages: [{ role: "user", content: "hi" }], model: "fast" });
    expect(chat.status).toBe(200);
    expect(await chat.json()).toEqual({ choices: [{ message: { content: "recorded" } }] });
    const image = await post("image", { prompt: "fox", model_id: "flux" });
    expect(image.status).toBe(200);
    expect(await image.json()).toEqual({ image: "data:image/png;base64,aW1hZ2U=" });
    expect(calls.map(call => call.url)).toEqual(["/v2/canvas/chat", "/v2/canvas/image"]);
    expect(calls.every(call => call.authorization === "Bearer test-maistro")).toBe(true);
  });

  it("does not retry when the maistro-server response is lost", async () => {
    const { post, calls } = await fixture("disconnect");
    const response = await post("image", { prompt: "fox" });
    expect(calls).toHaveLength(1);
    expect(response.status).toBe(502);
    expect(await response.json()).toMatchObject({ outcome: "unknown", retry_safe: false });
  });

  it("does not retry chat, image, or pipeline-image when maistro-server times out", async () => {
    const { post, calls } = await fixture("timeout");
    for (const [route, body] of [
      ["chat", { messages: [{ role: "user", content: "hi" }] }],
      ["image", { prompt: "fox" }],
      ["pipeline-image", { prompt: "fox", tier: "draft" }],
    ]) {
      const before = calls.length;
      const response = await post(route, body);
      expect(calls).toHaveLength(before + 1);
      expect(response.status).toBe(504);
      expect(await response.json()).toMatchObject({ outcome: "unknown", retry_safe: false });
    }
    const edit = await post("image-edit", { prompt: "fox", images: [] });
    expect(edit.status).toBe(501);
    expect(calls).toHaveLength(3);
  });

  it("maps a draft pipeline tier onto the governed image size", async () => {
    const { post, calls } = await fixture("success");
    const response = await post("pipeline-image", { prompt: "fox", tier: "draft", quality: "low" });
    expect(response.status).toBe(200);
    expect(calls).toHaveLength(1);
    expect(calls[0].url).toBe("/v2/canvas/image");
    expect(JSON.parse(calls[0].body)).toEqual({ prompt: "fox", quality: "low", size: "512x512" });
  });

  it("refuses image edit because the governed gateway has no edit endpoint", async () => {
    const { post, calls } = await fixture("success");
    const response = await post("image-edit", { prompt: "fox", images: [] });
    expect(response.status).toBe(501);
    expect(calls).toHaveLength(0);
  });
});
