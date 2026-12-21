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
  const provider = createServer(async (req, res) => {
    let body = "";
    for await (const chunk of req) body += chunk;
    calls.push({ url: req.url, body });
    if (mode === "disconnect") return req.socket.destroy();
    if (mode === "timeout") return; // accepted request, no response
    if (mode === "body-timeout") {
      res.writeHead(200, { "Content-Type": "application/json" });
      res.write('{"data":[');
      return;
    }
    res.setHeader("Content-Type", "application/json");
    res.end(JSON.stringify(req.url.includes("chat/completions")
      ? { choices: [{ message: { content: "recorded" } }] }
      : { data: [{ b64_json: "aW1hZ2U=" }] }));
  });
  const providerPort = await listen(provider);
  cleanup.push(() => new Promise(resolve => {
    provider.closeAllConnections();
    provider.close(resolve);
  }));
  // Reserve a free port before starting the actual production entrypoint.
  const reservation = createServer();
  const port = await listen(reservation);
  await new Promise(resolve => reservation.close(resolve));
  const upstream = `http://127.0.0.1:${providerPort}`;
  // Clamp only the child's existing production deadlines, not test wall-clock
  // assertions. Redirect a possible Gemini fallback to the recording provider
  // so a regression cannot use real vendor infrastructure or credentials.
  const bootstrap = `
    const timeout = AbortSignal.timeout.bind(AbortSignal);
    AbortSignal.timeout = () => timeout(200);
    const realFetch = globalThis.fetch;
    globalThis.fetch = (url, options) => realFetch(
      String(url).startsWith('https://generativelanguage.googleapis.com/')
        ? ${JSON.stringify(upstream)} + '/gemini-fallback' : url, options);
    await import('./server.js');
  `;
  const child = spawn(process.execPath, ["--input-type=module", "--eval", bootstrap], {
    cwd: fileURLToPath(new URL("..", import.meta.url)),
    env: {
      ...process.env,
      CANVAS_PORT: String(port), CANVAS_HOST: "127.0.0.1",
      CANVAS_API_TOKEN: "test-session", CANVAS_DB_PASSWORD: "",
      LITELLM_URL: upstream, LITELLM_KEY: "test-gateway",
      AZURE_ENDPOINT: upstream, AZURE_KEY: "test-azure",
      AZURE_DEPLOYMENT: "test-image", AZURE_GEN_DEPLOYMENTS: "first,second",
      GEMINI_API_KEY: "test-gemini",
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

const routes = [
  ["image", { prompt: "test", model_id: "azure-test" }],
  ["image", { prompt: "test", model_id: "gateway-test" }],
  ["pipeline-image", { prompt: "test" }],
  ["image-edit", { prompt: "test", images: ["data:image/png;base64,aW1hZ2U="] }],
];

describe("standalone production generation routes", () => {
  for (const mode of ["disconnect", "timeout", "body-timeout"]) {
    for (const [route, body] of routes) {
      it(`${route} ${body.model_id || "azure"}: ${mode} never retries`, async () => {
        const { post, calls } = await fixture(mode);
        const response = await post(route, body);
        expect(calls).toHaveLength(1);
        expect(response.status).toBe(mode === "disconnect" ? 502 : 504);
        expect(await response.json()).toEqual({
          error: "Generation outcome unknown; automatic retry suppressed",
          outcome: "unknown", retry_safe: false,
        });
        expect(calls[0].body).toContain("test");
      });
    }
  }
  for (const [route, body] of [["chat", { messages: [] }], ...routes]) {
    it(`${route} ${body.model_id || "default"}: records one successful call and rejects missing token before network`, async () => {
      const { post, calls } = await fixture("success");
      expect((await post(route, body, null)).status).toBe(401);
      expect((await post(route, body, "wrong")).status).toBe(401);
      expect(calls).toHaveLength(0);
      const response = await post(route, body);
      expect(response.status).toBe(200);
      expect(await response.json()).toEqual(route === "chat"
        ? { choices: [{ message: { content: "recorded" } }] }
        : { image: "data:image/png;base64,aW1hZ2U=" });
      expect(calls).toHaveLength(1);
      expect(calls[0].url).toContain(route === "chat" ? "/chat/completions"
        : route === "image-edit" ? "/images/edits" : "/images/generations");
    });
  }
});
