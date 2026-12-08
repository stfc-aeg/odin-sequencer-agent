import type { ReactNode } from "react";
import { Button, Offcanvas } from "react-bootstrap";

import type { AgentSession } from "../useAgentSession";
import { SIDEBAR_ID, type SidebarState } from "../useSidebar";

/**
 * The session's actions, the example prompts and the slash commands, for the side of the chat.
 *
 * Clicking a command puts it in the prompt box, through onCommand, rather than sending it, since
 * some take arguments. onDone is called after any action, e.g. to close a drawer.
 */
export function Sidebar({
  session,
  onCommand,
  onDone,
}: {
  session: AgentSession;
  onCommand: (text: string) => void;
  onDone?: () => void;
}) {
  const { state, connection } = session;
  // The agent refuses prompts, which these actions are, while it is busy
  const ready = connection === "open" && !state.status.busy;
  const act = (action: () => void) => () => {
    action();
    onDone?.();
  };
  return (
    <div className="osa-sidebar-content">
      <section>
        <h2>Session</h2>
        <div className="d-grid gap-2">
          <Button
            size="sm"
            variant="outline-primary"
            disabled={!ready}
            onClick={act(session.newConversation)}
          >
            New conversation
          </Button>
          <Button
            size="sm"
            variant="outline-secondary"
            disabled={!ready}
            onClick={act(session.resetApprovals)}
            title="Ask again before every tool call that may change the system"
          >
            Reset approvals
          </Button>
        </div>
      </section>
      {state.examplePrompts.length ? (
        <section>
          <h2>Examples</h2>
          <div className="list-group">
            {state.examplePrompts.map((text) => (
              <ListButton key={text} disabled={!ready} onClick={act(() => session.sendPrompt(text))}>
                {text}
              </ListButton>
            ))}
          </div>
        </section>
      ) : null}
      {state.commands.length ? (
        <section>
          <h2>Commands</h2>
          <div className="list-group">
            {state.commands.map((command) => (
              <ListButton key={command.name} onClick={act(() => onCommand(`/${command.name} `))}>
                <code>/{command.name}</code>
                <div className="osa-command-help">{command.help}</div>
              </ListButton>
            ))}
          </div>
        </section>
      ) : null}
    </div>
  );
}

/**
 * A button in a list group. Unlike react-bootstrap's ListGroup.Item, a disabled one is a disabled
 * button, which can't be focused.
 */
function ListButton({
  disabled = false,
  onClick,
  children,
}: {
  disabled?: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      className="list-group-item list-group-item-action"
      disabled={disabled}
      onClick={onClick}
    >
      {children}
    </button>
  );
}

/** Show the sidebar's content beside the chat, or in a drawer, as its state says. */
export function SidebarPanel({ state, children }: { state: SidebarState; children: ReactNode }) {
  if (state.wide) {
    return state.open ? (
      <aside id={SIDEBAR_ID} className="osa-sidebar" aria-label="Agent sidebar">
        {children}
      </aside>
    ) : null;
  }
  return (
    <Offcanvas
      id={SIDEBAR_ID}
      show={state.open}
      onHide={state.close}
      placement="start"
      className="osa-sidebar-drawer"
      aria-labelledby={`${SIDEBAR_ID}-title`}
    >
      <Offcanvas.Header closeButton>
        <Offcanvas.Title id={`${SIDEBAR_ID}-title`}>Sequencer agent</Offcanvas.Title>
      </Offcanvas.Header>
      <Offcanvas.Body>{children}</Offcanvas.Body>
    </Offcanvas>
  );
}

/** The button that shows or hides the sidebar. */
export function SidebarToggle({ state }: { state: SidebarState }) {
  return (
    <Button
      variant="link"
      size="sm"
      className="osa-sidebar-toggle"
      aria-label={state.open ? "Hide the sidebar" : "Show the sidebar"}
      aria-expanded={state.open}
      aria-controls={SIDEBAR_ID}
      onClick={state.toggle}
    >
      <svg viewBox="0 0 16 16" fill="currentColor" aria-hidden>
        <path d="M0 3a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H2a2 2 0 0 1-2-2V3Zm5-1v12h9a1 1 0 0 0 1-1V3a1 1 0 0 0-1-1H5ZM4 2H2a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h2V2Z" />
      </svg>
    </Button>
  );
}
