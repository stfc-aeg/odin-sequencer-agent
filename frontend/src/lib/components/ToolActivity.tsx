import { ProgressBar, Spinner } from "react-bootstrap";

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

/**
 * Show the tool call that is running and its latest progress, e.g. from a sequence, so that they
 * are visible without opening the tool calls.
 */
export function RunningStep({ step }: { step: ToolStep }) {
  const progress = step.progress;
  const total = progress?.total;
  return (
    <div className="osa-running" aria-live="polite">
      <div>
        <Spinner animation="border" size="sm" className="me-2" aria-hidden />
        {step.summary || step.name}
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
