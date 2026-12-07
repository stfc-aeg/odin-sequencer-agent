import { useError } from "@dssg/odin-react";

import "./agent.css";
import { PromptInput } from "./components/PromptInput";
import { StatusBar } from "./components/StatusBar";
import { Transcript } from "./components/Transcript";
import { pendingQuestions } from "./session";
import { useAgentSession, type AgentSession } from "./useAgentSession";

export interface OdinSequencerAgentProps {
  /**
   * URL of the agent's WebSocket, e.g. "ws://host:8090/ws". Defaults to "ws" relative to the page,
   * which is right when the agent serves the app itself.
   */
  url?: string;
}

/**
 * A chat with the odin-sequencer agent: the conversation, a prompt box and the session status.
 *
 * It fills the height of its container, so give the container a height. Errors in the connection
 * are reported to odin-react's error context, so render it inside an OdinErrorContext.
 */
export function OdinSequencerAgent({ url }: OdinSequencerAgentProps) {
  const { setError } = useError();
  const session = useAgentSession({ url, onError: setError });
  return <AgentChat session={session} />;
}

/** The chat, given a session: for apps that call useAgentSession themselves. */
export function AgentChat({ session }: { session: AgentSession }) {
  const { state, connection } = session;
  const open = connection === "open";
  const { busy } = state.status;
  return (
    <div className="osa-chat">
      <Transcript
        items={state.items}
        actions={session}
        disabled={!open}
        examplePrompts={state.examplePrompts}
        onExample={busy ? undefined : session.sendPrompt}
      />
      <PromptInput
        canSend={open && !busy}
        canStop={open && busy && !state.status.activity}
        onSend={session.sendPrompt}
        onStop={session.cancel}
      />
      <StatusBar
        status={state.status}
        connection={connection}
        waiting={pendingQuestions(state).length > 0}
      />
    </div>
  );
}
