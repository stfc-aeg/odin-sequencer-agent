import { useError } from "@dssg/odin-react";
import { useCallback, useRef, useState } from "react";

import "./agent.css";
import { PromptInput } from "./components/PromptInput";
import { Sidebar, SidebarPanel, SidebarToggle } from "./components/Sidebar";
import { StatusBar } from "./components/StatusBar";
import { Transcript } from "./components/Transcript";
import { pendingQuestions } from "./session";
import { useAgentSession, type AgentSession } from "./useAgentSession";
import { useSidebar } from "./useSidebar";

export interface OdinSequencerAgentProps {
  /**
   * URL of the agent's WebSocket, e.g. "ws://host:8090/ws". Defaults to "ws" relative to the page,
   * which is right when the agent serves the app itself.
   */
  url?: string;
  /** whether to show the sidebar, with the session's actions and the commands; by default true */
  sidebar?: boolean;
}

/**
 * A chat with the odin-sequencer agent: the conversation, a prompt box and the session status,
 * beside a sidebar with the session's actions, example prompts and commands.
 *
 * It fills the height of its container, so give the container a height. Errors in the connection
 * are reported to odin-react's error context, so render it inside an OdinErrorContext.
 */
export function OdinSequencerAgent({ url, sidebar = true }: OdinSequencerAgentProps) {
  const { setError } = useError();
  const session = useAgentSession({ url, onError: setError });
  return <AgentChat session={session} sidebar={sidebar} />;
}

/** The chat, given a session: for apps that call useAgentSession themselves. */
export function AgentChat({ session, sidebar = true }: { session: AgentSession; sidebar?: boolean }) {
  const { state, connection } = session;
  const open = connection === "open";
  const { busy } = state.status;
  const panel = useSidebar();
  const [draft, setDraft] = useState("");
  const input = useRef<HTMLTextAreaElement>(null);
  // During a turn, /abort is the one prompt the agent takes, to abort the running sequence
  const abortTyped = isAbortCommand(draft);
  const editPrompt = useCallback((text: string) => {
    setDraft(text);
    input.current?.focus();
  }, []);
  return (
    <div className="osa-layout">
      {sidebar ? (
        <SidebarPanel state={panel}>
          <Sidebar session={session} onCommand={editPrompt} onDone={panel.close} />
        </SidebarPanel>
      ) : null}
      <div className="osa-chat">
        {sidebar ? (
          <div className="osa-toolbar">
            <SidebarToggle state={panel} />
          </div>
        ) : null}
        <Transcript
          items={state.items}
          actions={session}
          disabled={!open}
          examplePrompts={state.examplePrompts}
          onExample={busy ? undefined : session.sendPrompt}
        />
        <PromptInput
          text={draft}
          onTextChange={setDraft}
          canSend={open && (!busy || (abortTyped && !state.status.activity))}
          canStop={open && busy && !state.status.activity && !abortTyped}
          onSend={session.sendPrompt}
          onStop={session.cancel}
          inputRef={input}
        />
        <StatusBar
          status={state.status}
          connection={connection}
          waiting={pendingQuestions(state).length > 0}
        />
      </div>
    </div>
  );
}

/** Return whether a prompt is the /abort command, as the agent recognises it. */
function isAbortCommand(text: string): boolean {
  return text.trim().split(/\s+/)[0].toLowerCase() === "/abort";
}
