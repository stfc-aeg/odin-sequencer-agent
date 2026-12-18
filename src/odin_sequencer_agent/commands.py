"""commands.py - slash commands of the odin-sequencer MCP agent.

Input starting with "/" is handled by the agent itself, without the chat model: commands show the
server's tools, sequences and execution status, abort a sequence, manage approvals and start a new
conversation. Commands that call MCP tools do so directly; typing the command is taken as the
user's approval.

Tim Nicholls, STFC Detector Systems Software Group.
"""

import logging
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from .approvals import format_value, needs_approval
from .frontend import AgentUI
from .session import ChatSession, call_tool_data, run_cancellable

logger = logging.getLogger(__name__)

# Maximum number of log lines shown by /status
MAX_STATUS_LOGS = 10

Handler = Callable[[ChatSession, list[str]], Awaitable[None]]


class UsageError(Exception):
    """Raised when a command is given invalid arguments."""


@dataclass(frozen=True)
class SlashCommand:
    """Definition of a slash command."""

    name: str
    usage: str
    help: str
    handler: Handler | None
    #: completions for the command's first argument
    arguments: tuple[str, ...] = ()


async def show_help(session: ChatSession, args: list[str]) -> None:
    """Show the commands."""
    session.ui.table(
        "Commands", ["Command", "Description"],
        [(command.usage, command.help) for command in available_commands(session.ui).values()],
    )
    session.ui.info(f"Anything else is sent to the agent. {session.ui.controls_text}")


async def show_tools(session: ChatSession, args: list[str]) -> None:
    """Show the MCP server's tools, and which need approval."""
    session.ui.table(
        "Tools", ["Tool", "Approval", "Description"],
        [
            (
                tool.name,
                "needed" if needs_approval(tool) else "-",
                (tool.description or "").strip().splitlines()[0] if tool.description else "",
            )
            for tool in session.tools
        ],
    )


async def show_sequences(session: ChatSession, args: list[str]) -> None:
    """List sequences, optionally in a module and/or matching a name pattern."""
    params: dict[str, str]
    match args:
        case []:
            params = {}
        case [arg]:
            # A single argument is a name pattern if it has wildcards, otherwise a module
            params = {"pattern" if any(c in arg for c in "*?[") else "module": arg}
        case [module, pattern]:
            params = {"module": module, "pattern": pattern}
        case _:
            raise UsageError(COMMANDS["sequences"].usage)

    listing = await call_tool_data(session.client, "list_sequences", params)
    title = f"Sequences ({listing.get('matched', 0)} of {listing.get('total', 0)})"
    if "sequences" in listing:
        rows = [
            (module, name, summary)
            for module, sequences in listing["sequences"].items()
            for name, summary in sequences.items()
        ]
        if rows:
            session.ui.table(title, ["Module", "Sequence", "Summary"], rows)
    else:
        session.ui.table(
            title, ["Module", "Sequences"],
            [(module, str(count)) for module, count in listing.get("modules", {}).items()],
        )
    if listing.get("message"):
        session.ui.info(listing["message"])


def format_params(params: dict[str, Any] | None) -> str:
    """Format sequence parameters for display, e.g. "a=1, b=2".

    :param params: parameter values, keyed by name
    :return: the formatted parameters, or "defaults" if there are none
    """
    if not params:
        return "defaults"
    return ", ".join(f"{name}={format_value(value)}" for name, value in params.items())


def status_fields(status: dict[str, Any]) -> list[tuple[str, str]]:
    """Return the fields of an execution status to show, as (name, value) pairs.

    :param status: execution status, as returned by get_execution_status
    :return: the fields
    """
    fields = [("State", str(status.get("state", "unknown")))]
    if status.get("sequence"):
        fields.append(("Sequence", str(status["sequence"])))
        fields.append(("Parameters", format_params(status.get("params"))))
    if "elapsed_s" in status:
        fields.append(("Elapsed", f"{status['elapsed_s']} s"))
    progress = status.get("progress")
    if progress:
        fields.append(("Progress", f"{progress.get('current')}/{progress.get('total')}"))
    if status.get("abort_requested"):
        fields.append(("Abort", "requested"))
    if "result" in status:
        fields.append(("Result", format_value(status["result"])))
    if status.get("error"):
        error_type = status.get("error_type")
        fields.append(("Error", f"{status['error']}" + (f" ({error_type})" if error_type else "")))
    if status.get("message"):
        fields.append(("Message", str(status["message"])))
    return fields


async def show_status(session: ChatSession, args: list[str]) -> None:
    """Show the status of the current or most recent sequence execution."""
    await report_status(session)


async def report_status(session: ChatSession) -> dict[str, Any]:
    """Show the status of the current or most recent sequence execution, returning it.

    :param session: chat session
    :return: the execution status
    :raises ToolError: if the tool call fails
    """
    status = await call_tool_data(session.client, "get_execution_status", {"wait_s": 0})
    session.ui.fields("Execution status", status_fields(status))
    logs = status.get("logs") or []
    if logs:
        omitted = len(logs) - MAX_STATUS_LOGS
        if omitted > 0:
            session.ui.info(f"({omitted} earlier log lines not shown)")
        for line in logs[-MAX_STATUS_LOGS:]:
            session.ui.info(f"  {line}")
    return status


