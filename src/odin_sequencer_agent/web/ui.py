"""ui.py - web user interface for the odin-sequencer MCP agent.

WebUI implements the agent's user interface (AgentUI) for web browsers connected over WebSockets
(see server.py). The session is shared: every connected browser tab receives every event, and
any tab may send a prompt or answer a question, so all tabs show the same conversation. Events
are also kept in a bounded transcript, which is sent to a tab when it connects.

Questions, e.g. tool call approvals, are sent to every tab as requests with an id; the first
answer from any tab is used, and the others are told the request was resolved. A tab can cancel
the current turn, which also cancels any question being asked.

Prompts are accepted only while the agent is waiting for one: a prompt sent while it is busy is
refused, with an error sent to that tab only.

All methods must be called from the event loop that runs the agent and the web server.

Tim Nicholls, STFC Detector Systems Software Group.
"""

import contextlib
import itertools
import logging
import math
from collections import deque
from typing import Any, Callable, Deque, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import anyio
from anyio.streams.memory import MemoryObjectReceiveStream, MemoryObjectSendStream
from pydantic import BaseModel, ValidationError

from ..approvals import ToolCallDescription, format_call
from ..frontend import Review, SessionStatus, TurnInterrupted
from .protocol import (
    AbortSequence,
    ApprovalRequest,
    ApprovalResponse,
    CancelMessage,
    Cleared,
    CommandInfo,
    ConfirmRequest,
    ConfirmResponse,
    FieldsEvent,
    NewConversation,
    ProgressEvent,
    PromptMessage,
    ReplyDelta,
    ResetApprovals,
    Resolved,
    Snapshot,
    Status,
    TableEvent,
    TextMessage,
    ToolCallEvent,
    ToolResultEvent,
    TurnEnd,
    TurnStart,
    UserPrompt,
    client_message_adapter,
)

logger = logging.getLogger(__name__)

#: maximum number of events kept in the transcript
TRANSCRIPT_SIZE = 5000

#: maximum length of the tool result content sent to clients
MAX_RESULT_LENGTH = 4000

#: prompts that would end the session in the terminal, refused in the web interface
EXIT_PROMPTS = {"exit", "quit", "/exit", "/quit"}

Event = Dict[str, Any]


def content_text(content: Any) -> str:
    """Return the text of a tool result's content, which may be a list of content blocks.

    :param content: the content of a ToolMessage: a string, or a list of strings and content
                    blocks such as {"type": "text", "text": ...}
    :return: the text, with the text blocks joined by newlines; other blocks are shown as data
    """
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return str(content)
    parts = []
    for block in content:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict) and block.get("type") == "text":
            parts.append(str(block.get("text", "")))
        else:
            parts.append(str(block))
    return "\n".join(parts)


class Connection:
    """A connected client, with a queue of events to send to it."""

    def __init__(self) -> None:
        """Initialise the connection with an empty queue of events."""
        self.events: MemoryObjectSendStream[Event]
        self.receive: MemoryObjectReceiveStream[Event]
        self.events, self.receive = anyio.create_memory_object_stream[Event](math.inf)

    def send(self, event: Event) -> None:
        """Queue an event to send to the client, ignoring a client that has gone.

        :param event: the event, as JSON-compatible data
        """
        with contextlib.suppress(anyio.BrokenResourceError, anyio.ClosedResourceError):
            self.events.send_nowait(event)


class _Request:
    """A question sent to the clients, awaiting the first answer."""

    def __init__(self, request_id: str, kind: str) -> None:
        """Initialise the request.

        :param request_id: id of the request, sent with the question and its answer
        :param kind: kind of request: "approval" or "confirm"
        """
        self.id = request_id
        self.kind = kind
        self.done = anyio.Event()
        self.answer: Any = None
        self.error: Optional[BaseException] = None

    def resolve(self, answer: Any = None, error: Optional[BaseException] = None) -> bool:
        """Record the answer, or an error to raise, unless already resolved.

        :return: True if this resolved the request
        """
        if self.done.is_set():
            return False
        self.answer, self.error = answer, error
        self.done.set()
        return True


