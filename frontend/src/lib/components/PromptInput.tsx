import type { KeyboardEvent, Ref } from "react";
import { Button, Form } from "react-bootstrap";

const MAX_ROWS = 6;

/**
 * The box for the user's prompts, pinned below the conversation.
 *
 * Enter sends the prompt and Shift+Enter starts a new line. The user can type while the agent is
 * busy, but not send, apart from /abort to abort the running sequence; Stop then cancels the
 * agent's turn. The text is kept by the parent, so that
 * it can put text in the box too, e.g. a command chosen in the sidebar.
 */
export function PromptInput({
  text,
  onTextChange,
  canSend,
  canStop,
  onSend,
  onStop,
  inputRef,
}: {
  /** the text in the box */
  text: string;
  onTextChange: (text: string) => void;
  /** whether a prompt can be sent now */
  canSend: boolean;
  /** whether to offer Stop, to cancel the agent's turn, instead of Send */
  canStop: boolean;
  onSend: (text: string) => void;
  onStop: () => void;
  /** ref to the text box, e.g. to focus it */
  inputRef?: Ref<HTMLTextAreaElement>;
}) {
  const send = () => {
    if (canSend && text.trim()) {
      onSend(text.trim());
      onTextChange("");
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
        ref={inputRef}
        rows={rows}
        value={text}
        placeholder="Ask the agent, or type /help"
        aria-label="Prompt"
        onChange={(event) => onTextChange(event.target.value)}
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
