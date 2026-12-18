"""frontend.py - the interface between the odin-sequencer MCP agent and its user interface.

The agent engine talks to the user only through an AgentUI, so that the same engine can be driven
from different front ends: the terminal (TerminalUI) and, in future, a web browser. The interface
is semantic: the engine asks the user to review a tool call or confirm an action, and the front
end decides how to present the question, e.g. as a text prompt or as buttons.

Tim Nicholls, STFC Detector Systems Software Group.
"""

from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping, Protocol, Sequence, runtime_checkable

from .approvals import Approval, ToolCallDescription


class TurnInterrupted(Exception):
    """Raised when the user cancels the current turn while being asked a question."""


@dataclass(frozen=True)
class Review:
    """The user's decision on a tool call that needs approval."""

    #: "approve", "reject", or "always" to approve and allow such calls for the session
    decision: Approval
    #: reason given for a rejection, if any
    reason: str = ""


@dataclass(frozen=True)
class SessionStatus:
    """Summary of a chat session: the model, the connection to the server and token usage."""

    #: the chat model, as provider:model
    model: str
    #: short description of the connection to the MCP server, e.g. "stdio" or a host and port
    connection: str
    input_tokens: int = 0
    output_tokens: int = 0
    #: the token usage formatted compactly, e.g. "1.5k in, 20 out"
    tokens: str = ""

    def __str__(self) -> str:
        """Return the status on one line, e.g. for a toolbar."""
        return f"{self.model} │ {self.connection} │ tokens: {self.tokens}"


@runtime_checkable
class AgentUI(Protocol):
    """User interface used by the agent engine and slash commands."""

    # Help text, read-only, so that implementations may provide it as properties

    @property
    def welcome_text(self) -> str:
        """Return brief help shown when the session starts, e.g. how to quit and cancel."""
        ...

    @property
    def controls_text(self) -> str:
        """Return a description of the input controls, shown by /help."""
        ...

    @property
    def can_quit(self) -> bool:
        """Return whether the user can end the session from this interface, e.g. with /exit."""
        ...

    # Configuration

    def set_commands(self, commands: Mapping[str, tuple[str, Sequence[str]]]) -> None:
        """Set the slash commands, with their help text and argument completions."""

    def set_status(self, status: Callable[[], SessionStatus] | None) -> None:
        """Set the function giving the current session status, e.g. model and token usage."""

    # Input

    async def read_prompt(self) -> str | None:
        """Read the next prompt from the user, or return None when the user has finished."""

    async def review(self, description: ToolCallDescription) -> Review:
        """Ask the user to approve or reject a tool call.

        :raises TurnInterrupted: if the user cancels the turn instead of answering
        """

    async def confirm(self, question: str) -> bool:
        """Ask the user a yes/no question, e.g. whether to abort a sequence.

        :raises TurnInterrupted: if the user cancels the turn instead of answering
        """

    async def wait_for_cancel(self) -> None:
        """Return when the user asks to cancel the current turn, e.g. by pressing Ctrl-C."""

    async def wait_for_abort(self) -> None:
        """Return when the user asks to abort the running sequence during a turn.

        Unlike cancelling, this leaves the turn running, so that the agent sees and reports the
        sequence's outcome. Interfaces that can't take input during a turn never return.
        """

    # Output outside turns

    def activity(self, text: str | None) -> None:
        """Show what the agent is busy with outside a turn, e.g. starting, or None to clear it."""

    def info(self, message: str) -> None:
        """Show an informational message."""

    def error(self, message: str) -> None:
        """Show an error message."""

    def warning(self, message: str) -> None:
        """Show a warning."""

    def table(self, title: str, columns: Sequence[str], rows: Iterable[Sequence[str]]) -> None:
        """Show a table, e.g. of sequences."""

    def fields(self, title: str, fields: Iterable[tuple[str, str]]) -> None:
        """Show named values, e.g. an execution status."""

    # Output during a turn

    def start_turn(self) -> None:
        """Start showing a run of the agent."""

    def end_turn(self) -> None:
        """Finish showing a run of the agent."""

    def reply_text(self, text: str) -> None:
        """Show the next part of the reply as it streams."""

    def tool_call(self, name: str, args: dict[str, Any]) -> None:
        """Show a tool call made by the agent."""

    def tool_result(self, content: Any, error: bool) -> None:
        """Show that a tool call has finished, with its content if it failed."""

    async def report_progress(
        self, progress: float, total: float | None, message: str | None
    ) -> None:
        """Show a progress notification from the server; a fastmcp client progress handler."""
