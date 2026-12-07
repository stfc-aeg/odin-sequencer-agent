import { Spinner } from "react-bootstrap";

import type { Status } from "../protocol";
import type { ConnectionState } from "../useAgentSession";

const CONNECTION_TEXT: Record<Exclude<ConnectionState, "open">, string> = {
  connecting: "Connecting to the agent…",
  closed: "Disconnected from the agent; reconnecting…",
};

/** Show the session's status: the model, the connection and tokens, and what the agent is doing. */
export function StatusBar({
  status,
  connection,
  waiting = false,
}: {
  status: Status;
  connection: ConnectionState;
  /** whether the agent is waiting for the user to answer a question */
  waiting?: boolean;
}) {
  const details = [status.model, status.connection, status.tokens && `tokens: ${status.tokens}`]
    .filter(Boolean)
    .join(" │ ");
  let activity: string | null = null;
  if (connection !== "open") {
    activity = CONNECTION_TEXT[connection];
  } else if (status.activity) {
    activity = status.activity;
  } else if (waiting) {
    activity = "Waiting for your answer…";
  } else if (status.busy) {
    activity = "Working…";
  }
  return (
    <div className="osa-status" role="status">
      <span>{details}</span>
      {activity ? (
        <span className={connection === "closed" ? "text-danger" : undefined}>
          {connection === "closed" || waiting ? null : (
            <Spinner animation="border" size="sm" className="me-1" aria-hidden />
          )}
          {activity}
        </span>
      ) : null}
    </div>
  );
}
