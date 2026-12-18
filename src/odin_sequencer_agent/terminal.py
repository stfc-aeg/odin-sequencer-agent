"""terminal.py - terminal user interface for the odin-sequencer MCP agent.

TerminalUI implements the agent's user interface (AgentUI) in a terminal. Prompts are read with
prompt_toolkit, giving line editing, a persistent history and multi-line entry, and output is
rendered with rich: replies are shown as Markdown as they stream, with a spinner showing what the
agent is doing. Questions, e.g. tool call approvals, are asked as text prompts, and the user
cancels a turn by pressing Ctrl-C.

When input or output is not a terminal (e.g. when input is piped in for a scripted session),
prompts are read with input() and output is printed as plain text, so that it is easy to process.

Tim Nicholls, STFC Detector Systems Software Group.
"""

import logging
import os
import signal
import sys
from typing import Any, Callable, Iterable, Mapping, Sequence

import anyio
from prompt_toolkit import PromptSession
from prompt_toolkit.auto_suggest import AutoSuggestFromHistory
from prompt_toolkit.completion import CompleteEvent, Completer, Completion
from prompt_toolkit.document import Document
from prompt_toolkit.history import FileHistory, History, InMemoryHistory
from prompt_toolkit.key_binding import KeyBindings
from rich import box
from rich.console import Console, Group, RenderableType
from rich.live import Live
from rich.markdown import Markdown
from rich.panel import Panel
from rich.spinner import Spinner
from rich.table import Table
from rich.text import Text

from .approvals import ToolCallDescription, format_call, parse_approval
from .frontend import Review, SessionStatus, TurnInterrupted

PROMPT = "> "

THINKING = "Thinking…"

logger = logging.getLogger(__name__)


def split_complete_blocks(text: str) -> tuple[str, str]:
    """Split streamed Markdown text into complete blocks and the block still being written.

    Text is split after the last blank line, provided it isn't inside a fenced code block, so
    that the complete blocks can be rendered permanently while the rest is still streaming.

    :param text: Markdown text received so far
    :return: tuple of the complete blocks (empty if there are none) and the remaining text
    """
    split = position = 0
    in_fence = False
    for line in text.splitlines(keepends=True):
        position += len(line)
        if not line.endswith("\n"):
            break
        stripped = line.strip()
        if stripped.startswith(("```", "~~~")):
            in_fence = not in_fence
        elif not stripped and not in_fence:
            split = position
    return text[:split], text[split:]


def make_history(history_file: str) -> History:
    """Create the prompt history, kept in a file unless history_file is empty.

    :param history_file: path of the history file, which may start with ~
    :return: the history
    """
    if not history_file:
        return InMemoryHistory()
    return FileHistory(os.path.expanduser(history_file))


class CommandCompleter(Completer):
    """Completes slash command names, and their first argument where it has fixed values."""

    def __init__(self) -> None:
        """Initialise the completer, with no commands until set_commands is called."""
        self.commands: Mapping[str, tuple[str, Sequence[str]]] = {}

    def get_completions(
        self, document: Document, complete_event: CompleteEvent
    ) -> Iterable[Completion]:
        """Yield completions for the text before the cursor, if it is a slash command."""
        text = document.text_before_cursor
        if not text.startswith("/") or "\n" in text:
            return
        match text.split(" "):
            case [command]:
                for name, (help_text, _arguments) in self.commands.items():
                    if name.startswith(command[1:]):
                        yield Completion(
                            f"/{name}", start_position=-len(command), display_meta=help_text
                        )
            case [command, word]:
                _help_text, arguments = self.commands.get(command[1:], ("", ()))
                for argument in arguments:
                    if argument.startswith(word):
                        yield Completion(argument, start_position=-len(word))


