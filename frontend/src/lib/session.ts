/**
 * The state of a chat session with the odin-sequencer agent, built from the events it sends.
 *
 * The agent sends a snapshot when a client connects, then events as the conversation goes on.
 * reduce() folds them into a list of items to show: the user's prompts, the agent's replies with
 * their tool calls and questions, and messages, tables and fields from slash commands.
 */

import type {
  ApprovalRequest,
  CommandInfo,
  ConfirmRequest,
  FieldsEvent,
  ProgressEvent,
  Resolved,
  ServerEvent,
  Status,
  TableEvent,
  TextMessage,
  TranscriptEvent,
} from "./protocol";

/** A tool call made by the agent, with its result once it has finished. */
export interface ToolStep {
  name: string;
  args: Record<string, unknown>;
  /** the call described in plain language */
  summary: string;
  /** the result, if the call has finished */
  result?: { content: string; error: boolean };
  /** the latest progress reported while the call runs */
  progress?: ProgressEvent;
}

/** A question asked by the agent, with the answer once it is resolved. */
export type Question =
  | { kind: "approval"; request: ApprovalRequest; resolution?: Resolved }
  | { kind: "confirm"; request: ConfirmRequest; resolution?: Resolved };

/**
 * Part of the agent's reply: text, a run of consecutive tool calls, a question, or a message sent
 * during the reply, e.g. that a tool call was auto-approved.
 */
export type ReplyPart =
  | { kind: "text"; text: string }
  | { kind: "tools"; steps: ToolStep[] }
  | { kind: "question"; question: Question }
  | { kind: "message"; message: TextMessage };

/** An item in the conversation. key is unique within a session, for React. */
export type Item = { key: number } & (
  | { kind: "user"; text: string }
  | {
      kind: "agent";
      parts: ReplyPart[];
      /** whether the agent is still working on this reply */
      active: boolean;
    }
  | { kind: "message"; message: TextMessage }
  | { kind: "table"; table: TableEvent }
  | { kind: "fields"; fields: FieldsEvent }
);

export type AgentItem = Extract<Item, { kind: "agent" }>;

/** The state of the session, as shown to the user. */
export interface SessionState {
  /** the conversation */
  items: Item[];
  status: Status;
  commands: CommandInfo[];
  examplePrompts: string[];
  /** the protocol version sent in the snapshot, or null before the snapshot arrives */
  version: number | null;
  /** key for the next item */
  nextKey: number;
}

/** Status shown before the agent sends its own: busy, since it may still be starting. */
export const initialStatus: Status = {
  type: "status",
  model: "",
  connection: "",
  input_tokens: 0,
  output_tokens: 0,
  tokens: "",
  busy: true,
  activity: "",
};

export const initialState: SessionState = {
  items: [],
  status: initialStatus,
  commands: [],
  examplePrompts: [],
  version: null,
  nextKey: 0,
};

/** Return the state after an event from the agent. */
export function reduce(state: SessionState, event: ServerEvent): SessionState {
  switch (event.type) {
    case "snapshot":
      return {
        ...event.transcript.reduce(reduceTranscript, { ...initialState, nextKey: state.nextKey }),
        status: event.status,
        commands: event.commands,
        examplePrompts: event.example_prompts,
        version: event.version,
      };
    case "status":
      return { ...state, status: event };
    case "cleared":
      return { ...state, items: [] };
    default:
      return reduceTranscript(state, event);
  }
}

/** Return the state after an event recorded in the transcript. */
function reduceTranscript(state: SessionState, event: TranscriptEvent): SessionState {
  switch (event.type) {
    case "user_prompt":
      return addItem(state, { kind: "user", text: event.text });
    case "message":
      // A message following the agent's reply belongs to it, e.g. "Auto-approved: ..." or
      // "Cancelled.", and must not end it: the turn may resume, with progress for its tool call
      return state.items.at(-1)?.kind === "agent"
        ? updateReply(state, (reply) => withPart(reply, { kind: "message", message: event }))
        : addItem(state, { kind: "message", message: event });
    case "table":
      return addItem(state, { kind: "table", table: event });
    case "fields":
      return addItem(state, { kind: "fields", fields: event });
    case "turn_start":
      return updateReply(state, (reply) => ({ ...reply, active: true }));
    case "turn_end":
      return updateReply(state, (reply) => ({ ...reply, active: false }), false);
    case "reply_delta":
      return updateReply(state, (reply) => {
        const last = reply.parts.at(-1);
        return last?.kind === "text"
          ? withLastPart(reply, { kind: "text", text: last.text + event.text })
          : withPart(reply, { kind: "text", text: event.text });
      });
    case "tool_call": {
      const step: ToolStep = { name: event.name, args: event.args, summary: event.summary };
      return updateReply(state, (reply) => {
        const last = reply.parts.at(-1);
        return last?.kind === "tools"
          ? withLastPart(reply, { kind: "tools", steps: [...last.steps, step] })
          : withPart(reply, { kind: "tools", steps: [step] });
      });
    }
    case "tool_result":
      return updateReply(
        state,
        (reply) =>
          updateRunningStep(reply, (step) => ({
            ...step,
            result: { content: event.content, error: event.error },
          })),
        false,
      );
    case "progress":
      return updateReply(
        state,
        (reply) => updateRunningStep(reply, (step) => ({ ...step, progress: event })),
        false,
      );
    case "approval_request":
      return updateReply(state, (reply) =>
        withPart(reply, { kind: "question", question: { kind: "approval", request: event } }),
      );
    case "confirm_request":
      return updateReply(state, (reply) =>
        withPart(reply, { kind: "question", question: { kind: "confirm", request: event } }),
      );
    case "resolved":
      return resolve(state, event);
  }
}

