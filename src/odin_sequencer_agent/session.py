"""session.py - state of a chat session with the odin-sequencer MCP agent.

ChatSession holds the agent, its connection to the MCP server, the user interface and the state
the user builds up during a session, such as approvals and token usage. This module also provides
helpers shared by chat turns and slash commands: calling MCP tools directly, and running work
that the user can cancel, e.g. with Ctrl-C in the terminal.

Tim Nicholls, STFC Detector Systems Software Group.
"""

import json
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Coroutine, Mapping, Sequence

import anyio
from fastmcp.client import Client
from langchain_core.tools import BaseTool

from .frontend import AgentUI, SessionStatus, TurnInterrupted

THREAD_ID = "odin-chat"


def format_tokens(count: int) -> str:
    """Format a number of tokens compactly, e.g. 950 or 12.3k.

    :param count: number of tokens
    :return: the formatted number
    """
    return str(count) if count < 1000 else f"{count / 1000:.1f}k"  # noqa: PLR2004


@dataclass
class TokenUsage:
    """Number of tokens sent to and received from the chat model during a session."""

    input: int = 0
    output: int = 0

    def add(self, usage: Mapping[str, Any] | None) -> None:
        """Add the usage reported with a message, or part of a streamed message.

        :param usage: usage metadata, with "input_tokens" and "output_tokens", or None
        """
        if usage:
            self.input += usage.get("input_tokens", 0)
            self.output += usage.get("output_tokens", 0)

    def __str__(self) -> str:
        """Return the usage for display, e.g. "12.3k in, 950 out"."""
        return f"{format_tokens(self.input)} in, {format_tokens(self.output)} out"


@dataclass
class AbortNotes:
    """Aborts the user made through the interface, which the agent hasn't been told about yet.

    The interface aborts a sequence by calling the MCP server directly, so the agent would only
    see that the sequence was aborted, and not why. Notes of the aborts are given to it with the
    next result of a call waiting for the sequence, or with the next prompt.
    """

    notes: list[str] = field(default_factory=list)

    def add(self, note: str) -> None:
        """Add a note of an abort, e.g. "the user aborted sequence 'scan'".

        :param note: what happened, as a clause to follow "Note from the agent's interface: "
        """
        self.notes.append(note)

    def take(self) -> str | None:
        """Return the pending notes as one note for the agent, and clear them.

        :return: the note, or None if there are none
        """
        if not self.notes:
            return None
        note = f"Note from the agent's interface: {'; '.join(self.notes)}."
        self.notes.clear()
        return note

    def discard(self, note: str) -> None:
        """Remove a note, if it is still pending, e.g. of an abort that failed.

        :param note: the note, as added
        """
        if note in self.notes:
            self.notes.remove(note)

    def clear(self) -> None:
        """Clear the pending notes."""
        self.notes.clear()


@dataclass
class ChatSession:
    """State of a chat session: the agent, its connection to the server and the user interface."""

    agent: Any
    client: Client
    ui: AgentUI
    #: the MCP server's tools, as given to the agent
    tools: list[BaseTool] = field(default_factory=list)
    #: the chat model, as provider:model
    model: str = ""
    #: short description of the connection to the MCP server, e.g. "stdio" or a host and port
    connection: str = ""
    thread_id: str = THREAD_ID
    #: what the user has allowed for the rest of the session: approval scopes, e.g.
    #: "execute_sequence:add", with a description of each, e.g. "sequence add"
    auto_approved: dict[str, str] = field(default_factory=dict)
    usage: TokenUsage = field(default_factory=TokenUsage)
    conversations: int = 1
    #: aborts to tell the agent about, shared with its AbortNoteMiddleware
    abort_notes: AbortNotes = field(default_factory=AbortNotes)

    @property
    def run_config(self) -> dict:
        """Return the run configuration of the agent, selecting the conversation thread."""
        return {"configurable": {"thread_id": self.thread_id}}

    def new_conversation(self) -> None:
        """Start a new conversation, so that the agent no longer sees earlier messages."""
        self.conversations += 1
        self.thread_id = f"{THREAD_ID}-{self.conversations}"
        # The new conversation doesn't know about the sequences aborted in the old one
        self.abort_notes.clear()

    def status(self) -> SessionStatus:
        """Return the current status of the session."""
        return SessionStatus(
            self.model, self.connection, self.usage.input, self.usage.output, str(self.usage)
        )

    def toolbar(self) -> str:
        """Return the text of the toolbar shown below the prompt in the terminal."""
        return f" {self.status()} "


async def call_tool_data(client: Client, name: str, args: dict | None = None) -> dict:
    """Call an MCP tool directly, rather than through the agent, returning its result.

    :param client: MCP client
    :param name: name of the tool
    :param args: arguments of the call
    :return: the structured result of the tool, or its text content parsed as JSON
    :raises ToolError: if the tool call failed
    """
    result = await client.call_tool(name, args or {})
    if isinstance(result.structured_content, dict):
        return result.structured_content
    text = "".join(getattr(content, "text", "") for content in result.content)
    return json.loads(text) if text else {}


async def cancel_when_requested(ui: AgentUI, scope: anyio.CancelScope) -> None:
    """Cancel a scope when the user asks to cancel, e.g. by pressing Ctrl-C.

    :param ui: user interface, which says when the user asks to cancel
    :param scope: cancel scope to cancel
    """
    await ui.wait_for_cancel()
    scope.cancel()


async def run_cancellable(
    ui: AgentUI,
    func: Callable[..., Awaitable[Any]],
    *args: Any,
    watchers: Sequence[Callable[[], Coroutine[Any, Any, Any]]] = (),
) -> bool:
    """Run work that the user can cancel, either while it runs or when asked a question.

    :param ui: user interface, which says when the user asks to cancel
    :param func: async function to run
    :param args: arguments of the function
    :param watchers: async functions run alongside the work until it ends, e.g. to act on the
                     user's requests during it. They must not raise
    :return: True if the user cancelled the work
    :raises Exception: any error raised by the function
    """
    error: Exception | None = None
    with anyio.CancelScope() as scope:
        async with anyio.create_task_group() as task_group:
            task_group.start_soon(cancel_when_requested, ui, scope)
            for watcher in watchers:
                task_group.start_soon(watcher)
            # Errors are caught here, rather than leaving the task group, which would wrap them
            # in an exception group
            try:
                await func(*args)
            except TurnInterrupted:
                scope.cancel()
            except Exception as e:  # noqa: BLE001 - re-raised below
                error = e
            task_group.cancel_scope.cancel()

    if error is not None:
        raise error
    return scope.cancelled_caught