class TerminalUI:
    """Terminal input and output for the chat agent, implementing AgentUI."""

    def __init__(
        self,
        history_file: str = "",
        interactive: bool | None = None,
        console: Console | None = None,
    ):
        """Initialise the user interface.

        :param history_file: file in which to keep the prompt history; empty for no history
        :param interactive: whether to use prompt_toolkit for input, by default if both input
                            and output are terminals
        :param console: rich console for output, by default one writing to stdout. Output is
                        rendered with rich if the console is a terminal, and plain otherwise
        """
        if interactive is None:
            interactive = sys.stdin.isatty() and sys.stdout.isatty()
        self.interactive = interactive
        self.console = console or Console()
        self.rich = self.console.is_terminal

        self._prompt_session: PromptSession | None = None
        self._question_session: PromptSession | None = None
        self._completer = CommandCompleter()
        self._toolbar: Callable[[], str] | None = None
        if interactive:
            bindings = KeyBindings()

            @bindings.add("escape", "enter")
            def _newline(event):
                """Insert a newline, so that a prompt can span several lines."""
                event.current_buffer.insert_text("\n")

            self._prompt_session = PromptSession(
                history=make_history(history_file),
                auto_suggest=AutoSuggestFromHistory(),
                key_bindings=bindings,
                prompt_continuation=lambda width, line_number, wrap_count: "." * (width - 1) + " ",
                completer=self._completer,
                complete_while_typing=True,
            )
            # Answers to questions, e.g. approvals, are kept out of the prompt history
            self._question_session = PromptSession()
            # The prompts are run with handle_sigint=False: in raw mode Ctrl-C arrives as a key
            # anyway, and prompt_toolkit's SIGINT handler would replace, then remove, the one
            # that lets the user cancel a turn with Ctrl-C

        self._live: Live | None = None
        self._spinner = Spinner("dots")
        self._reply = ""
        self._reply_blocks = 0
        # Whether tool output was printed since the reply text, so a gap is needed before more
        self._after_tool_output = False

    #: the user ends the session with /exit or Ctrl-D
    can_quit = True

    # Help text

    @property
    def welcome_text(self) -> str:
        """Return brief help shown when the session starts."""
        return (
            "Type /help for commands, and 'exit' or Ctrl-D to quit. Press Ctrl-C to cancel a "
            "reply." + (" Press Esc-Enter for a new line." if self.interactive else "")
        )

    @property
    def controls_text(self) -> str:
        """Return a description of the input controls, shown by /help."""
        return "Press Ctrl-C to cancel a reply or command, Ctrl-D to quit" + (
            ", and Esc-Enter for a new line." if self.interactive else "."
        )

    # Configuration

    def set_commands(self, commands: Mapping[str, tuple[str, Sequence[str]]]) -> None:
        """Set the slash commands offered for completion when typing a prompt.

        :param commands: help text and argument completions of each command, keyed by name
        """
        self._completer.commands = commands

    def set_status(self, status: Callable[[], SessionStatus] | None) -> None:
        """Set the function giving the session status, shown in a toolbar below the prompt.

        :param status: function returning the session status, or None for no toolbar
        """
        self._toolbar = (lambda: f" {status()} ") if status is not None else None

    # Input

    async def read_prompt(self) -> str | None:
        """Read a prompt from the user.

        In a terminal, Ctrl-C clears the line being entered, and Esc-Enter starts a new line.

        :return: the prompt entered, or None at the end of input (e.g. Ctrl-D)
        """
        if self._prompt_session is None:
            return await self._read_line(f"\n{PROMPT}")

        self.console.print()
        while True:
            try:
                return await self._prompt_session.prompt_async(
                    PROMPT, handle_sigint=False, bottom_toolbar=self._toolbar
                )
            except KeyboardInterrupt:
                continue
            except EOFError:
                return None

    async def ask(self, question: str) -> str | None:
        """Ask the user a question, e.g. whether to approve a tool call.

        :param question: question to show
        :return: the answer, or None at the end of input (e.g. Ctrl-D)
        :raises TurnInterrupted: if the user pressed Ctrl-C
        """
        if self._question_session is None:
            return await self._read_line(question)
        try:
            return await self._question_session.prompt_async(question, handle_sigint=False)
        except EOFError:
            return None
        except KeyboardInterrupt:
            raise TurnInterrupted from None

    @staticmethod
    async def _read_line(prompt: str) -> str | None:
        """Read a line with input(), in a thread so as not to block the event loop.

        If the read is cancelled, e.g. because the turn was cancelled, the thread is abandoned
        rather than waited for.

        :param prompt: prompt to show
        :return: the line read, or None at the end of input
        """
        try:
            return await anyio.to_thread.run_sync(input, prompt, abandon_on_cancel=True)
        except EOFError:
            return None

    async def review(self, description: ToolCallDescription) -> Review:
        """Show a tool call that needs approval and ask the user to approve or reject it.

        :param description: plain-language description of the tool call
        :return: the user's decision, with any reason given for a rejection
        :raises TurnInterrupted: if the user pressed Ctrl-C
        """
        self.approval_request(description.summary, description.details)
        decision = parse_approval(
            await self.ask(f"Run it? [y]es, [N]o, [a]lways allow {description.scope_label}: ")
        )
        if decision != "reject":
            return Review(decision)
        reason = (await self.ask("Reason for rejecting (optional): ") or "").strip()
        return Review("reject", reason)

    async def confirm(self, question: str) -> bool:
        """Ask the user a yes/no question, with no as the default.

        :param question: question to ask
        :return: True if the user answered yes
        :raises TurnInterrupted: if the user pressed Ctrl-C
        """
        return parse_approval(await self.ask(f"{question} [y/N] ")) == "approve"

    async def wait_for_cancel(self) -> None:
        """Return when the user presses Ctrl-C (SIGINT), to cancel the current turn."""
        try:
            with anyio.open_signal_receiver(signal.SIGINT) as signals:
                async for _ in signals:
                    logger.debug("SIGINT received: cancelling")
                    return
        except NotImplementedError:
            # Signal receivers aren't available on this platform (e.g. Windows): Ctrl-C keeps its
            # default behaviour of stopping the agent
            await anyio.sleep_forever()

    async def wait_for_abort(self) -> None:
        """Never return: the terminal doesn't read input during a turn, so Ctrl-C is used."""
        await anyio.sleep_forever()

    # Output outside turns

    def activity(self, text: str | None) -> None:
        """Show what the agent is busy with outside a turn next to a spinner, or None to clear it.

        Nothing is shown when output is not a terminal, so that scripted output is unchanged.

        :param text: description of the activity, or None to stop showing it
        """
        if not self.rich:
            return
        if text is None:
            self._stop_live()
            return
        self._set_status(text)
        self._start_live()

    def info(self, message: str) -> None:
        """Show an informational message.

        :param message: message to show
        """
        if self.rich:
            self.console.print(Text(message, style="dim"))
        else:
            print(message, flush=True)

    def error(self, message: str) -> None:
        """Show an error message.

        :param message: message to show
        """
        if self.rich:
            self.console.print(Text(message, style="bold red"))
        else:
            print(f"[error] {message}", flush=True)

    def warning(self, message: str) -> None:
        """Show a warning, e.g. that a tool call needs approval.

        :param message: message to show
        """
        if self.rich:
            self.console.print(Text(message, style="yellow"))
        else:
            print(message, flush=True)

    def table(self, title: str, columns: Sequence[str], rows: Iterable[Sequence[str]]) -> None:
        """Show a table, e.g. of sequences.

        :param title: title of the table
        :param columns: column headings
        :param rows: rows of cell values
        """
        rows = list(rows)
        if not self.rich:
            print(f"{title}:", flush=True)
            for row in rows:
                print("  " + "  ".join(row), flush=True)
            return
        table = Table(title=title, title_justify="left", box=box.SIMPLE_HEAD, title_style="bold")
        for index, column in enumerate(columns):
            table.add_column(column, style="cyan" if index == 0 else None)
        # Cells are Text, so that square brackets (e.g. "[module]") aren't taken as rich markup
        for row in rows:
            table.add_row(*(Text(cell) for cell in row))
        self.console.print(table)

    def fields(self, title: str, fields: Iterable[tuple[str, str]]) -> None:
        """Show named values, e.g. an execution status.

        :param title: title of the values
        :param fields: (name, value) pairs
        """
        fields = list(fields)
        if not self.rich:
            print(f"{title}:", flush=True)
            for name, value in fields:
                print(f"  {name}: {value}", flush=True)
            return
        table = Table(title=title, title_justify="left", box=None, show_header=False,
                      title_style="bold", padding=(0, 2, 0, 0))
        table.add_column(style="cyan")
        table.add_column()
        for name, value in fields:
            table.add_row(Text(name), Text(value))
        self.console.print(table)

    def approval_request(self, summary: str, details: list[tuple[str, str]]) -> None:
        """Show a tool call that needs the user's approval, described in plain language.

        :param summary: what the call does, e.g. "Run sequence add"
        :param details: details of the call as (name, value) pairs, e.g. sequence parameters
        """
        if not self.rich:
            print(f"{summary} - this may change the system.", flush=True)
            for name, value in details:
                print(f"    {name} = {value}", flush=True)
            return

        lines = [Text(summary, style="bold")]
        for name, value in details:
            lines.append(Text.assemble("  ", (name, "cyan"), " = ", value))
        lines.append(Text("This may change the system.", style="dim"))
        self.console.print(Panel(
            Group(*lines), title="Approval needed", title_align="left",
            border_style="yellow", expand=False,
        ))

    # Output during a turn

    def start_turn(self) -> None:
        """Start showing a run of the agent, with a spinner until the reply starts."""
        self._reply = ""
        self._reply_blocks = 0
        self._after_tool_output = False
        self._set_status(THINKING)
        if self.rich:
            self._start_live()

    def end_turn(self) -> None:
        """Finish showing a run of the agent, printing the rest of the reply."""
        self._flush_reply()
        self._stop_live()
        if not self.rich:
            print(flush=True)

    def reply_text(self, text: str) -> None:
        """Show text of the reply as it streams.

        :param text: next part of the reply
        """
        if not self.rich:
            print(text, end="", flush=True)
            return

        done, self._reply = split_complete_blocks(self._reply + text)
        if done.strip():
            self._print_block(done)

    def tool_call(self, name: str, args: dict[str, Any]) -> None:
        """Show a tool call made by the agent.

        :param name: name of the tool
        :param args: arguments of the call
        """
        had_reply = self._reply_blocks or self._reply.strip()
        self._flush_reply()
        if self.rich:
            if had_reply:
                self.console.print()
            self.console.print(Text(f"⚙ {format_call(name, args)}", style="cyan"))
            self._after_tool_output = True
        else:
            print(f"\n[tool] {name}({args})", flush=True)
        self._set_status(f"Running {name}…")

    def tool_result(self, content: Any, error: bool) -> None:
        """Show that a tool call has finished, with its content if it failed.

        :param content: content of the result
        :param error: whether the tool call failed
        """
        if error:
            if self.rich:
                self.console.print(Text(f"✗ {content}", style="red"))
            else:
                print(f"[tool error] {content}", flush=True)
        self._set_status(THINKING)

    async def report_progress(
        self, progress: float, total: float | None, message: str | None
    ) -> None:
        """Show a progress notification sent by the server while a tool call is in progress.

        Has the signature of a fastmcp client progress handler.

        :param progress: progress so far
        :param total: total expected, if known
        :param message: progress message, if any
        """
        count = f"{progress:g}/{total:g}" if total else f"{progress:g}"
        text = f"{count} {message}" if message else count
        if self.rich:
            self.console.print(Text(f"  {text}", style="dim"))
            self._set_status(text)
        else:
            print(f"[progress] {text}", flush=True)

    def _set_status(self, status: str) -> None:
        """Set the status shown next to the spinner.

        :param status: status text
        """
        self._spinner.update(text=Text(status, style="dim"))

    def _start_live(self) -> None:
        """Start the live display of the spinner and reply, unless it is already shown."""
        if self._live is None:
            self._live = Live(
                console=self.console, get_renderable=self._render, transient=True,
                refresh_per_second=10,
            )
            self._live.start()

    def _stop_live(self) -> None:
        """Stop the live display, if it is shown."""
        if self._live is not None:
            self._live.stop()
            self._live = None

    def _render(self) -> RenderableType:
        """Return the live display: the reply being written, or else the spinner."""
        if self._reply.strip():
            return Group(Markdown(self._reply), self._spinner)
        return self._spinner

    def _print_block(self, text: str) -> None:
        """Print complete Markdown blocks of the reply permanently.

        :param text: Markdown text
        """
        if self._reply_blocks or self._after_tool_output:
            self.console.print()
        self._after_tool_output = False
        self.console.print(Markdown(text.strip()))
        self._reply_blocks += 1

    def _flush_reply(self) -> None:
        """Print any remaining text of the reply, e.g. before a tool call or the end of a turn."""
        if self.rich and self._reply.strip():
            self._print_block(self._reply)
        self._reply = ""
        self._reply_blocks = 0
