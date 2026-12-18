"""protocol.py - messages exchanged between the agent's web interface and browsers.

The web interface and its browser clients exchange JSON messages over a WebSocket, each with a
"type" field. The server sends events: a snapshot when a client connects, then events as the
session progresses. Every client receives every event, so that all browser tabs show the same
conversation. Clients send prompts, answers to the server's questions, and requests to cancel.

The messages are defined as pydantic models. Their JSON Schema, printed by running this module,
is used to generate the TypeScript types of the agent's web app:

    python -m odin_sequencer_agent.web.protocol > agent_protocol.json

PROTOCOL_VERSION is sent in the snapshot, and is increased with any incompatible change, so that a
web app built for another version can say so clearly.

Tim Nicholls, STFC Detector Systems Software Group.
"""

import json
from typing import Annotated, Any, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

PROTOCOL_VERSION = 1


class _Message(BaseModel):
    """Base class of all messages, rejecting unknown fields.

    In the serialization schema, used for server events, fields with defaults are required,
    since they are always present in the JSON sent.
    """

    model_config = ConfigDict(extra="forbid", json_schema_serialization_defaults_required=True)


# Events sent by the server. The type field has a default, so that events are simple to create;
# their schema is generated in serialization mode, in which it is required.


class TextMessage(_Message):
    """A message to the user, e.g. that the agent connected, or an error."""

    type: Literal["message"] = "message"
    level: Literal["info", "warning", "error"]
    text: str


class TableEvent(_Message):
    """A table, e.g. the sequences listed by /sequences."""

    type: Literal["table"] = "table"
    title: str
    columns: list[str]
    rows: list[list[str]]


class FieldsEvent(_Message):
    """Named values, e.g. the execution status shown by /status."""

    type: Literal["fields"] = "fields"
    title: str
    fields: list[tuple[str, str]]


class UserPrompt(_Message):
    """A prompt the user sent, as accepted by the agent."""

    type: Literal["user_prompt"] = "user_prompt"
    text: str


class TurnStart(_Message):
    """The agent started working on a prompt, or resumed after an approval."""

    type: Literal["turn_start"] = "turn_start"


class ReplyDelta(_Message):
    """The next part of the agent's reply, which is Markdown."""

    type: Literal["reply_delta"] = "reply_delta"
    text: str


class ToolCallEvent(_Message):
    """A tool call made by the agent."""

    type: Literal["tool_call"] = "tool_call"
    name: str
    args: dict[str, Any]
    #: the call formatted compactly, e.g. "execute_sequence(name='add')"
    summary: str


class ToolResultEvent(_Message):
    """A tool call finished, with its result, which describes the error if it failed."""

    type: Literal["tool_result"] = "tool_result"
    content: str
    error: bool


class ProgressEvent(_Message):
    """Progress reported by the server while a tool call runs, e.g. a sequence's progress."""

    type: Literal["progress"] = "progress"
    progress: float
    total: Optional[float] = None
    message: Optional[str] = None


class TurnEnd(_Message):
    """The agent finished working, or paused for approval."""

    type: Literal["turn_end"] = "turn_end"


class ApprovalRequest(_Message):
    """A tool call that needs the user's approval, described in plain language."""

    type: Literal["approval_request"] = "approval_request"
    id: str
    #: what the call does, e.g. "Run sequence add"
    summary: str
    #: details of the call as (name, value) pairs, e.g. sequence parameters
    details: list[tuple[str, str]]
    #: what "always allow" would allow, e.g. "sequence add"
    scope_label: str


class ConfirmRequest(_Message):
    """A yes/no question, e.g. whether to abort a sequence left running."""

    type: Literal["confirm_request"] = "confirm_request"
    id: str
    question: str


class Resolved(_Message):
    """A request was answered, in any tab, or cancelled."""

    type: Literal["resolved"] = "resolved"
    id: str
    outcome: Literal["approve", "reject", "always", "yes", "no", "cancelled"]
    reason: str = ""


