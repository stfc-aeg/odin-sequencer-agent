import { memo, useLayoutEffect, useRef, type ReactNode } from "react";
import { Button, Spinner } from "react-bootstrap";
import Markdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

import { runningStep, type AgentItem, type Item, type ToolStep } from "../session";
import { FieldsItem, MessageItem, TableItem } from "./CommandOutput";
import { QuestionCard, type QuestionActions } from "./QuestionCard";
import { RunningStep, ToolActivity } from "./ToolActivity";

/** The user's actions in the conversation: answering questions and aborting a sequence. */
export interface TranscriptActions extends QuestionActions {
  abortSequence: () => void;
}

/** How close to the bottom, in pixels, counts as at the bottom for scrolling. */
const AT_BOTTOM = 40;

/**
 * Show the conversation, scrolling to follow it unless the user has scrolled up to read.
 */
export function Transcript({
  items,
  actions,
  disabled,
  examplePrompts,
  onExample,
}: {
  items: Item[];
  actions: TranscriptActions;
  /** whether answering questions and aborting are disabled, e.g. while disconnected */
  disabled: boolean;
  /** prompts offered while the conversation is empty */
  examplePrompts: string[];
  onExample?: (text: string) => void;
}) {
  const scroller = useRef<HTMLDivElement>(null);
  const atBottom = useRef(true);
  useLayoutEffect(() => {
    const element = scroller.current;
    if (element && atBottom.current) {
      element.scrollTop = element.scrollHeight;
    }
  }, [items]);
  return (
    <div
      className="osa-transcript"
      ref={scroller}
      onScroll={(event) => {
        const element = event.currentTarget;
        atBottom.current =
          element.scrollHeight - element.scrollTop - element.clientHeight < AT_BOTTOM;
      }}
    >
      <div className="osa-transcript-inner">
        {items.length === 0 ? (
          <Welcome examplePrompts={examplePrompts} onExample={disabled ? undefined : onExample} />
        ) : null}
        {items.map((item) => (
          <ItemView key={item.key} item={item} actions={actions} disabled={disabled} />
        ))}
      </div>
    </div>
  );
}

function Welcome({
  examplePrompts,
  onExample,
}: {
  examplePrompts: string[];
  onExample?: (text: string) => void;
}) {
  return (
    <div className="osa-welcome text-body-secondary">
      <p>Ask the agent to list, run or explain sequences, or type /help for the commands.</p>
      {examplePrompts.map((text) => (
        <Button
          key={text}
          size="sm"
          variant="outline-secondary"
          disabled={!onExample}
          onClick={() => onExample?.(text)}
        >
          {text}
        </Button>
      ))}
    </div>
  );
}

const ItemView = memo(function ItemView({
  item,
  actions,
  disabled,
}: {
  item: Item;
  actions: TranscriptActions;
  disabled: boolean;
}) {
  switch (item.kind) {
    case "user":
      return (
        <Row who="user">
          <div className="osa-bubble">{item.text}</div>
        </Row>
      );
    case "agent":
      return (
        <Row who="agent">
          <AgentReply reply={item} actions={actions} disabled={disabled} />
        </Row>
      );
    case "message":
      return <MessageItem message={item.message} />;
    case "table":
      return <TableItem table={item.table} />;
    case "fields":
      return <FieldsItem fields={item.fields} />;
  }
});

function Row({ who, children }: { who: "user" | "agent"; children: ReactNode }) {
  return (
    <div className={`osa-row osa-${who}`}>
      <div className="osa-avatar" aria-label={who === "user" ? "You" : "Agent"}>
        {who === "user" ? <PersonIcon /> : <AgentIcon />}
      </div>
      {children}
    </div>
  );
}

function AgentReply({
  reply,
  actions,
  disabled,
}: {
  reply: AgentItem;
  actions: TranscriptActions;
  disabled: boolean;
}) {
  const last = reply.parts.at(-1);
  // At the end of the reply: the tool call running, or that the agent is thinking until it has
  // something to show
  const running = reply.active ? runningStep(reply) : undefined;
  const nothingNew = last === undefined || last.kind === "question" || last.kind === "message";
  const thinking = reply.active && !running && nothingNew;
  return (
    <div className="osa-bubble">
      {reply.parts.map((part, index) => {
        switch (part.kind) {
          case "text":
            return <MarkdownText key={index} text={part.text} />;
          case "tools":
            return <ToolActivity key={index} steps={part.steps} active={reply.active} />;
          case "message":
            return <MessageItem key={index} message={part.message} inReply />;
          case "question":
            return (
              <QuestionCard
                key={index}
                question={part.question}
                actions={actions}
                disabled={disabled}
              />
            );
        }
      })}
      {running ? (
        <RunningStep
          // A new component for each call, so that one being aborted doesn't hide the offer from
          // the next
          key={stepIndex(reply, running)}
          step={running}
          onAbort={actions.abortSequence}
          disabled={disabled}
        />
      ) : null}
      {thinking ? (
        <span className="text-body-secondary">
          <Spinner animation="grow" size="sm" className="me-1" aria-hidden />
          Thinking…
        </span>
      ) : null}
    </div>
  );
}

/** Return the position of a tool call among all the reply's tool calls. */
function stepIndex(reply: AgentItem, step: ToolStep): number {
  return reply.parts.flatMap((part) => (part.kind === "tools" ? part.steps : [])).indexOf(step);
}

const MARKDOWN_COMPONENTS: Components = {
  table: ({ node, ...props }) => (
    <div className="table-responsive">
      <table className="table table-sm" {...props} />
    </div>
  ),
  a: ({ node, ...props }) => <a target="_blank" rel="noreferrer" {...props} />,
};

const MarkdownText = memo(function MarkdownText({ text }: { text: string }) {
  return (
    <div className="osa-markdown">
      <Markdown remarkPlugins={[remarkGfm]} components={MARKDOWN_COMPONENTS}>
        {text}
      </Markdown>
    </div>
  );
});

function PersonIcon() {
  return (
    <svg viewBox="0 0 16 16" fill="currentColor" aria-hidden>
      <path d="M8 8a3 3 0 1 0 0-6 3 3 0 0 0 0 6Zm-5 6s-1 0-1-1 1-4 6-4 6 3 6 4-1 1-1 1H3Z" />
    </svg>
  );
}

function AgentIcon() {
  return (
    <svg viewBox="0 0 16 16" fill="currentColor" aria-hidden>
      <path d="M8 1a.75.75 0 0 1 .75.75V3h2.5A2.75 2.75 0 0 1 14 5.75v4.5A2.75 2.75 0 0 1 11.25 13h-6.5A2.75 2.75 0 0 1 2 10.25v-4.5A2.75 2.75 0 0 1 4.75 3h2.5V1.75A.75.75 0 0 1 8 1ZM5.75 7a1 1 0 1 0 0 2 1 1 0 0 0 0-2Zm4.5 0a1 1 0 1 0 0 2 1 1 0 0 0 0-2ZM5 14.25a.75.75 0 0 1 .75-.75h4.5a.75.75 0 0 1 0 1.5h-4.5a.75.75 0 0 1-.75-.75Z" />
    </svg>
  );
}