/** Return the state with an item added to the end of the conversation. */
function addItem(state: SessionState, item: DistributiveOmit<Item, "key">): SessionState {
  return {
    ...state,
    items: [...state.items, { ...item, key: state.nextKey } as Item],
    nextKey: state.nextKey + 1,
  };
}

/**
 * Return the state with the agent's current reply updated.
 *
 * The current reply is the last item if it is the agent's, so that a turn resumed after an
 * approval continues the same reply. Otherwise a new reply is started, if create is true.
 */
function updateReply(
  state: SessionState,
  update: (reply: AgentItem) => AgentItem,
  create = true,
): SessionState {
  const last = state.items.at(-1);
  if (last?.kind === "agent") {
    return { ...state, items: [...state.items.slice(0, -1), update(last)] };
  }
  if (!create) {
    return state;
  }
  const reply: AgentItem = { key: state.nextKey, kind: "agent", parts: [], active: true };
  return { ...state, items: [...state.items, update(reply)], nextKey: state.nextKey + 1 };
}

function withPart(reply: AgentItem, part: ReplyPart): AgentItem {
  return { ...reply, parts: [...reply.parts, part] };
}

function withLastPart(reply: AgentItem, part: ReplyPart): AgentItem {
  return { ...reply, parts: [...reply.parts.slice(0, -1), part] };
}

/** Return the reply with its most recent unfinished tool call updated, if it has one. */
function updateRunningStep(reply: AgentItem, update: (step: ToolStep) => ToolStep): AgentItem {
  for (let p = reply.parts.length - 1; p >= 0; p--) {
    const part = reply.parts[p];
    if (part.kind !== "tools") {
      continue;
    }
    for (let s = part.steps.length - 1; s >= 0; s--) {
      if (part.steps[s].result === undefined) {
        const steps = part.steps.with(s, update(part.steps[s]));
        return { ...reply, parts: reply.parts.with(p, { kind: "tools", steps }) };
      }
    }
  }
  return reply;
}

/** Return the state with the question answered or cancelled. */
function resolve(state: SessionState, resolution: Resolved): SessionState {
  for (let i = state.items.length - 1; i >= 0; i--) {
    const item = state.items[i];
    if (item.kind !== "agent") {
      continue;
    }
    const p = item.parts.findIndex(
      (part) => part.kind === "question" && part.question.request.id === resolution.id,
    );
    if (p >= 0) {
      const part = item.parts[p] as Extract<ReplyPart, { kind: "question" }>;
      const question = { ...part.question, resolution };
      const parts = item.parts.with(p, { kind: "question", question });
      return { ...state, items: state.items.with(i, { ...item, parts }) };
    }
  }
  return state;
}

/** Return the reply's most recent tool call that has not finished, if any. */
export function runningStep(reply: AgentItem): ToolStep | undefined {
  for (const part of reply.parts.toReversed()) {
    if (part.kind === "tools") {
      const step = part.steps.findLast((s) => s.result === undefined);
      if (step) {
        return step;
      }
    }
  }
  return undefined;
}

/** Return the questions in the conversation that have not been answered. */
export function pendingQuestions(state: SessionState): Question[] {
  return state.items.flatMap((item) =>
    item.kind === "agent"
      ? item.parts.flatMap((part) =>
          part.kind === "question" && !part.question.resolution ? [part.question] : [],
        )
      : [],
  );
}

type DistributiveOmit<T, K extends PropertyKey> = T extends unknown ? Omit<T, K> : never;