class WebUI:
    """User interface for web browsers sharing one session, implementing AgentUI."""

    welcome_text = "Type a prompt below, or /help for the commands. Press Stop to cancel a reply."
    controls_text = "Press Stop to cancel a reply or command."
    #: the session is shared by every client, and outlives them, so no client can end it
    can_quit = False

    def __init__(self, example_prompts: Sequence[str] = (), transcript_size: int = TRANSCRIPT_SIZE):
        """Initialise the user interface, with no clients connected.

        :param example_prompts: example prompts offered to the user
        :param transcript_size: maximum number of events kept for clients that connect later
        """
        self.example_prompts = list(example_prompts)
        self._connections: set[Connection] = set()
        self._transcript: Deque[Event] = deque(maxlen=transcript_size)
        self._commands: List[CommandInfo] = []
        self._status: Optional[Callable[[], SessionStatus]] = None
        # Busy until the agent first asks for a prompt, e.g. while it connects to the server
        self._busy = True
        # What the agent is busy with outside a turn: starting, until the engine says more
        self._activity = "Starting…"
        # Prompts accepted from clients, with whether to show them in the conversation
        self._prompt_send: MemoryObjectSendStream[Tuple[str, bool]]
        self._prompt_receive: MemoryObjectReceiveStream[Tuple[str, bool]]
        self._prompt_send, self._prompt_receive = anyio.create_memory_object_stream[
            Tuple[str, bool]
        ](1)
        self._requests: Dict[str, _Request] = {}
        self._request_ids = itertools.count(1)
        self._cancel: Optional[anyio.Event] = None
        # Set by a client to abort the running sequence, while a turn waits for such a request
        self._abort: Optional[anyio.Event] = None

    # Clients

    def connect(self) -> Connection:
        """Register a client, queueing a snapshot of the session to send to it.

        :return: the connection, whose queue holds the events to send to the client
        """
        connection = Connection()
        self._connections.add(connection)
        connection.send(self.snapshot())
        logger.debug("Client connected (%d connected)", len(self._connections))
        return connection

    def disconnect(self, connection: Connection) -> None:
        """Unregister a client.

        :param connection: the client's connection
        """
        self._connections.discard(connection)
        connection.events.close()
        logger.debug("Client disconnected (%d connected)", len(self._connections))

    def snapshot(self) -> Event:
        """Return a snapshot of the session, sent to clients when they connect."""
        return Snapshot.model_validate({
            "transcript": list(self._transcript),
            "commands": self._commands,
            "status": self._status_event(),
            "example_prompts": self.example_prompts,
        }).model_dump(mode="json")

    def handle(self, connection: Connection, data: Any) -> None:
        """Handle a message from a client.

        :param connection: the client's connection, to which any error is sent
        :param data: the message, as decoded from JSON
        """
        try:
            message = client_message_adapter.validate_python(data)
        except ValidationError as error:
            self._send_error(connection, f"Invalid message: {error.errors()[0]['msg']}")
            return

        if isinstance(message, PromptMessage):
            self._accept_prompt(connection, message.text)
        elif isinstance(message, ApprovalResponse):
            self._answer(connection, message.id, "approval", (message.decision, message.reason))
        elif isinstance(message, ConfirmResponse):
            self._answer(connection, message.id, "confirm", message.confirmed)
        elif isinstance(message, CancelMessage):
            self._cancel_turn()
        elif isinstance(message, AbortSequence):
            self._request_abort(connection)
        elif isinstance(message, NewConversation):
            self._accept_prompt(connection, "/clear", echo=False)
        elif isinstance(message, ResetApprovals):
            self._accept_prompt(connection, "/approvals reset", echo=False)

    def _accept_prompt(self, connection: Connection, text: str, echo: bool = True) -> None:
        """Pass a prompt to the agent if it is waiting for one, otherwise refuse it.

        :param connection: the client that sent the prompt, to which a refusal is sent
        :param text: the prompt
        :param echo: whether to show the prompt in the conversation
        """
        text = text.strip()
        if not text:
            return
        if text.lower() in EXIT_PROMPTS:
            self._send_error(
                connection,
                "The web agent keeps running: stop it from the terminal where it was started.",
            )
            return
        if self._busy:
            if text.split()[0].lower() == "/abort":
                self._request_abort(connection)
                return
            self._send_error(
                connection, "The agent is busy: wait for it to finish, or press Stop."
            )
            return
        try:
            self._prompt_send.send_nowait((text, echo))
        except anyio.WouldBlock:
            self._send_error(connection, "The agent is busy with another prompt.")
            return
        # The agent no longer accepts prompts until it next asks for one
        self._busy = True
        if text.lower() == "/clear":
            self._transcript.clear()
            self._broadcast(Cleared(), record=False)
        self._broadcast_status()

    def _answer(self, connection: Connection, request_id: str, kind: str, answer: Any) -> None:
        """Answer a request, unless it has already been answered.

        :param connection: the client that answered, to which an error is sent if the request
                           is unknown
        :param request_id: id of the request
        :param kind: kind of request the answer is for
        :param answer: the answer
        """
        request = self._requests.get(request_id)
        if request is None or request.kind != kind:
            self._send_error(connection, "That question has already been answered.")
            return
        request.resolve(answer)

    def _request_abort(self, connection: Connection) -> None:
        """Abort the running sequence: straight away during a turn, otherwise as /abort does.

        :param connection: the client that asked, to which an error is sent if the agent is busy
                           with something that can't be interrupted by an abort, e.g. a command
        """
        if self._abort is not None:
            # Not shown in the conversation: during a turn, a prompt would split the reply
            self._abort.set()
        elif self._busy:
            self._send_error(
                connection, "The agent is busy: wait for it to finish, or press Stop."
            )
        else:
            self._accept_prompt(connection, "/abort", echo=False)

    def _cancel_turn(self) -> None:
        """Cancel the current turn, and any questions being asked."""
        for request in list(self._requests.values()):
            request.resolve(error=TurnInterrupted())
        if self._cancel is not None:
            self._cancel.set()

    def _send_error(self, connection: Connection, text: str) -> None:
        """Send an error to one client only, without adding it to the transcript."""
        connection.send(TextMessage(level="error", text=text).model_dump(mode="json"))

    # Events

    def _broadcast(self, event: BaseModel, record: bool = True) -> None:
        """Send an event to every client, and add it to the transcript.

        Consecutive reply parts are combined in the transcript, and consecutive progress events
        replaced by the latest, to keep it compact.

        :param event: the event
        :param record: whether to add the event to the transcript
        """
        data = event.model_dump(mode="json")
        if record:
            last = self._transcript[-1] if self._transcript else None
            if last is not None and last["type"] == data["type"] == "reply_delta":
                self._transcript[-1] = dict(last, text=last["text"] + data["text"])
            elif last is not None and last["type"] == data["type"] == "progress":
                self._transcript[-1] = data
            else:
                self._transcript.append(data)
        for connection in list(self._connections):
            connection.send(data)

    def _status_event(self) -> Status:
        """Return the current status of the session."""
        if self._status is None:
            return Status(busy=self._busy, activity=self._activity)
        status = self._status()
        return Status(
            model=status.model, connection=status.connection, input_tokens=status.input_tokens,
            output_tokens=status.output_tokens, tokens=status.tokens, busy=self._busy,
            activity=self._activity,
        )

    def _broadcast_status(self) -> None:
        """Send the current status of the session to every client."""
        self._broadcast(self._status_event(), record=False)

    # AgentUI: configuration

    def set_commands(self, commands: Mapping[str, Tuple[str, Sequence[str]]]) -> None:
        """Set the slash commands, offered for completion in the prompt box."""
        self._commands = [
            CommandInfo(name=name, help=help_text, arguments=list(arguments))
            for name, (help_text, arguments) in commands.items()
        ]

    def set_status(self, status: Optional[Callable[[], SessionStatus]]) -> None:
        """Set the function giving the current session status."""
        self._status = status
        self._broadcast_status()

    # AgentUI: input

    async def read_prompt(self) -> Optional[str]:
        """Wait for a prompt from any client.

        :return: the prompt; the web interface never ends the session itself
        """
        self._busy = False
        self._activity = ""
        # Any turn has ended, so an abort request now goes through /abort
        self._abort = None
        self._broadcast_status()
        text, echo = await self._prompt_receive.receive()
        if echo:
            self._broadcast(UserPrompt(text=text))
        return text

    async def review(self, description: ToolCallDescription) -> Review:
        """Ask the clients to approve or reject a tool call, returning the first answer.

        :raises TurnInterrupted: if a client cancels the turn
        """
        request = self._new_request("approval")
        self._broadcast(ApprovalRequest(
            id=request.id, summary=description.summary,
            details=[(name, value) for name, value in description.details],
            scope_label=description.scope_label,
        ))
        decision, reason = await self._await_answer(request)
        self._broadcast(Resolved(id=request.id, outcome=decision, reason=reason))
        return Review(decision, reason)

    async def confirm(self, question: str) -> bool:
        """Ask the clients a yes/no question, returning the first answer.

        :raises TurnInterrupted: if a client cancels the turn
        """
        request = self._new_request("confirm")
        self._broadcast(ConfirmRequest(id=request.id, question=question))
        confirmed = bool(await self._await_answer(request))
        self._broadcast(Resolved(id=request.id, outcome="yes" if confirmed else "no"))
        return confirmed

    def _new_request(self, kind: str) -> _Request:
        """Create a request for an answer from the clients."""
        request = _Request(str(next(self._request_ids)), kind)
        self._requests[request.id] = request
        return request

    async def _await_answer(self, request: _Request) -> Any:
        """Wait for the answer to a request.

        If the request is cancelled, e.g. because the turn was cancelled, the clients are told
        that it was resolved as cancelled.

        :raises TurnInterrupted: if a client cancelled the turn
        """
        try:
            await request.done.wait()
        finally:
            del self._requests[request.id]
            if request.error is not None or not request.done.is_set():
                self._broadcast(Resolved(id=request.id, outcome="cancelled"))
        if request.error is not None:
            raise request.error
        return request.answer

    async def wait_for_cancel(self) -> None:
        """Return when a client asks to cancel the current turn."""
        event = self._cancel = anyio.Event()
        try:
            await event.wait()
        finally:
            if self._cancel is event:
                self._cancel = None

    async def wait_for_abort(self) -> None:
        """Return when a client asks to abort the running sequence during a turn.

        A request while the abort is being made, e.g. a second click, is ignored, since the event
        stays set until the next wait or the end of the turn.
        """
        event = self._abort = anyio.Event()
        try:
            await event.wait()
        except BaseException:
            # Cancelled at the end of the turn: later requests go through /abort
            if self._abort is event:
                self._abort = None
            raise

    # AgentUI: output

    def activity(self, text: str | None) -> None:
        """Show what the agent is busy with outside a turn, e.g. starting, in the status.

        :param text: description of the activity, or None to clear it
        """
        self._activity = text or ""
        self._broadcast_status()

    def info(self, message: str) -> None:
        """Show an informational message."""
        self._broadcast(TextMessage(level="info", text=message))

    def error(self, message: str) -> None:
        """Show an error message."""
        self._broadcast(TextMessage(level="error", text=message))

    def warning(self, message: str) -> None:
        """Show a warning."""
        self._broadcast(TextMessage(level="warning", text=message))

    def table(self, title: str, columns: Sequence[str], rows: Iterable[Sequence[str]]) -> None:
        """Show a table."""
        self._broadcast(TableEvent(
            title=title, columns=list(columns), rows=[list(row) for row in rows]
        ))

    def fields(self, title: str, fields: Iterable[Tuple[str, str]]) -> None:
        """Show named values."""
        self._broadcast(FieldsEvent(title=title, fields=list(fields)))

    def start_turn(self) -> None:
        """Start showing a run of the agent."""
        self._broadcast(TurnStart())

    def end_turn(self) -> None:
        """Finish showing a run of the agent, sending the updated token usage."""
        self._broadcast(TurnEnd())
        self._broadcast_status()

    def reply_text(self, text: str) -> None:
        """Show the next part of the reply."""
        self._broadcast(ReplyDelta(text=text))

    def tool_call(self, name: str, args: Dict[str, Any]) -> None:
        """Show a tool call made by the agent."""
        self._broadcast(ToolCallEvent(name=name, args=args, summary=format_call(name, args)))

    def tool_result(self, content: Any, error: bool) -> None:
        """Show that a tool call has finished, with its result."""
        text = content_text(content)
        if len(text) > MAX_RESULT_LENGTH:
            text = text[:MAX_RESULT_LENGTH] + "…"
        self._broadcast(ToolResultEvent(content=text, error=error))

    async def report_progress(
        self, progress: float, total: Optional[float], message: Optional[str]
    ) -> None:
        """Show a progress notification from the server."""
        self._broadcast(ProgressEvent(progress=progress, total=total, message=message))
