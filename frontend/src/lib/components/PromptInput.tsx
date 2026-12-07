import { useState, type KeyboardEvent } from "react";
import { Button, Form } from "react-bootstrap";

const MAX_ROWS = 6;

/**
 * The box for the user's prompts, pinned below the conversation.
 *
 * Enter sends the prompt and Shift+Enter starts a new line. The user can type while the agent is
 * busy, but not send; Stop then cancels the agent's turn.
 */
export function PromptInput({
  canSend,
  canStop,
  onSend,
  onStop,
}: {
  /** whether a prompt can be sent now */
  canSend: boolean;
  /** whether to offer Stop, to cancel the agent's turn */
  canStop: boolean;
  onSend: (text: string) => void;
  onStop: () => void;
}) {
  const [text, setText] = useState("");
  const send = () => {
    if (canSend && text.trim()) {
      onSend(text.trim());
      setText("");
    }
  };
  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      send();
    }
  };
  const rows = Math.min(MAX_ROWS, Math.max(1, text.split("\n").length));
  return (
    <Form
      className="osa-input d-flex gap-2 align-items-end"
      onSubmit={(event) => {
        event.preventDefault();
        send();
      }}
    >
      <Form.Control
        as="textarea"
        rows={rows}
        value={text}
        placeholder="Ask the agent, or type /help"
        aria-label="Prompt"
        onChange={(event) => setText(event.target.value)}
        onKeyDown={onKeyDown}
      />
      {/* Separate elements (keys), so that a click can't land on Send just as it becomes Stop */}
      {canStop ? (
        <Button key="stop" variant="outline-danger" onClick={onStop}>
          Stop
        </Button>
      ) : (
        <Button key="send" type="submit" disabled={!canSend || !text.trim()}>
          Send
        </Button>
      )}
    </Form>
  );
}