class Status(_Message):
    """Status of the session: the model, the connection, token usage and whether it is busy."""

    type: Literal["status"] = "status"
    model: str = ""
    connection: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    #: the token usage formatted compactly, e.g. "1.5k in, 20 out"
    tokens: str = ""
    #: True while the agent is working, when prompts are not accepted
    busy: bool
    #: what the agent is busy with outside a turn, e.g. starting, or "" if nothing
    activity: str = ""


class Cleared(_Message):
    """The conversation was cleared, e.g. a new conversation was started."""

    type: Literal["cleared"] = "cleared"


class CommandInfo(_Message):
    """A slash command, for completion in the prompt box."""

    name: str
    help: str
    #: completions for the command's first argument
    arguments: list[str]


#: events kept in the transcript, which is replayed to clients that connect later
TranscriptEvent = Annotated[
    Union[
        TextMessage, TableEvent, FieldsEvent, UserPrompt, TurnStart, ReplyDelta, ToolCallEvent,
        ToolResultEvent, ProgressEvent, TurnEnd, ApprovalRequest, ConfirmRequest, Resolved,
    ],
    Field(discriminator="type"),
]


class Snapshot(_Message):
    """The state of the session, sent when a client connects."""

    type: Literal["snapshot"] = "snapshot"
    version: int = PROTOCOL_VERSION
    #: events so far, oldest first; consecutive reply parts are combined
    transcript: list[TranscriptEvent]
    commands: list[CommandInfo]
    status: Status
    example_prompts: list[str]


#: any event sent by the server
ServerEvent = Annotated[
    Union[
        TextMessage, TableEvent, FieldsEvent, UserPrompt, TurnStart, ReplyDelta, ToolCallEvent,
        ToolResultEvent, ProgressEvent, TurnEnd, ApprovalRequest, ConfirmRequest, Resolved,
        Status, Cleared, Snapshot,
    ],
    Field(discriminator="type"),
]


# Messages sent by clients. The type field is required.


class PromptMessage(_Message):
    """A prompt or slash command from the user."""

    type: Literal["prompt"]
    text: str


class ApprovalResponse(_Message):
    """The user's answer to an approval request."""

    type: Literal["approval_response"]
    id: str
    decision: Literal["approve", "reject", "always"]
    reason: str = ""


class ConfirmResponse(_Message):
    """The user's answer to a yes/no question."""

    type: Literal["confirm_response"]
    id: str
    confirmed: bool


class CancelMessage(_Message):
    """A request to cancel the current turn, or a question being asked."""

    type: Literal["cancel"]


class AbortSequence(_Message):
    """A request to abort the running sequence.

    During a turn, the sequence is aborted without confirmation and the turn carries on, so that
    the agent reports the outcome. Otherwise the agent asks for confirmation, as for /abort.
    """

    type: Literal["abort_sequence"]


class NewConversation(_Message):
    """A request to start a new conversation, clearing the transcript."""

    type: Literal["new_conversation"]


class ResetApprovals(_Message):
    """A request to clear what the user allowed for the session."""

    type: Literal["reset_approvals"]


#: any message sent by a client
ClientMessage = Annotated[
    Union[
        PromptMessage, ApprovalResponse, ConfirmResponse, CancelMessage, AbortSequence,
        NewConversation, ResetApprovals,
    ],
    Field(discriminator="type"),
]

client_message_adapter: TypeAdapter[ClientMessage] = TypeAdapter(ClientMessage)


def json_schema() -> dict[str, Any]:
    """Return the JSON Schema of the protocol: the server events and the client messages.

    :return: schema with the protocol version, and definitions of every message, under "$defs"
    """
    server = TypeAdapter(ServerEvent).json_schema(
        mode="serialization", ref_template="#/$defs/{model}"
    )
    client = client_message_adapter.json_schema(ref_template="#/$defs/{model}")
    definitions = {**server.pop("$defs", {}), **client.pop("$defs", {})}
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "AgentProtocol",
        "description": f"odin-sequencer agent web protocol, version {PROTOCOL_VERSION}",
        "version": PROTOCOL_VERSION,
        "type": "object",
        "properties": {"server_event": server, "client_message": client},
        "$defs": definitions,
    }


def main() -> None:
    """Print the JSON Schema of the protocol."""
    print(json.dumps(json_schema(), indent=2))


if __name__ == "__main__":
    main()
