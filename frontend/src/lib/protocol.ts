/**
 * Types of the messages exchanged with the odin-sequencer agent over its WebSocket, /ws.
 *
 * Protocol version 1. Generated from the JSON schema of odin_sequencer_agent.web.protocol
 * by scripts/generate-protocol.mjs. Do not edit: run `npm run protocol` instead.
 */

export interface AgentProtocol {
  server_event:
    | TextMessage
    | TableEvent
    | FieldsEvent
    | UserPrompt
    | TurnStart
    | ReplyDelta
    | ToolCallEvent
    | ToolResultEvent
    | ProgressEvent
    | TurnEnd
    | ApprovalRequest
    | ConfirmRequest
    | Resolved
    | Status
    | Cleared
    | Snapshot;
  client_message:
    | PromptMessage
    | ApprovalResponse
    | ConfirmResponse
    | CancelMessage
    | AbortSequence
    | NewConversation
    | ResetApprovals;
}
/**
 * A message to the user, e.g. that the agent connected, or an error.
 */
export interface TextMessage {
  type: "message";
  level: "info" | "warning" | "error";
  text: string;
}
/**
 * A table, e.g. the sequences listed by /sequences.
 */
export interface TableEvent {
  type: "table";
  title: string;
  columns: string[];
  rows: string[][];
}
/**
 * Named values, e.g. the execution status shown by /status.
 */
export interface FieldsEvent {
  type: "fields";
  title: string;
  fields: [string, string][];
}
/**
 * A prompt the user sent, as accepted by the agent.
 */
export interface UserPrompt {
  type: "user_prompt";
  text: string;
}
/**
 * The agent started working on a prompt, or resumed after an approval.
 */
export interface TurnStart {
  type: "turn_start";
}
/**
 * The next part of the agent's reply, which is Markdown.
 */
export interface ReplyDelta {
  type: "reply_delta";
  text: string;
}
/**
 * A tool call made by the agent.
 */
export interface ToolCallEvent {
  type: "tool_call";
  name: string;
  args: {
    [k: string]: unknown | undefined;
  };
  summary: string;
}
/**
 * A tool call finished, with its result, which describes the error if it failed.
 */
export interface ToolResultEvent {
  type: "tool_result";
  content: string;
  error: boolean;
}
/**
 * Progress reported by the server while a tool call runs, e.g. a sequence's progress.
 */
export interface ProgressEvent {
  type: "progress";
  progress: number;
  total: number | null;
  message: string | null;
}
/**
 * The agent finished working, or paused for approval.
 */
export interface TurnEnd {
  type: "turn_end";
}
/**
 * A tool call that needs the user's approval, described in plain language.
 */
export interface ApprovalRequest {
  type: "approval_request";
  id: string;
  summary: string;
  details: [string, string][];
  scope_label: string;
}
/**
 * A yes/no question, e.g. whether to abort a sequence left running.
 */
export interface ConfirmRequest {
  type: "confirm_request";
  id: string;
  question: string;
}
/**
 * A request was answered, in any tab, or cancelled.
 */
export interface Resolved {
  type: "resolved";
  id: string;
  outcome: "approve" | "reject" | "always" | "yes" | "no" | "cancelled";
  reason: string;
}
/**
 * Status of the session: the model, the connection, token usage and whether it is busy.
 */
export interface Status {
  type: "status";
  model: string;
  connection: string;
  input_tokens: number;
  output_tokens: number;
  tokens: string;
  busy: boolean;
  activity: string;
}
/**
 * The conversation was cleared, e.g. a new conversation was started.
 */
export interface Cleared {
  type: "cleared";
}
/**
 * The state of the session, sent when a client connects.
 */
export interface Snapshot {
  type: "snapshot";
  version: number;
  transcript: (
    | TextMessage
    | TableEvent
    | FieldsEvent
    | UserPrompt
    | TurnStart
    | ReplyDelta
    | ToolCallEvent
    | ToolResultEvent
    | ProgressEvent
    | TurnEnd
    | ApprovalRequest
    | ConfirmRequest
    | Resolved
  )[];
  commands: CommandInfo[];
  status: Status;
  example_prompts: string[];
}
/**
 * A slash command, for completion in the prompt box.
 */
export interface CommandInfo {
  name: string;
  help: string;
  arguments: string[];
}
/**
 * A prompt or slash command from the user.
 */
export interface PromptMessage {
  type: "prompt";
  text: string;
}
/**
 * The user's answer to an approval request.
 */
export interface ApprovalResponse {
  type: "approval_response";
  id: string;
  decision: "approve" | "reject" | "always";
  reason?: string;
}
/**
 * The user's answer to a yes/no question.
 */
export interface ConfirmResponse {
  type: "confirm_response";
  id: string;
  confirmed: boolean;
}
/**
 * A request to cancel the current turn, or a question being asked.
 */
export interface CancelMessage {
  type: "cancel";
}
/**
 * A request to abort the running sequence.
 *
 * During a turn, the sequence is aborted without confirmation and the turn carries on, so that
 * the agent reports the outcome. Otherwise the agent asks for confirmation, as for /abort.
 */
export interface AbortSequence {
  type: "abort_sequence";
}
/**
 * A request to start a new conversation, clearing the transcript.
 */
export interface NewConversation {
  type: "new_conversation";
}
/**
 * A request to clear what the user allowed for the session.
 */
export interface ResetApprovals {
  type: "reset_approvals";
}

/** Version of the protocol these types describe, as sent in the snapshot. */
export const PROTOCOL_VERSION = 1;

/** An event sent by the agent to its clients. */
export type ServerEvent = AgentProtocol["server_event"];

/** A message sent by a client to the agent. */
export type ClientMessage = AgentProtocol["client_message"];

/** An event recorded in the transcript of the conversation, as sent in the snapshot. */
export type TranscriptEvent = Snapshot["transcript"][number];
