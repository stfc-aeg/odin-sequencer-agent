/**
 * A React hook connecting to the odin-sequencer agent's WebSocket and keeping its session state.
 */

import { useCallback, useEffect, useReducer, useRef, useState } from "react";

import type { ApprovalResponse, ClientMessage, ServerEvent } from "./protocol";
import { initialState, reduce, type SessionState } from "./session";

/** State of the connection to the agent. */
export type ConnectionState = "connecting" | "open" | "closed";

export interface AgentSessionOptions {
  /**
   * URL of the agent's WebSocket. Defaults to "ws" relative to the page, which is right when the
   * agent serves the app itself, and in development behind the Vite proxy.
   */
  url?: string;
  /** Called when the connection is lost or a message cannot be understood. */
  onError?: (error: Error) => void;
}

export interface AgentSession {
  connection: ConnectionState;
  state: SessionState;
  /** Send a prompt, or a slash command such as /help. */
  sendPrompt: (text: string) => void;
  /** Answer an approval request. */
  approve: (id: string, decision: ApprovalResponse["decision"], reason?: string) => void;
  /** Answer a yes/no question. */
  confirm: (id: string, confirmed: boolean) => void;
  /** Cancel the current turn, or the question being asked. */
  cancel: () => void;
  /**
   * Abort the running sequence: straight away during a turn, which carries on so that the agent
   * reports the outcome, or otherwise after the agent asks for confirmation, as for /abort.
   */
  abortSequence: () => void;
  /** Start a new conversation, clearing the transcript. */
  newConversation: () => void;
  /** Clear the tool calls allowed for the session. */
  resetApprovals: () => void;
}

/** Delays before reconnecting, in milliseconds: doubling from the first to the last. */
export const RECONNECT_DELAY = { first: 500, last: 10000 };

/** Return the default URL of the agent's WebSocket, relative to the page. */
export function defaultUrl(location: Location = window.location): string {
  const url = new URL("ws", location.href);
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  url.hash = "";
  return url.href;
}

/**
 * Connect to the agent and follow its session, reconnecting if the connection is lost.
 *
 * The agent sends a snapshot of the session on each connection, so the state is complete again
 * after reconnecting. Messages sent while the connection is not open are dropped: the session
 * shows that it is disconnected, and the user's controls should be disabled.
 */
export function useAgentSession({ url, onError }: AgentSessionOptions = {}): AgentSession {
  const [state, dispatch] = useReducer(reduce, initialState);
  const [connection, setConnection] = useState<ConnectionState>("connecting");
  const socket = useRef<WebSocket | null>(null);
  // Kept in a ref, so that a new callback on each render does not reconnect
  const reportError = useRef(onError);
  useEffect(() => {
    reportError.current = onError;
  }, [onError]);

  useEffect(() => {
    const target = url ?? defaultUrl();
    let delay = RECONNECT_DELAY.first;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;

    const connect = () => {
      setConnection("connecting");
      const ws = new WebSocket(target);
      socket.current = ws;
      ws.onopen = () => {
        delay = RECONNECT_DELAY.first;
        setConnection("open");
      };
      ws.onmessage = (message: MessageEvent<string>) => {
        let event: ServerEvent;
        try {
          event = JSON.parse(message.data) as ServerEvent;
        } catch {
          reportError.current?.(new Error(`Invalid message from the agent: ${message.data}`));
          return;
        }
        dispatch(event);
      };
      ws.onclose = () => {
        if (socket.current === ws) {
          socket.current = null;
        }
        if (stopped) {
          return;
        }
        setConnection("closed");
        reportError.current?.(
          new Error(`Lost the connection to the agent; reconnecting in ${delay / 1000} s`),
        );
        timer = setTimeout(connect, delay);
        delay = Math.min(delay * 2, RECONNECT_DELAY.last);
      };
    };

    connect();
    return () => {
      stopped = true;
      clearTimeout(timer);
      socket.current?.close();
      socket.current = null;
    };
  }, [url]);

  const send = useCallback((message: ClientMessage) => {
    if (socket.current?.readyState === WebSocket.OPEN) {
      socket.current.send(JSON.stringify(message));
    }
  }, []);

  return {
    connection,
    state,
    sendPrompt: useCallback((text) => send({ type: "prompt", text }), [send]),
    approve: useCallback(
      (id, decision, reason = "") => send({ type: "approval_response", id, decision, reason }),
      [send],
    ),
    confirm: useCallback(
      (id, confirmed) => send({ type: "confirm_response", id, confirmed }),
      [send],
    ),
    cancel: useCallback(() => send({ type: "cancel" }), [send]),
    abortSequence: useCallback(() => send({ type: "abort_sequence" }), [send]),
    newConversation: useCallback(() => send({ type: "new_conversation" }), [send]),
    resetApprovals: useCallback(() => send({ type: "reset_approvals" }), [send]),
  };
}