async def abort(session: ChatSession, args: list[str]) -> None:
    """Abort the running sequence, after asking for confirmation."""
    if not await session.ui.confirm("Abort the running sequence?"):
        session.ui.info("Not aborted.")
        return
    await abort_and_report(session)


async def abort_and_report(session: ChatSession) -> None:
    """Abort the running sequence outside a turn, then show the execution's outcome.

    Outside a turn, no tool call of the agent's reports the outcome, so it is shown here, and the
    agent is told with the next prompt.

    :param session: chat session
    :raises ToolError: if a tool call fails
    """
    result = await call_tool_data(session.client, "abort_sequence")
    session.ui.info(result.get("message", "Abort requested."))
    # The server waits for the sequence to stop before replying, so its outcome is known now,
    # unless the sequence doesn't check for abort requests
    status = await report_status(session)
    # The server says it aborted even when nothing was running, so the status says whether
    # there was a sequence to abort
    if status.get("sequence"):
        session.abort_notes.add(
            f"between your replies, the user aborted sequence '{status['sequence']}' using the "
            f"agent's interface, and its state is now {status.get('state', 'unknown')}"
        )


async def abort_when_requested(session: ChatSession) -> None:
    """Abort the running sequence whenever the user asks during a turn, without confirmation.

    The turn carries on: the agent's call waiting for the sequence returns its outcome, which the
    agent reports, told by a note that the user asked. Errors are shown rather than raised, so
    that they don't end the turn.

    :param session: chat session
    """
    ui = session.ui
    note = (
        "during your reply, the user asked to abort the running sequence, using the agent's "
        "interface rather than asking you"
    )
    while True:
        await ui.wait_for_abort()
        ui.info("Aborting the sequence…")
        # Noted before the abort is made: the server replies once the sequence has stopped, which
        # is when the agent's call waiting for it returns, so the reply often comes after the
        # call's result, and the note must already be there to be added to it
        session.abort_notes.add(note)
        try:
            result = await call_tool_data(session.client, "abort_sequence")
        except Exception as e:  # noqa: BLE001 - shown to the user, and the turn continues
            logger.debug("Abort failed", exc_info=True)
            session.abort_notes.discard(note)
            ui.error(f"Failed to abort the sequence: {e}")
            continue
        ui.info(result.get("message", "Abort requested."))


async def approvals(session: ChatSession, args: list[str]) -> None:
    """Show what the user has allowed for the session, or clear it."""
    if args == ["reset"]:
        session.auto_approved.clear()
        session.ui.info("Cleared: every change will need approval again.")
        return
    if args:
        raise UsageError(COMMANDS["approvals"].usage)
    if not session.auto_approved:
        session.ui.info("Nothing is allowed without asking: every change needs approval.")
        return
    session.ui.info("Allowed without asking for the rest of the session:")
    for label in session.auto_approved.values():
        session.ui.info(f"  {label}")


async def clear(session: ChatSession, args: list[str]) -> None:
    """Start a new conversation."""
    session.new_conversation()
    session.ui.info(
        "Started a new conversation: the agent no longer sees earlier messages. "
        "Approvals for the session are kept."
    )


COMMANDS: dict[str, SlashCommand] = {
    command.name: command
    for command in (
        SlashCommand("help", "/help", "show the commands", show_help),
        SlashCommand("tools", "/tools", "list the server's tools and which need approval",
                     show_tools),
        SlashCommand("sequences", "/sequences [module] [pattern]",
                     "list sequences, optionally in a module and/or matching a name pattern "
                     "(e.g. '*add*')", show_sequences),
        SlashCommand("status", "/status", "show the status of the current or last sequence",
                     show_status),
        SlashCommand("abort", "/abort",
                     "abort the running sequence (in the web interface, also while the agent "
                     "is working)", abort),
        SlashCommand("approvals", "/approvals [reset]",
                     "show what is allowed without asking, or reset it", approvals, ("reset",)),
        SlashCommand("clear", "/clear", "start a new conversation", clear),
        SlashCommand("exit", "/exit", "quit (also /quit)", None),
    )
}

EXIT = {"exit", "quit"}


def available_commands(ui: AgentUI) -> dict[str, SlashCommand]:
    """Return the slash commands offered by a user interface: /exit only if the user can quit.

    :param ui: the user interface
    """
    return {name: command for name, command in COMMANDS.items()
            if ui.can_quit or name != "exit"}


async def run_command(session: ChatSession, line: str) -> bool:
    """Run a slash command, which the user can cancel with Ctrl-C.

    :param session: chat session
    :param line: the line entered, starting with "/"
    :return: True if the user asked to quit
    """
    name, *args = line[1:].split() or [""]
    name = name.lower()
    if name in EXIT:
        return True

    command = COMMANDS.get(name)
    if command is None or command.handler is None:
        session.ui.error(f"Unknown command /{name}. Type /help for the commands.")
        return False

    try:
        if await run_cancellable(session.ui, command.handler, session, args):
            session.ui.warning("Cancelled.")
    except UsageError as error:
        session.ui.error(f"Usage: {error}")
    except Exception as error:
        logger.debug("Command /%s failed", name, exc_info=True)
        session.ui.error(f"/{name} failed: {error}")
    return False
