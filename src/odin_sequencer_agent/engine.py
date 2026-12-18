"""engine.py - chat agent engine using the tools of the odin-sequencer MCP server.

The agent is built with LangChain: a chat model, given by the configuration, is given the tools
of the MCP server via an MCP adapter. The server's published instructions are added to the system
prompt. Before any tool that may change the system runs, the user is asked to approve it. Replies
are streamed, and progress notifications from the server are shown as they arrive.

The engine is independent of how the user interacts with it: all interaction goes through an
AgentUI (see frontend.py), e.g. TerminalUI for the command-line agent. run_session runs a chat
session with a given user interface.

The chosen model provider's LangChain package must be installed, e.g. with the vertex extra:
odin-sequencer-agent[vertex].

Tim Nicholls, STFC Detector Systems Software Group.
"""

import functools
import logging
import sys
import threading
import time
import warnings
from concurrent.futures import Future
from typing import Any, Awaitable, Callable, TypeVar
from urllib.parse import urlparse

import anyio.to_thread
from fastmcp.client import Client
from fastmcp.client.elicitation import ElicitResult
from fastmcp.client.transports import StdioTransport
from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware, HumanInTheLoopMiddleware
from langchain.agents.middleware.types import ToolCallRequest
from langchain.chat_models import init_chat_model
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import BaseTool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from .approvals import describe_tool_call, needs_approval
from .commands import abort_and_report, abort_when_requested, available_commands, run_command
from .config import McpAgentConfig
from .frontend import AgentUI, TurnInterrupted
from .session import AbortNotes, ChatSession, TokenUsage, call_tool_data, run_cancellable

# The MCP adapter warns on import that it is a beta API, which is not useful to the user
with warnings.catch_warnings():
    warnings.filterwarnings("ignore", message=".*langchain.mcp.* is in beta")
    from langchain.mcp import MCPAdapter

# Client-side guidance only: what the server does and how to use it comes from the
# instructions the server publishes, which are appended in build_agent
SYSTEM = (
    "You operate a system through the tools of an MCP server. Follow the server's "
    "instructions below. Report what you found or did concisely."
)

EXIT_COMMANDS = {"exit", "quit"}

# Tools that report the outcome of a sequence, to whose results notes of the user's aborts are added
SEQUENCE_TOOLS = {"execute_sequence", "get_execution_status"}

# Content of the result recorded for a tool call that was cancelled by the user
CANCELLED_CONTENT = "Cancelled by the user before it completed"

logger = logging.getLogger(__name__)

T = TypeVar("T")


def make_llm(config: McpAgentConfig) -> BaseChatModel:
    """Create the configured chat model, using the settings for its provider.

    :param config: agent configuration
    :return: the chat model
    """
    # The provider is passed separately, since model names may contain ":" (e.g. qwen3:8b)
    return init_chat_model(
        config.model_name, model_provider=config.provider, **config.model_settings
    )


def make_client(config: McpAgentConfig, ui: AgentUI) -> Client:
    """Create the MCP client, connecting by URL or launching the server over stdio.

    A launched server is run with the same Python interpreter as the agent, so it comes from the
    same environment, and is stopped when the agent disconnects.

    :param config: agent configuration
    :param ui: user interface, which shows progress notifications from the server
    :return: the MCP client
    """
    target: Any
    if config.url is not None:
        target = config.url
    else:
        target = StdioTransport(
            sys.executable,
            [
                "-m", "odin_sequencer.mcp.server",
                "--config", str(config.server_config),
                "--transport", "stdio",
            ],
            keep_alive=False,
        )
    return Client(
        target, progress_handler=ui.report_progress, elicitation_handler=decline_elicitation
    )


def short_connection(config: McpAgentConfig) -> str:
    """Describe the connection to the MCP server briefly, for the toolbar.

    :param config: agent configuration
    :return: "stdio" for a launched server, or the host and port of its URL
    """
    if config.url is None:
        return "stdio"
    return urlparse(config.url).netloc or config.url


def describe_connection(config: McpAgentConfig) -> str:
    """Describe how the agent connects to the MCP server, for display to the user.

    :param config: agent configuration
    :return: description of the connection
    """
    if config.url is not None:
        return f"MCP server at {config.url}"
    return f"MCP server launched with configuration {config.server_config}"


