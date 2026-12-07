import { Alert, Table } from "react-bootstrap";

import type { FieldsEvent, TableEvent, TextMessage } from "../protocol";

const VARIANTS: Record<TextMessage["level"], string> = {
  info: "light",
  warning: "warning",
  error: "danger",
};

/**
 * Show a message from the agent, e.g. that it connected, or an error.
 *
 * @param inReply whether the message is shown in the agent's reply, rather than on its own
 */
export function MessageItem({ message, inReply = false }: { message: TextMessage; inReply?: boolean }) {
  const placement = inReply ? "osa-reply-message" : "osa-command-output";
  if (message.level === "info") {
    return <div className={`${placement} text-body-secondary small`}>{message.text}</div>;
  }
  return (
    <Alert variant={VARIANTS[message.level]} className={`${placement} py-2`}>
      {message.text}
    </Alert>
  );
}

/** Show a table from a slash command, e.g. /sequences. */
export function TableItem({ table }: { table: TableEvent }) {
  return (
    <div className="osa-command-output">
      <div className="fw-semibold">{table.title}</div>
      <Table size="sm" striped responsive>
        <thead>
          <tr>
            {table.columns.map((column, index) => (
              <th key={index}>{column}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {table.rows.map((row, r) => (
            <tr key={r}>
              {row.map((cell, c) => (
                <td key={c}>{cell}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </Table>
    </div>
  );
}

/** Show named values from a slash command, e.g. /status. */
export function FieldsItem({ fields }: { fields: FieldsEvent }) {
  return (
    <div className="osa-command-output">
      <div className="fw-semibold">{fields.title}</div>
      <Table size="sm" responsive>
        <tbody>
          {fields.fields.map(([name, value], index) => (
            <tr key={index}>
              <th scope="row" className="osa-name fw-normal text-body-secondary">
                {name}
              </th>
              <td>{value}</td>
            </tr>
          ))}
        </tbody>
      </Table>
    </div>
  );
}
