import { useState } from "react";
import { Button, ProgressBar, Spinner } from "react-bootstrap";

import type { ToolStep } from "../session";

/** Show a run of tool calls, collapsed to a one-line summary until the user opens it. */
export function ToolActivity({ steps, active }: { steps: ToolStep[]; active: boolean }) {
  const failed = steps.filter((step) => step.result?.error).length;
  const label =
    steps.length === 1 ? (steps[0].summary || steps[0].name) : `${steps.length} tool calls`;
  return (
    <div className="osa-tools">
      <details>
        <summary>
          {label}
          {failed ? <span className="text-danger"> ({failed} failed)</span> : null}
        </summary>
        {steps.map((step, index) => (
          <ToolStepView key={index} step={step} active={active} />
        ))}
      </details>
    </div>
  );
}

function ToolStepView({ step, active }: { step: ToolStep; active: boolean }) {
  const state = step.result
    ? step.result.error
      ? "failed"
      : "done"
    : active
      ? "running"
      : "no result";
  return (
    <div className="osa-tool-step">
      <div>
        <code>{step.name}</code>{" "}
        <span className={step.result?.error ? "text-danger" : "text-body-secondary"}>
          {state}
        </span>
      </div>
      {step.summary ? <div>{step.summary}</div> : null}
      {Object.keys(step.args).length ? (
        <details>
          <summary>Arguments</summary>
          <pre>{JSON.stringify(step.args, null, 2)}</pre>
        </details>
      ) : null}
      {step.result?.error ? <pre className="text-danger">{step.result.content}</pre> : null}
    </div>
  );
}

/** The tools that wait for a sequence to run, which an abort ends with the aborted outcome. */
const SEQUENCE_TOOLS = new Set(["execute_sequence", "get_execution_status"]);

/**
 * Show the tool call that is running and its latest progress, e.g. from a sequence, so that they
 * are visible without opening the tool calls.
 *
 * While the call waits for a sequence, it offers to abort the sequence. The agent's turn carries
 * on, and the call returns the aborted outcome. After a click it shows that the abort is being
 * made, for as long as this component is shown: give it a key for each step, so that the next
 * call offers it again.
 */
export function RunningStep({
  step,
  onAbort,
  disabled = false,
}: {
  step: ToolStep;
  /** called to abort the sequence; if not given, aborting isn't offered */
  onAbort?: () => void;
  /** whether aborting is disabled, e.g. while disconnected */
  disabled?: boolean;
}) {
  const [aborting, setAborting] = useState(false);
  const progress = step.progress;
  const total = progress?.total;
  const abortable = onAbort !== undefined && SEQUENCE_TOOLS.has(step.name);
  return (
    <div className="osa-running" aria-live="polite">
      <div className="d-flex align-items-start gap-2">
        <span>
          <Spinner animation="border" size="sm" className="me-2" aria-hidden />
          {step.summary || step.name}
        </span>
        {abortable ? (
          <Button
            size="sm"
            variant="outline-danger"
            className="osa-abort ms-auto flex-shrink-0 text-nowrap"
            disabled={disabled || aborting}
            onClick={() => {
              setAborting(true);
              onAbort();
            }}
          >
            {aborting ? "Aborting…" : "Abort sequence"}
          </Button>
        ) : null}
      </div>
      {progress && total ? (
        <ProgressBar
          className="osa-progress"
          now={progress.progress}
          max={total}
          aria-label={progress.message ?? "Progress"}
        />
      ) : null}
      {progress?.message ? (
        <div className="osa-progress-message text-body-secondary">{progress.message}</div>
      ) : null}
    </div>
  );
}