async def decline_elicitation(message, response_type, params, context) -> ElicitResult:
    """Decline any request from the server for user input.

    Setting our own elicitation handler stops MCPAdapter from installing its interrupt-based
    one. On a modern-protocol server, that handler's tool call path doesn't pass a progress
    callback, so no progress notifications would be sent. The odin-sequencer server doesn't
    request user input, so nothing is lost.
    """
    return ElicitResult(action="decline")


async def list_server_tools(adapter: MCPAdapter) -> tuple[list[BaseTool], str | None]:
    """List the MCP server's tools, and get the instructions it published.

    :param adapter: MCP adapter, connected to the server
    :return: tuple of the server's tools and its instructions, or None if it has none
    """
    tools = await adapter.list_tools()
    # The instructions were published when the connection was established
    # (a multi-server ClientGroup has no single set of instructions)
    client = adapter.client
    instructions = client.instructions if isinstance(client, Client) else None
    return tools, instructions


class AbortNoteMiddleware(AgentMiddleware):
    """Add notes of the user's aborts to the results of tool calls reporting a sequence's outcome.

    The interface aborts a sequence by calling the MCP server directly, so without a note the
    agent sees the sequence aborted without knowing why, and blames something else. The note is
    added to the next result of execute_sequence or get_execution_status: usually the call that
    was waiting for the sequence when the user aborted it.
    """

    def __init__(self, notes: AbortNotes) -> None:
        """Initialise the middleware.

        :param notes: notes of the user's aborts, shared with the chat session
        """
        super().__init__()
        self.notes = notes

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command]],
    ) -> ToolMessage | Command:
        """Run the tool call, adding any pending notes to its result if it reports a sequence."""
        result = await handler(request)
        if isinstance(result, ToolMessage) and request.tool_call["name"] in SEQUENCE_TOOLS:
            note = self.notes.take()
            if note:
                add_text(result, note)
        return result


def add_text(message: ToolMessage, text: str) -> None:
    """Add a paragraph of text to the end of a message's content.

    :param message: the message, changed in place
    :param text: text to add
    """
    if isinstance(message.content, str):
        message.content = f"{message.content}\n\n{text}" if message.content else text
    else:
        message.content = [*message.content, {"type": "text", "text": text}]


def create_chat_agent(
    llm: BaseChatModel, tools: list[BaseTool], instructions: str | None, abort_notes: AbortNotes
) -> Any:
    """Create the agent from the chat model and the MCP server's tools and instructions.

    :param llm: chat model to use
    :param tools: the MCP server's tools
    :param instructions: instructions published by the MCP server, if any
    :param abort_notes: notes of the user's aborts, shared with the chat session, to add to the
                        results of tool calls reporting a sequence's outcome
    :return: the agent
    """
    system_prompt = f"{SYSTEM}\n\nServer instructions:\n{instructions}" if instructions else SYSTEM

    # Pause for approval before running any tool that may change the system
    approval = HumanInTheLoopMiddleware(
        interrupt_on={
            tool.name: {"allowed_decisions": ["approve", "reject"]}
            for tool in tools
            if needs_approval(tool)
        },
        interrupt_mode="per_call",
    )

    # The checkpointer keeps the conversation history per thread_id between prompts, and
    # holds the run's state while it is paused for approval
    return create_agent(
        llm,
        tools=tools,
        system_prompt=system_prompt,
        middleware=[approval, AbortNoteMiddleware(abort_notes)],
        checkpointer=InMemorySaver(),
    )


async def stream_run(
    agent, run_input: Any, config: dict, ui: AgentUI, usage: TokenUsage | None = None
) -> None:
    """Run the agent, streaming the reply text and showing tool calls as they happen.

    Token usage reported with the streamed reply is added to usage, if given.
    """
    async for mode, data in agent.astream(
        run_input, config, stream_mode=["messages", "updates"]
    ):
        if mode == "messages":
            chunk, _metadata = data
            # Streaming models send message chunks; others send the complete message
            if isinstance(chunk, AIMessage):
                if usage is not None:
                    usage.add(chunk.usage_metadata)
                if chunk.text:
                    ui.reply_text(chunk.text)
        else:
            show_updates(data, ui)


def show_updates(updates: dict[str, Any], ui: AgentUI) -> None:
    """Show the tool calls and tool results in the state updates of a run.

    :param updates: state updates, keyed by the name of the node that made them
    :param ui: user interface
    """
    for node, update in updates.items():
        # Interrupts are read from the agent state once the run pauses
        if node == "__interrupt__":
            continue
        for message in (update or {}).get("messages", []):
            if isinstance(message, AIMessage):
                for call in message.tool_calls:
                    ui.tool_call(call["name"], call["args"])
            elif isinstance(message, ToolMessage):
                ui.tool_result(message.content, error=message.status == "error")


