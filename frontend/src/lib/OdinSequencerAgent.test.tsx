import { OdinErrorContext, useError } from "@dssg/odin-react";
import { act, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import fixture from "../test/session.json";
import { AgentChat } from "./OdinSequencerAgent";
import type { ClientMessage, ServerEvent, Status } from "./protocol";
import { initialState, reduce, type SessionState } from "./session";
import { defaultUrl, useAgentSession, type AgentSession } from "./useAgentSession";

const idleStatus: Status = { ...initialState.status, busy: false, model: "p:m" };

/** Return a session with the given state, recording the messages it would send. */
function fakeSession(events: ServerEvent[], connection: AgentSession["connection"] = "open") {
  const sent: ClientMessage[] = [];
  const state: SessionState = events.reduce(reduce, initialState);
  const session: AgentSession = {
    connection,
    state,
    sendPrompt: (text) => sent.push({ type: "prompt", text }),
    approve: (id, decision, reason = "") =>
      sent.push({ type: "approval_response", id, decision, reason }),
    confirm: (id, confirmed) => sent.push({ type: "confirm_response", id, confirmed }),
    cancel: () => sent.push({ type: "cancel" }),
    abortSequence: () => sent.push({ type: "abort_sequence" }),
    newConversation: () => sent.push({ type: "new_conversation" }),
    resetApprovals: () => sent.push({ type: "reset_approvals" }),
  };
  return { session, sent };
}

const approvalRequest: ServerEvent = {
  type: "approval_request",
  id: "r1",
  summary: "Run sequence scan",
  details: [["Sequence", "scan"]],
  scope_label: "sequence scan",
};

describe("AgentChat", () => {
  it("shows the conversation captured from the agent", () => {
    const { session } = fakeSession(fixture.events as ServerEvent[]);
    render(<AgentChat session={session} />);
    expect(screen.getByText("Run the quick tool")).toBeInTheDocument();
    expect(screen.getByText("worked").tagName).toBe("STRONG");
    // The Markdown table in the reply, and the /help table
    const markdownTable = screen.getByRole("columnheader", { name: "a" }).closest("table");
    expect(markdownTable).toHaveClass("table");
    expect(screen.getByRole("cell", { name: "/help" })).toBeInTheDocument();
    expect(screen.getByText("Approved")).toBeInTheDocument();
    expect(screen.getByText("Rejected")).toBeInTheDocument();
    expect(screen.getByText("not now")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("p:m │ stdio");
  });

  it("sends the answers to an approval request", async () => {
    const user = userEvent.setup();
    const { session, sent } = fakeSession([
      { ...idleStatus, busy: true },
      { type: "turn_start" },
      { type: "turn_end" },
      approvalRequest,
    ]);
    render(<AgentChat session={session} />);
    expect(screen.getByText("Approve: Run sequence scan")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Waiting for your answer…");
    await user.click(screen.getByRole("button", { name: "Approve" }));
    await user.click(screen.getByRole("button", { name: "Always allow sequence scan" }));
    await user.click(screen.getByRole("button", { name: "Reject…" }));
    await user.type(screen.getByLabelText("Reason for rejecting"), "not yet{Enter}");
    expect(sent).toEqual([
      { type: "approval_response", id: "r1", decision: "approve", reason: "" },
      { type: "approval_response", id: "r1", decision: "always", reason: "" },
      { type: "approval_response", id: "r1", decision: "reject", reason: "not yet" },
    ]);
  });

  it("sends a confirmation", async () => {
    const user = userEvent.setup();
    const { session, sent } = fakeSession([
      { type: "confirm_request", id: "q1", question: "Abort the sequence?" },
    ]);
    render(<AgentChat session={session} />);
    await user.click(screen.getByRole("button", { name: "No" }));
    expect(sent).toEqual([{ type: "confirm_response", id: "q1", confirmed: false }]);
  });

  it("sends prompts with Enter when idle", async () => {
    const user = userEvent.setup();
    const { session, sent } = fakeSession([idleStatus]);
    render(<AgentChat session={session} />);
    await user.type(screen.getByLabelText("Prompt"), "first line{Shift>}{Enter}{/Shift}second{Enter}");
    expect(sent).toEqual([{ type: "prompt", text: "first line\nsecond" }]);
    expect(screen.getByLabelText("Prompt")).toHaveValue("");
  });

  it("offers Stop instead of Send while busy", async () => {
    const user = userEvent.setup();
    const { session, sent } = fakeSession([{ ...idleStatus, busy: true }, { type: "turn_start" }]);
    render(<AgentChat session={session} />);
    expect(screen.queryByRole("button", { name: "Send" })).toBeNull();
    await user.type(screen.getByLabelText("Prompt"), "queued{Enter}");
    await user.click(screen.getByRole("button", { name: "Stop" }));
    expect(sent).toEqual([{ type: "cancel" }]);
    expect(screen.getByText("Thinking…")).toBeInTheDocument();
  });

  it("sends /abort while busy, in place of Stop", async () => {
    const user = userEvent.setup();
    const { session, sent } = fakeSession([{ ...idleStatus, busy: true }, { type: "turn_start" }]);
    render(<AgentChat session={session} />);
    const prompt = screen.getByLabelText("Prompt");
    await user.type(prompt, "/Abort");
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
    expect(screen.getByRole("button", { name: "Send" })).toBeEnabled();
    await user.type(prompt, "{Enter}");
    expect(sent).toEqual([{ type: "prompt", text: "/Abort" }]);
    expect(prompt).toHaveValue("");

    // Other prompts and commands still can't be sent
    await user.type(prompt, "/abortion{Enter}");
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();
    expect(sent).toHaveLength(1);
  });

  it("doesn't send /abort while the agent is starting", async () => {
    const user = userEvent.setup();
    const { session, sent } = fakeSession([
      { ...idleStatus, busy: true, activity: "Loading model p:m…" },
    ]);
    render(<AgentChat session={session} />);
    await user.type(screen.getByLabelText("Prompt"), "/abort{Enter}");
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
    expect(sent).toEqual([]);
  });

  it("offers to abort a running sequence", async () => {
    const user = userEvent.setup();
    const run = { type: "tool_call", name: "execute_sequence", args: {}, summary: "Run add" } as const;
    const { session, sent } = fakeSession([{ type: "turn_start" }, run]);
    const { rerender } = render(<AgentChat session={session} />);
    await user.click(screen.getByRole("button", { name: "Abort sequence" }));
    expect(sent).toEqual([{ type: "abort_sequence" }]);
    expect(screen.getByRole("button", { name: "Aborting…" })).toBeDisabled();

    // Offered again for the next call waiting for the sequence
    const status = { type: "tool_call", name: "get_execution_status", args: {}, summary: "" } as const;
    const next = fakeSession([
      { type: "turn_start" },
      run,
      { type: "tool_result", content: "{}", error: false },
      status,
    ]).session;
    rerender(<AgentChat session={next} />);
    expect(screen.getByRole("button", { name: "Abort sequence" })).toBeEnabled();

    // Not for other tools, nor while disconnected
    const other = { type: "tool_call", name: "get_sequences", args: {}, summary: "" } as const;
    rerender(<AgentChat session={fakeSession([{ type: "turn_start" }, other]).session} />);
    expect(screen.getByText("get_sequences", { selector: ".osa-running span" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Abort sequence" })).toBeNull();
    rerender(<AgentChat session={fakeSession([{ type: "turn_start" }, run], "closed").session} />);
    expect(screen.getByRole("button", { name: "Abort sequence" })).toBeDisabled();
  });

  it("shows the running tool call's progress without opening the tool calls", () => {
    const run = { type: "tool_call", name: "execute_sequence", args: {}, summary: "Run add" } as const;
    const { session } = fakeSession([
      { type: "turn_start" },
      run,
      { type: "progress", progress: 2, total: null, message: "add: loop count 2" },
    ]);
    const { rerender } = render(<AgentChat session={session} />);
    expect(screen.getByText("add: loop count 2")).toBeVisible();
    expect(screen.queryByText("Thinking…")).toBeNull();
    expect(screen.queryByRole("progressbar")).toBeNull();

    // With a total, a bar too; and nothing once the call has finished
    const withTotal = fakeSession([
      { type: "turn_start" },
      run,
      { type: "progress", progress: 3, total: 4, message: "step 3 of 4" },
    ]).session;
    rerender(<AgentChat session={withTotal} />);
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "3");
    expect(screen.getByText("step 3 of 4")).toBeVisible();

    const finished = fakeSession([
      { type: "turn_start" },
      run,
      { type: "progress", progress: 4, total: 4, message: "finishing up" },
      { type: "tool_result", content: "{}", error: false },
    ]).session;
    rerender(<AgentChat session={finished} />);
    expect(screen.queryByRole("progressbar")).toBeNull();
    expect(screen.queryByText("finishing up")).toBeNull();
  });

  it("shows a tool call running after its approval below the approval", () => {
    const { session } = fakeSession([
      { type: "turn_start" },
      { type: "tool_call", name: "execute_sequence", args: {}, summary: "Run scan" },
      { type: "turn_end" },
      approvalRequest,
      { type: "resolved", id: "r1", outcome: "approve", reason: "" },
      { type: "turn_start" },
      { type: "progress", progress: 1, total: 2, message: "half way" },
    ]);
    render(<AgentChat session={session} />);
    const card = screen.getByText("Approve: Run sequence scan");
    const progress = screen.getByText("half way");
    expect(card.compareDocumentPosition(progress) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.queryByText("Thinking…")).toBeNull();
  });

  it("shows the agent starting, without Stop", () => {
    const { session } = fakeSession([
      { ...idleStatus, busy: true, activity: "Loading model p:m…" },
    ]);
    render(<AgentChat session={session} />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading model p:m…");
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
  });

  it("disables answers and prompts while disconnected", () => {
    const { session } = fakeSession([idleStatus, approvalRequest], "closed");
    render(<AgentChat session={session} />);
    expect(screen.getByRole("button", { name: "Approve" })).toBeDisabled();
    expect(screen.getByRole("status")).toHaveTextContent("Disconnected");
  });

  it("offers the example prompts in an empty conversation", async () => {
    const user = userEvent.setup();
    const { session, sent } = fakeSession([
      { type: "snapshot", version: 1, transcript: [], commands: [], status: idleStatus,
        example_prompts: ["List the sequences"] },
    ]);
    render(<AgentChat session={session} sidebar={false} />);
    await user.click(screen.getByRole("button", { name: "List the sequences" }));
    expect(sent).toEqual([{ type: "prompt", text: "List the sequences" }]);
  });
});

const snapshot: ServerEvent = {
  type: "snapshot",
  version: 1,
  transcript: [],
  commands: [
    { name: "help", help: "show the commands", arguments: [] },
    { name: "approvals", help: "show what is allowed, or reset it", arguments: ["reset"] },
  ],
  status: idleStatus,
  example_prompts: ["List the sequences"],
};

describe("AgentChat's sidebar", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("sends the session's actions and example prompts", async () => {
    const user = userEvent.setup();
    const { session, sent } = fakeSession([snapshot]);
    render(<AgentChat session={session} />);
    const sidebar = within(screen.getByRole("complementary", { name: "Agent sidebar" }));
    await user.click(sidebar.getByRole("button", { name: "New conversation" }));
    await user.click(sidebar.getByRole("button", { name: "Reset approvals" }));
    await user.click(sidebar.getByRole("button", { name: "List the sequences" }));
    expect(sent).toEqual([
      { type: "new_conversation" },
      { type: "reset_approvals" },
      { type: "prompt", text: "List the sequences" },
    ]);
  });

  it("disables the actions while the agent is busy", () => {
    const { session } = fakeSession([snapshot, { ...idleStatus, busy: true }]);
    render(<AgentChat session={session} />);
    const sidebar = within(screen.getByRole("complementary"));
    expect(sidebar.getByRole("button", { name: "New conversation" })).toBeDisabled();
    expect(sidebar.getByRole("button", { name: "Reset approvals" })).toBeDisabled();
    expect(sidebar.getByRole("button", { name: "List the sequences" })).toBeDisabled();
  });

  it("puts a command in the prompt box, without sending it", async () => {
    const user = userEvent.setup();
    const { session, sent } = fakeSession([snapshot]);
    render(<AgentChat session={session} />);
    await user.click(screen.getByRole("button", { name: /\/approvals/ }));
    expect(screen.getByLabelText("Prompt")).toHaveValue("/approvals ");
    expect(screen.getByLabelText("Prompt")).toHaveFocus();
    expect(sent).toEqual([]);
  });

  it("hides and shows, remembering it", async () => {
    const user = userEvent.setup();
    const { session } = fakeSession([snapshot]);
    const { unmount } = render(<AgentChat session={session} />);
    await user.click(screen.getByRole("button", { name: "Hide the sidebar" }));
    expect(screen.queryByRole("complementary")).toBeNull();
    unmount();

    render(<AgentChat session={session} />);
    expect(screen.queryByRole("complementary")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Show the sidebar" }));
    expect(screen.getByRole("complementary")).toBeInTheDocument();
  });

  it("is a drawer on narrow screens, closed after an action", async () => {
    vi.stubGlobal("matchMedia", (query: string) => ({
      matches: false,
      media: query,
      addEventListener: () => {},
      removeEventListener: () => {},
      // Used by react-bootstrap's Offcanvas
      addListener: () => {},
      removeListener: () => {},
    }));
    const user = userEvent.setup();
    const { session, sent } = fakeSession([snapshot]);
    render(<AgentChat session={session} />);
    expect(screen.queryByRole("dialog")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Show the sidebar" }));
    const drawer = await screen.findByRole("dialog");
    await user.click(within(drawer).getByRole("button", { name: "New conversation" }));
    expect(sent).toEqual([{ type: "new_conversation" }]);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("can be left out", () => {
    const { session } = fakeSession([snapshot]);
    render(<AgentChat session={session} sidebar={false} />);
    expect(screen.queryByRole("complementary")).toBeNull();
    expect(screen.queryByRole("button", { name: /sidebar/ })).toBeNull();
  });
});

/** A fake WebSocket, controlled by the test. */
class FakeWebSocket {
  static instances: FakeWebSocket[] = [];
  static readonly OPEN = 1;
  readyState = 0;
  sent: unknown[] = [];
  onopen: (() => void) | null = null;
  onclose: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;

  url: string;

  constructor(url: string) {
    this.url = url;
    FakeWebSocket.instances.push(this);
  }
  send(data: string) {
    this.sent.push(JSON.parse(data));
  }
  close() {
    this.readyState = 3;
  }
  open() {
    this.readyState = FakeWebSocket.OPEN;
    this.onopen?.();
  }
  receive(event: ServerEvent) {
    this.onmessage?.({ data: JSON.stringify(event) });
  }
  drop() {
    this.readyState = 3;
    this.onclose?.();
  }
}

describe("useAgentSession", () => {
  beforeEach(() => {
    FakeWebSocket.instances = [];
    vi.stubGlobal("WebSocket", FakeWebSocket);
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("follows the session, sends messages and reconnects", () => {
    const onError = vi.fn();
    const { result, unmount } = renderHook(() =>
      useAgentSession({ url: "ws://agent/ws", onError }),
    );
    const first = FakeWebSocket.instances[0];
    expect(first.url).toBe("ws://agent/ws");
    expect(result.current.connection).toBe("connecting");

    act(() => {
      first.open();
      for (const event of fixture.events as ServerEvent[]) first.receive(event);
    });
    expect(result.current.connection).toBe("open");
    expect(result.current.state.items).toHaveLength(8);
    act(() => result.current.sendPrompt("hi"));
    act(() => result.current.abortSequence());
    expect(first.sent).toEqual([{ type: "prompt", text: "hi" }, { type: "abort_sequence" }]);

    act(() => first.drop());
    expect(result.current.connection).toBe("closed");
    expect(onError).toHaveBeenCalledWith(expect.objectContaining({
      message: expect.stringContaining("Lost the connection"),
    }));
    // Not sent while disconnected
    act(() => result.current.cancel());
    expect(first.sent).toHaveLength(2);

    act(() => vi.advanceTimersByTime(500));
    const second = FakeWebSocket.instances[1];
    act(() => {
      second.open();
      second.receive(fixture.snapshot as ServerEvent);
    });
    expect(result.current.connection).toBe("open");
    expect(result.current.state.items).toHaveLength(8);

    unmount();
    expect(second.readyState).toBe(3);
    act(() => vi.advanceTimersByTime(20000));
    expect(FakeWebSocket.instances).toHaveLength(2);
  });

  it("defaults to ws relative to the page", () => {
    expect(defaultUrl(new URL("http://host:8090/#/chat") as unknown as Location)).toBe(
      "ws://host:8090/ws",
    );
    expect(defaultUrl(new URL("https://host/agent/") as unknown as Location)).toBe(
      "wss://host/agent/ws",
    );
  });
});

describe("odin-react's useError", () => {
  it("is available inside OdinErrorContext", () => {
    const { result } = renderHook(() => useError(), { wrapper: OdinErrorContext });
    expect(typeof result.current.setError).toBe("function");
  });
});
