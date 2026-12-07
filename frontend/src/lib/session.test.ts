import { describe, expect, it } from "vitest";

import fixture from "../test/session.json";
import type { ServerEvent, Snapshot } from "./protocol";
import {
  initialState,
  pendingQuestions,
  reduce,
  runningStep,
  type AgentItem,
  type Item,
  type SessionState,
} from "./session";

const events = fixture.events as ServerEvent[];
const lateSnapshot = fixture.snapshot as Snapshot;

function fold(list: ServerEvent[], state: SessionState = initialState): SessionState {
  return list.reduce(reduce, state);
}

/** Return the items without their keys, which depend on the order the events arrived in. */
function withoutKeys(items: Item[]) {
  return items.map(({ key: _key, ...item }) => item);
}

describe("reduce, with events captured from the agent", () => {
  const state = fold(events);

  it("builds the conversation", () => {
    expect(state.items.map((item) => item.kind)).toEqual([
      "message", // the agent's welcome
      "user",
      "agent",
      "user",
      "table", // /help
      "message",
      "user",
      "agent",
    ]);
  });

  it("keeps a reply resumed after an approval in one item", () => {
    const reply = state.items[2];
    expect(reply.kind).toBe("agent");
    if (reply.kind !== "agent") return;
    expect(reply.active).toBe(false);
    expect(reply.parts.map((part) => part.kind)).toEqual(["tools", "question", "text"]);
    const [tools, question, text] = reply.parts;
    expect(tools).toMatchObject({
      kind: "tools",
      steps: [{ name: "quick_tool", result: { error: false } }],
    });
    expect(question).toMatchObject({
      kind: "question",
      question: { kind: "approval", resolution: { outcome: "approve" } },
    });
    expect(text).toMatchObject({ kind: "text", text: expect.stringContaining("**worked**") });
  });

  it("records a rejection with its reason, and the failed call", () => {
    const reply = state.items[7];
    if (reply.kind !== "agent") throw new Error("not a reply");
    expect(reply.parts[0]).toMatchObject({
      kind: "tools",
      steps: [{ result: { error: true, content: expect.stringContaining("not now") } }],
    });
    expect(reply.parts[1]).toMatchObject({
      question: { resolution: { outcome: "reject", reason: "not now" } },
    });
    expect(pendingQuestions(state)).toEqual([]);
  });

  it("ends idle, with the status from the agent", () => {
    expect(state.status).toMatchObject({ busy: false, model: "p:m", connection: "stdio" });
    expect(state.version).toBe(1);
    expect(state.commands.map((command) => command.name)).toContain("help");
    expect(state.examplePrompts).toEqual(["List the sequences"]);
  });

  it("gives the same conversation from the snapshot of a client connecting later", () => {
    expect(withoutKeys(fold([lateSnapshot]).items)).toEqual(withoutKeys(state.items));
  });

  it("keeps keys unique when a snapshot replaces the conversation", () => {
    const keys = fold([lateSnapshot], state).items.map((item) => item.key);
    expect(Math.min(...keys)).toBeGreaterThanOrEqual(state.nextKey);
  });
});

describe("reduce", () => {
  it("merges streamed text and groups consecutive tool calls", () => {
    const state = fold([
      { type: "turn_start" },
      { type: "reply_delta", text: "Hel" },
      { type: "reply_delta", text: "lo" },
      { type: "tool_call", name: "a", args: {}, summary: "A" },
      { type: "tool_call", name: "b", args: { x: 1 }, summary: "B" },
      { type: "progress", progress: 1, total: 2, message: "half" },
      { type: "tool_result", content: "", error: false },
      { type: "tool_result", content: "boom", error: true },
    ]);
    const [reply] = state.items;
    if (reply.kind !== "agent") throw new Error("not a reply");
    expect(reply.active).toBe(true);
    expect(reply.parts).toEqual([
      { kind: "text", text: "Hello" },
      {
        kind: "tools",
        steps: [
          { name: "a", args: {}, summary: "A", result: { content: "boom", error: true } },
          {
            name: "b",
            args: { x: 1 },
            summary: "B",
            progress: { type: "progress", progress: 1, total: 2, message: "half" },
            result: { content: "", error: false },
          },
        ],
      },
    ]);
  });

  it("keeps a reply whole across Always allow, so its tool call gets progress", () => {
    const state = fold([
      { type: "user_prompt", text: "run x" },
      { type: "turn_start" },
      { type: "tool_call", name: "execute_sequence", args: {}, summary: "Run x" },
      { type: "turn_end" },
      { type: "approval_request", id: "1", summary: "Run x", details: [], scope_label: "x" },
      { type: "resolved", id: "1", outcome: "always", reason: "" },
      { type: "message", level: "info", text: "Allowed x without asking." },
      { type: "turn_start" },
      { type: "progress", progress: 1, total: 10, message: "1/10" },
    ]);
    expect(state.items.map((item) => item.kind)).toEqual(["user", "agent"]);
    const reply = state.items[1] as AgentItem;
    expect(reply.parts.map((part) => part.kind)).toEqual(["tools", "question", "message"]);
    expect(runningStep(reply)?.progress?.message).toBe("1/10");
  });

  it("keeps a message after an auto-approved call in the reply", () => {
    const state = fold([
      { type: "turn_start" },
      { type: "tool_call", name: "execute_sequence", args: {}, summary: "Run x" },
      { type: "message", level: "info", text: "Auto-approved: Run x" },
      { type: "progress", progress: 2, total: null, message: "loop 2" },
      { type: "tool_result", content: "{}", error: false },
      { type: "reply_delta", text: "Done." },
    ]);
    expect(state.items).toHaveLength(1);
    const reply = state.items[0] as AgentItem;
    expect(reply.parts.map((part) => part.kind)).toEqual(["tools", "message", "text"]);
    expect(reply.parts[0]).toMatchObject({ steps: [{ progress: { message: "loop 2" } }] });
  });

  it("keeps messages apart from replies when they don't follow one", () => {
    const state = fold([
      { type: "message", level: "info", text: "Connected" },
      { type: "tool_result", content: "", error: false },
      { type: "user_prompt", text: "/help" },
      { type: "message", level: "info", text: "Anything else is sent to the agent." },
    ]);
    expect(state.items.map((item) => item.kind)).toEqual(["message", "user", "message"]);
  });

  it("shows a question asked outside a turn, until it is cancelled", () => {
    let state = fold([{ type: "confirm_request", id: "q1", question: "Abort?" }]);
    expect(pendingQuestions(state)).toHaveLength(1);
    state = reduce(state, { type: "resolved", id: "q1", outcome: "cancelled", reason: "" });
    expect(pendingQuestions(state)).toEqual([]);
  });

  it("clears the conversation but keeps the status", () => {
    const state = fold([...events, { type: "cleared" }]);
    expect(state.items).toEqual([]);
    expect(state.status.model).toBe("p:m");
  });
});