async def review_tool_call(request: dict, session: ChatSession) -> dict:
    """Ask the user to approve or reject a tool call, returning their decision.

    The user can allow the call for the rest of the session. The approval covers a specific
    sequence or context method, or other tools as a whole, and calls it covers are then
    approved without asking.

    :raises TurnInterrupted: if the user cancelled the turn
    """
    ui = session.ui
    description = describe_tool_call(request["name"], request["args"])
    if description.scope in session.auto_approved:
        ui.info(f"Auto-approved: {description.one_line()}")
        return {"type": "approve"}

    review = await ui.review(description)
    if review.decision == "always":
        session.auto_approved[description.scope] = description.scope_label
        ui.info(f"Allowed {description.scope_label} without asking for the rest of the session.")
    if review.decision != "reject":
        return {"type": "approve"}
    return {"type": "reject", "message": review.reason} if review.reason else {"type": "reject"}


async def run_until_paused(session: ChatSession, run_input: Any) -> None:
    """Run the agent until it finishes or pauses for approval, showing its progress."""
    session.ui.start_turn()
    try:
        await stream_run(
            session.agent, run_input, session.run_config, session.ui, session.usage
        )
    finally:
        session.ui.end_turn()


async def run_turn(session: ChatSession, prompt: str) -> None:
    """Send one prompt, asking for approval whenever the run pauses before a tool call.

    :raises TurnInterrupted: if the user cancelled the turn when asked for approval
    """
    agent, config = session.agent, session.run_config
    # Aborts the agent hasn't been told about yet, e.g. made between turns, go ahead of the prompt
    note = session.abort_notes.take()
    content = f"{note}\n\n{prompt}" if note else prompt
    run_input: Any = {"messages": [{"role": "user", "content": content}]}
    while True:
        await run_until_paused(session, run_input)
        interrupts = (await agent.aget_state(config)).interrupts
        if not interrupts:
            break

        decisions = {}
        for pending in interrupts:
            if pending.value.get("type") != "tool_approval":
                raise RuntimeError(f"Unsupported interrupt: {pending.value}")
            decisions[pending.id] = await review_tool_call(pending.value, session)
        run_input = Command(resume=decisions)


async def chat_turn(session: ChatSession, prompt: str) -> None:
    """Send one prompt, allowing the user to cancel the turn, e.g. with Ctrl-C.

    If the turn is cancelled, the conversation is repaired so that it can continue, and the user
    is offered the chance to abort a sequence left running. The user can also abort a sequence
    during the turn without cancelling it, where the interface allows.
    """
    abort_watcher = functools.partial(abort_when_requested, session)
    if await run_cancellable(session.ui, run_turn, session, prompt, watchers=[abort_watcher]):
        session.ui.warning("Cancelled.")
        await repair_after_cancel(session)
        await offer_abort(session)


def unanswered_tool_calls(messages: list) -> list[ToolMessage]:
    """Return results to record for the tool calls in the last AI message that have none.

    A turn cancelled while tools were running, or waiting for approval, leaves tool calls without
    results, which chat models reject in the next request.

    :param messages: messages of the conversation
    :return: a ToolMessage marking each unanswered tool call as cancelled
    """
    answered = {m.tool_call_id for m in messages if isinstance(m, ToolMessage)}
    for message in reversed(messages):
        if isinstance(message, AIMessage):
            return [
                ToolMessage(content=CANCELLED_CONTENT, tool_call_id=call["id"],
                            name=call["name"], status="error")
                for call in message.tool_calls
                if call["id"] not in answered
            ]
    return []


async def repair_after_cancel(session: ChatSession) -> None:
    """Record results for any tool calls left unanswered by a cancelled turn.

    The results are added as if from the tools node, which also clears any pending approval.
    """
    agent, config = session.agent, session.run_config
    state = await agent.aget_state(config)
    results = unanswered_tool_calls(state.values.get("messages", []))
    if results:
        await agent.aupdate_state(config, {"messages": results}, as_node="tools")


