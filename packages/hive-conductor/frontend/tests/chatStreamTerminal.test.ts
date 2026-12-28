import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  applyChatStreamFrame,
  initialChatStreamAccumulator,
  settleChatStream,
  type ChatStreamFrame,
} from "../src/lib/chatSessions.ts";
import { chatTerminalNotice, type ChatTerminalStatus } from "../src/lib/chatUi.ts";

// #3144: a chat stream's terminal status is truthful. Exactly one outcome is
// success; a transport EOF alone, a provider failure, a cancellation, and a
// Run still open each say so — none of them may render as an assistant
// success, and partial output survives with its truthful status.

function done(overrides: Partial<ChatStreamFrame> = {}): ChatStreamFrame {
  return { type: "done", status: "completed", run_id: "run-1", turn_id: "turn-1", ...overrides };
}

describe("chatStreamTerminal — the stream outcome is what the Run recorded (#3144)", () => {
  it("settles a completed terminal frame as the one success", () => {
    const acc = applyChatStreamFrame(initialChatStreamAccumulator(), done({ content: "hello" }));
    const outcome = settleChatStream(acc);
    assert.equal(outcome.kind, "completed");
    assert.equal(outcome.content, "hello");
    assert.equal(outcome.runId, "run-1");
    assert.equal(outcome.turnId, "turn-1");
    assert.equal(outcome.error, null);
  });

  it("preserves partial delta output and settles a failed frame without an answer", () => {
    let acc = applyChatStreamFrame(initialChatStreamAccumulator(), { type: "delta", content: "par" });
    acc = applyChatStreamFrame(acc, done({ status: "failed", error: "upstream_error" }));
    const outcome = settleChatStream(acc);
    assert.equal(outcome.kind, "failed");
    assert.equal(outcome.error, "upstream_error");
    assert.equal(outcome.content, "par");
    assert.equal(outcome.runId, "run-1");
  });

  it("treats a provider failure frame with no error text as failed, never success", () => {
    const acc = applyChatStreamFrame(initialChatStreamAccumulator(), done({ status: "failed" }));
    const outcome = settleChatStream(acc);
    assert.equal(outcome.kind, "failed");
    assert.equal(outcome.content, "");
  });

  it("settles cancellation and a still-open Run truthfully", () => {
    const cancelled = settleChatStream(
      applyChatStreamFrame(initialChatStreamAccumulator(), done({ status: "cancelled" })),
    );
    assert.equal(cancelled.kind, "cancelled");
    const pending = settleChatStream(
      applyChatStreamFrame(initialChatStreamAccumulator(), done({ status: "pending" })),
    );
    assert.equal(pending.kind, "pending");
    assert.equal(pending.runId, "run-1");
  });

  it("never treats a transport EOF without a terminal status as success", () => {
    // The negative control: an EOF (or a done frame with no stated status)
    // must settle interrupted — unknown — not completed. Untyped content is
    // not trusted either: pre-#3144 servers rode error text in that field.
    const eof = settleChatStream(initialChatStreamAccumulator());
    assert.equal(eof.kind, "interrupted");
    const statusless = settleChatStream(
      applyChatStreamFrame(initialChatStreamAccumulator(), done({ status: undefined, content: "looks done" })),
    );
    assert.equal(statusless.kind, "interrupted");
    assert.equal(statusless.content, "");
  });

  it("carries a success-shaped frame with an unknown status as interrupted too", () => {
    const acc = applyChatStreamFrame(initialChatStreamAccumulator(), done({ status: "invented" }));
    const outcome = settleChatStream(acc);
    assert.equal(outcome.kind, "interrupted");
  });

  it("keeps the Run the reconnect frame names, without calling it success", () => {
    // The in-flight reconnect: one pending frame naming the original Run.
    const outcome = settleChatStream(
      applyChatStreamFrame(initialChatStreamAccumulator(), {
        type: "done",
        status: "pending",
        run_id: "run-original",
        turn_id: "turn-x",
        content: "",
      }),
    );
    assert.equal(outcome.kind, "pending");
    assert.equal(outcome.runId, "run-original");
    assert.equal(outcome.turnId, "turn-x");
  });

  it("folds deltas, ignoring frames that carry neither delta nor done truth", () => {
    let acc = initialChatStreamAccumulator();
    acc = applyChatStreamFrame(acc, { type: "status", message: "working" });
    acc = applyChatStreamFrame(acc, { type: "delta", content: "a" });
    acc = applyChatStreamFrame(acc, { type: "delta", content: "" });
    acc = applyChatStreamFrame(acc, { type: "delta", content: "b" });
    acc = applyChatStreamFrame(acc, done({ content: "final", status: "completed" }));
    const outcome = settleChatStream(acc);
    assert.equal(outcome.kind, "completed");
    assert.equal(outcome.content, "final");
  });

  it("prefers a done frame's own run and turn ids over partials seen earlier", () => {
    let acc = applyChatStreamFrame(initialChatStreamAccumulator(), {
      type: "delta",
      content: "x",
    });
    acc = applyChatStreamFrame(acc, { type: "done", run_id: "run-late", status: "completed" });
    const outcome = settleChatStream(acc);
    assert.equal(outcome.runId, "run-late");
    assert.equal(outcome.turnId, null);
  });
});

describe("chatStreamTerminal — the UI says what the Run recorded (#3144)", () => {
  const NON_SUCCESS: ChatTerminalStatus[] = ["failed", "cancelled", "pending", "interrupted"];

  it("names failure, cancellation, a still-open Run and an EOF — and never success", () => {
    assert.match(chatTerminalNotice("failed", "upstream_error"), /failed \(upstream_error\)/i);
    assert.match(chatTerminalNotice("failed", "upstream_error"), /retry/i);
    assert.match(chatTerminalNotice("cancelled", null), /cancelled/i);
    assert.match(chatTerminalNotice("pending", null), /still running/i);
    assert.match(chatTerminalNotice("pending", null), /check its status/i);
    assert.match(chatTerminalNotice("interrupted", null), /completion is unknown/i);
    for (const kind of NON_SUCCESS) {
      const notice = chatTerminalNotice(kind, "category");
      // Negative control: a non-completed turn's notice must not read as an
      // answer. "Completed"/"answered" is the success vocabulary; "no
      // response" is the pre-#3144 EOF-as-success paint.
      assert.doesNotMatch(notice, /completed|answered|no response/i, `${kind} notice reads as success: ${notice}`);
    }
  });

  it("a failed notice without a category still says failed and offers retry", () => {
    const notice = chatTerminalNotice("failed", null);
    assert.match(notice, /turn failed/i);
    assert.match(notice, /retry/i);
    assert.doesNotMatch(notice, /\(\)/, "no empty category parenthetical");
  });

  it("settles the frame kinds the notice vocabulary is written for", () => {
    // The outcome kinds and the notice kinds agree: every non-completed
    // outcome the accumulator can produce has a notice, and none other.
    for (const kind of NON_SUCCESS) {
      const status = kind === "interrupted" ? undefined : kind;
      const outcome = settleChatStream(
        applyChatStreamFrame(initialChatStreamAccumulator(), done({ status, content: "x" })),
      );
      assert.equal(outcome.kind, kind);
      assert.equal(typeof chatTerminalNotice(outcome.kind as ChatTerminalStatus, outcome.error), "string");
    }
  });
});
