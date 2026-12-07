import { useState } from "react";
import { Badge, Button, Card, Form, Table } from "react-bootstrap";

import type { ApprovalResponse, Resolved } from "../protocol";
import type { Question } from "../session";

export interface QuestionActions {
  approve: (id: string, decision: ApprovalResponse["decision"], reason?: string) => void;
  confirm: (id: string, confirmed: boolean) => void;
}

/** Show a question from the agent, with buttons to answer it until it is resolved. */
export function QuestionCard({
  question,
  actions,
  disabled,
}: {
  question: Question;
  actions: QuestionActions;
  /** whether answering is disabled, e.g. while disconnected */
  disabled: boolean;
}) {
  const { resolution } = question;
  return (
    <Card className="osa-question" border={resolution ? undefined : "warning"}>
      <Card.Body>
        {question.kind === "approval" ? (
          <>
            <Card.Title as="div" className="fs-6 fw-semibold">
              Approve: {question.request.summary}
            </Card.Title>
            {question.request.details.length ? (
              <Table size="sm" className="mb-2">
                <tbody>
                  {question.request.details.map(([name, value], index) => (
                    <tr key={index}>
                      <th scope="row" className="osa-name fw-normal text-body-secondary">
                        {name}
                      </th>
                      <td>{value}</td>
                    </tr>
                  ))}
                </tbody>
              </Table>
            ) : null}
            {resolution ? (
              <Outcome resolution={resolution} />
            ) : (
              <ApprovalButtons
                id={question.request.id}
                scopeLabel={question.request.scope_label}
                approve={actions.approve}
                disabled={disabled}
              />
            )}
          </>
        ) : (
          <>
            <Card.Text>{question.request.question}</Card.Text>
            {resolution ? (
              <Outcome resolution={resolution} />
            ) : (
              <div className="d-flex gap-2">
                <Button
                  size="sm"
                  disabled={disabled}
                  onClick={() => actions.confirm(question.request.id, true)}
                >
                  Yes
                </Button>
                <Button
                  size="sm"
                  variant="outline-secondary"
                  disabled={disabled}
                  onClick={() => actions.confirm(question.request.id, false)}
                >
                  No
                </Button>
              </div>
            )}
          </>
        )}
      </Card.Body>
    </Card>
  );
}

function ApprovalButtons({
  id,
  scopeLabel,
  approve,
  disabled,
}: {
  id: string;
  scopeLabel: string;
  approve: QuestionActions["approve"];
  disabled: boolean;
}) {
  // Rejecting asks for an optional reason, which is passed to the agent
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  if (rejecting) {
    return (
      <Form
        className="d-flex gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          approve(id, "reject", reason.trim());
        }}
      >
        <Form.Control
          size="sm"
          autoFocus
          placeholder="Reason for rejecting (optional)"
          aria-label="Reason for rejecting"
          value={reason}
          onChange={(event) => setReason(event.target.value)}
        />
        <Button size="sm" variant="danger" type="submit" disabled={disabled}>
          Reject
        </Button>
        <Button size="sm" variant="outline-secondary" onClick={() => setRejecting(false)}>
          Back
        </Button>
      </Form>
    );
  }
  return (
    <div className="d-flex flex-wrap gap-2">
      <Button size="sm" variant="success" disabled={disabled} onClick={() => approve(id, "approve")}>
        Approve
      </Button>
      {scopeLabel ? (
        <Button
          size="sm"
          variant="outline-success"
          disabled={disabled}
          onClick={() => approve(id, "always")}
        >
          Always allow {scopeLabel}
        </Button>
      ) : null}
      <Button
        size="sm"
        variant="outline-danger"
        disabled={disabled}
        onClick={() => setRejecting(true)}
      >
        Reject…
      </Button>
    </div>
  );
}

const OUTCOMES: Record<Resolved["outcome"], [string, string]> = {
  approve: ["Approved", "success"],
  always: ["Approved, and allowed for the session", "success"],
  reject: ["Rejected", "danger"],
  yes: ["Yes", "primary"],
  no: ["No", "secondary"],
  cancelled: ["Cancelled", "secondary"],
};

function Outcome({ resolution }: { resolution: Resolved }) {
  const [label, variant] = OUTCOMES[resolution.outcome];
  return (
    <div>
      <Badge bg={variant}>{label}</Badge>
      {resolution.reason ? <span className="ms-2">{resolution.reason}</span> : null}
    </div>
  );
}