async def offer_abort(session: ChatSession) -> None:
    """Offer to abort a sequence that is still running after a turn was cancelled.

    Cancelling a tool call doesn't stop a sequence it started, so the sequence may still be
    running on the sequencer.
    """
    ui = session.ui
    try:
        status = await call_tool_data(session.client, "get_execution_status", {"wait_s": 0})
    except Exception as e:
        logger.debug("Failed to get execution status after cancel", exc_info=True)
        ui.error(f"Unable to check whether a sequence is still running: {e}")
        return
    if status.get("state") != "running":
        return

    sequence = status.get("sequence") or "unknown"
    try:
        abort = await ui.confirm(f"Sequence '{sequence}' is still running. Abort it?")
    except TurnInterrupted:
        abort = False
    if not abort:
        ui.info("The sequence is still running. Ask the agent about its status or to abort it.")
        return

    try:
        await abort_and_report(session)
    except Exception as e:
        logger.debug("Abort failed", exc_info=True)
        ui.error(f"Failed to abort the sequence: {e}")


def start_in_thread(func: Callable[..., T], *args: Any) -> Future[T]:
    """Start calling a function in a daemon thread, returning a future for its result.

    The thread is a daemon so that, if the agent fails while it runs, the agent can exit without
    waiting for it.

    :param func: function to call
    :param args: arguments of the call
    :return: future that gives the function's result or raises its exception
    """
    future: Future[T] = Future()

    def call() -> None:
        future.set_running_or_notify_cancel()
        try:
            future.set_result(func(*args))
        except BaseException as e:  # noqa: BLE001 - passed to whoever waits for the result
            future.set_exception(e)

    threading.Thread(target=call, name=f"start-{func.__name__}", daemon=True).start()
    return future


def timed(func: Callable[..., T], description: str) -> Callable[..., T]:
    """Wrap a function to log how long each call takes, at INFO level.

    :param func: function to wrap
    :param description: description of what the function does, for the log
    :return: the wrapped function
    """
    def wrapper(*args: Any) -> T:
        start = time.monotonic()
        result = func(*args)
        logger.info("%s took %.2f s", description, time.monotonic() - start)
        return result

    return wrapper


async def run_session(config: McpAgentConfig, ui: AgentUI) -> None:
    """Run a chat session with the given user interface until the user exits.

    :param config: agent configuration
    :param ui: user interface
    """
    # The commands are offered from the start, so that web clients connecting during startup get
    # them in their snapshot
    offer_commands(ui)
    ui.activity(f"Loading model {config.model} and connecting to the MCP server…")
    try:
        # Creating the model imports its provider's packages and may load credentials, which
        # takes a few seconds, so it is done in a thread while connecting to the MCP server
        llm_future = start_in_thread(timed(make_llm, "Loading the model"), config)

        start = time.monotonic()
        async with MCPAdapter(make_client(config, ui)) as adapter:
            tools, instructions = await list_server_tools(adapter)
            logger.info("Connecting to the MCP server took %.2f s", time.monotonic() - start)
            ui.info(f"Connected to {describe_connection(config)} ({len(tools)} tools).")

            llm = await anyio.to_thread.run_sync(llm_future.result, abandon_on_cancel=True)
            ui.info(f"Using model {config.model}.")
            abort_notes = AbortNotes()
            agent = create_chat_agent(llm, tools, instructions, abort_notes)

            # The adapter was given a single client, so it doesn't make a group of them
            client = adapter.client
            if not isinstance(client, Client):
                raise TypeError(f"Expected an MCP client, not {type(client).__name__}")
            session = ChatSession(
                agent, client, ui, tools=tools, model=config.model,
                connection=short_connection(config), abort_notes=abort_notes,
            )
            ui.activity(None)
            await prompt_loop(session)
    finally:
        ui.activity(None)


def offer_commands(ui: AgentUI) -> None:
    """Give the user interface the slash commands to offer, e.g. for completion.

    :param ui: user interface
    """
    ui.set_commands(
        {name: (c.help, c.arguments) for name, c in available_commands(ui).items()}
    )


async def prompt_loop(session: ChatSession) -> None:
    """Read and answer the user's prompts and slash commands until the user exits.

    :param session: the chat session, with its agent, MCP client and user interface
    """
    ui = session.ui
    ui.set_status(session.status)
    ui.info(ui.welcome_text)

    while (prompt := await ui.read_prompt()) is not None:
        prompt = prompt.strip()
        if not prompt:
            continue
        if prompt.lower() in EXIT_COMMANDS:
            break
        try:
            if prompt.startswith("/"):
                if await run_command(session, prompt):
                    break
            else:
                await chat_turn(session, prompt)
        except Exception as e:
            # Report the error and carry on, rather than ending the session
            logger.debug("Turn failed", exc_info=True)
            ui.error(f"{type(e).__name__}: {e}")
