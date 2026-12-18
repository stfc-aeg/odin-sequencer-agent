"""Tests for the odin-sequencer MCP agent."""

import io
import os
import signal
import sys

import anyio
import pytest
from fastmcp.client.transports import StdioTransport, StreamableHttpTransport
from langchain.agents import create_agent
from langchain.agents.middleware import HumanInTheLoopMiddleware
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import StructuredTool
from langchain_core.tools import tool as lc_tool
from langgraph.checkpoint.memory import InMemorySaver
from prompt_toolkit.completion import CompleteEvent
from prompt_toolkit.document import Document
from prompt_toolkit.history import FileHistory, InMemoryHistory
from rich.console import Console

from odin_sequencer_agent import commands, engine
from odin_sequencer_agent.approvals import (
    ToolCallDescription,
    describe_tool_call,
    parse_approval,
)
from odin_sequencer_agent.config import McpAgentConfig
from odin_sequencer_agent.frontend import AgentUI, TurnInterrupted
from odin_sequencer_agent.session import AbortNotes, TokenUsage, run_cancellable
from odin_sequencer_agent.terminal import (
    CommandCompleter,
    TerminalUI,
    format_call,
    make_history,
    split_complete_blocks,
)
from odin_sequencer_agent.web.ui import WebUI

from .fakes import FakeClient, FakeModel


def plain_ui(console=None):
    """Make a non-interactive user interface, with plain output unless given a console."""
    return TerminalUI(interactive=False, console=console or Console(force_terminal=False))


def make_tool(annotations):
    """Make a tool with the given MCP annotations, in the metadata form used by MCPAdapter."""
    def noop() -> None:
        """Do nothing."""

    metadata = {"mcp": {"tool": {"annotations": annotations}}} if annotations is not None else None
    return StructuredTool.from_function(noop, metadata=metadata)


@pytest.mark.parametrize("annotations, expected", [
    ({"read_only_hint": True}, False),
    ({"read_only_hint": False}, True),
    ({"destructive_hint": False}, True),
    ({}, True),
    (None, True),
])
def test_needs_approval(annotations, expected):
    """Test that only tools marked read-only run without approval."""
    assert engine.needs_approval(make_tool(annotations)) is expected


def test_make_llm(monkeypatch):
    """Test that the chat model is created with the provider's settings and base URL."""
    calls = []
    monkeypatch.setattr(engine, "init_chat_model", lambda *args, **kwargs: calls.append(
        (args, kwargs)) or "llm")
    config = McpAgentConfig(
        model="ollama:qwen3:8b", url="http://h/mcp", base_url="http://localhost:11434",
        provider_settings={"ollama": {"temperature": 0.2}, "openai": {"max_tokens": 1}},
    )

    assert engine.make_llm(config) == "llm"
    assert calls == [(("qwen3:8b",), {
        "model_provider": "ollama", "temperature": 0.2, "base_url": "http://localhost:11434",
    })]


def test_make_client_url():
    """Test that a URL connects with the streamable-http transport."""
    client = engine.make_client(McpAgentConfig(model="a:b", url="http://h:8000/mcp"), plain_ui())
    assert isinstance(client.transport, StreamableHttpTransport)
    assert client.transport.url == "http://h:8000/mcp"


def test_make_client_stdio():
    """Test that a server configuration launches the server over stdio, with the same Python."""
    client = engine.make_client(
        McpAgentConfig(model="a:b", server_config="server.cfg"), plain_ui()
    )
    transport = client.transport
    assert isinstance(transport, StdioTransport)
    assert transport.command == sys.executable
    assert transport.args == [
        "-m", "odin_sequencer.mcp.server", "--config", "server.cfg", "--transport", "stdio",
    ]
    assert transport.keep_alive is False


def test_describe_connection():
    """Test the description of the connection shown to the user."""
    assert "http://h/mcp" in engine.describe_connection(McpAgentConfig(model="a:b", url="http://h/mcp"))
    assert "launched with configuration s.cfg" in engine.describe_connection(
        McpAgentConfig(model="a:b", server_config="s.cfg"))


@pytest.mark.parametrize("text, expected", [
    ("", ("", "")),
    ("partial", ("", "partial")),
    ("one line\n", ("", "one line\n")),
    ("para one\n\npara two", ("para one\n\n", "para two")),
    ("a\n\nb\n\nc", ("a\n\nb\n\n", "c")),
    # The blank line isn't complete until its newline arrives
    ("para one\n", ("", "para one\n")),
    ("para one\n ", ("", "para one\n ")),
    # Blank lines inside an open code fence don't split
    ("text\n\n```python\nx = 1\n\ny = 2\n", ("text\n\n", "```python\nx = 1\n\ny = 2\n")),
    # Once the fence is closed, a following blank line splits
    ("```\nx\n\ny\n```\n\nafter", ("```\nx\n\ny\n```\n\n", "after")),
    ("~~~\nx\n\n", ("", "~~~\nx\n\n")),
])
def test_split_complete_blocks(text, expected):
    """Test splitting streamed Markdown after the last blank line outside a code fence."""
    assert split_complete_blocks(text) == expected


def test_split_complete_blocks_rejoins():
    """Test that the split parts always rejoin to the original text."""
    text = "# Title\n\nSome text\n\n```\ncode\n\nmore\n```\n\n- item\n- item"
    for end in range(len(text) + 1):
        done, rest = split_complete_blocks(text[:end])
        assert done + rest == text[:end]


def test_format_call():
    """Test compact formatting of tool calls, truncating long arguments."""
    assert format_call("execute_sequence", {"name": "add", "params": {"a": 1}}) == (
        "execute_sequence(name='add', params={'a': 1})"
    )
    assert format_call("list_sequences", {}) == "list_sequences()"
    formatted = format_call("t", {"x": "y" * 50}, max_length=20)
    assert formatted == "t(" + ("x='" + "y" * 50)[:19] + "…)"


def test_make_history(tmp_path, monkeypatch):
    """Test that the history is kept in a file, with ~ expanded, unless no file is given."""
    assert isinstance(make_history(""), InMemoryHistory)
    monkeypatch.setenv("HOME", str(tmp_path))
    history = make_history("~/history")
    assert isinstance(history, FileHistory)
    assert str(history.filename) == str(tmp_path / "history")


def test_plain_output(capsys):
    """Test that output that isn't to a terminal is printed as plain text."""
    ui = plain_ui()
    assert not ui.rich
    ui.start_turn()
    ui.reply_text("Hello **world**\n\nmore")
    ui.tool_call("execute_sequence", {"name": "add"})
    ui.tool_result("ValueError: bad", error=True)
    ui.end_turn()
    ui.error("oops")
    out = capsys.readouterr().out
    assert "Hello **world**\n\nmore" in out
    assert "[tool] execute_sequence({'name': 'add'})" in out
    assert "[tool error] ValueError: bad" in out
    assert "[error] oops" in out


def test_plain_progress(capsys):
    """Test that progress notifications are printed as plain text."""
    ui = plain_ui()
    anyio.run(ui.report_progress, 2, None, "add: loop 2")
    anyio.run(ui.report_progress, 1, 4, None)
    assert capsys.readouterr().out == "[progress] 2 add: loop 2\n[progress] 1/4\n"


def test_rich_output_renders_markdown():
    """Test that terminal output renders the reply as Markdown, block by block."""
    console = Console(
        force_terminal=True, force_interactive=False, width=60, record=True, color_system=None
    )
    ui = plain_ui(console)
    assert ui.rich
    ui.start_turn()
    for chunk in ["# Res", "ult\n\nThe answer ", "is **5**.\n\n", "- one\n- two"]:
        ui.reply_text(chunk)
    ui.tool_call("describe_sequence", {"name": "add"})
    ui.reply_text("Described.")
    ui.end_turn()
    # Rich pads lines to the console width
    text = "\n".join(line.rstrip() for line in console.export_text().splitlines())
    assert "Result" in text and "# Result" not in text
    assert "The answer is 5." in text and "**" not in text
    assert "• one" in text
    # Tool calls are separated from the reply text before and after them by a blank line
    assert "• two\n\n⚙ describe_sequence(name='add')\n\nDescribed." in text


@pytest.mark.parametrize("answer, expected", [
    ("y", "approve"), ("YES", "approve"), (" y ", "approve"),
    ("a", "always"), ("Always", "always"),
    ("", "reject"), (None, "reject"), ("n", "reject"), ("maybe", "reject"),
])
def test_parse_approval(answer, expected):
    """Test interpretation of answers to approval requests."""
    assert parse_approval(answer) == expected


def test_unanswered_tool_calls():
    """Test that cancelled results are made for unanswered calls in the last AI message only."""
    calls = [{"name": "a", "args": {}, "id": "1"}, {"name": "b", "args": {}, "id": "2"}]
    assert engine.unanswered_tool_calls([]) == []
    assert engine.unanswered_tool_calls([HumanMessage("hi")]) == []
    assert engine.unanswered_tool_calls([HumanMessage("hi"), AIMessage("hello")]) == []

    messages = [
        AIMessage("", tool_calls=[{"name": "old", "args": {}, "id": "0"}]),
        HumanMessage("hi"), AIMessage("", tool_calls=calls), ToolMessage("ok", tool_call_id="1"),
    ]
    results = engine.unanswered_tool_calls(messages)
    assert [(r.tool_call_id, r.name, r.status) for r in results] == [("2", "b", "error")]
    assert results[0].content == engine.CANCELLED_CONTENT

    messages.append(ToolMessage("ok", tool_call_id="2"))
    assert engine.unanswered_tool_calls(messages) == []


@lc_tool
async def slow_tool() -> str:
    """Take a long time, sending SIGINT to this process first if asked to."""
    if SEND_SIGINT:
        os.kill(os.getpid(), signal.SIGINT)
    await anyio.sleep(10)
    return "done"


SEND_SIGINT = False


def make_session(answers, state="idle"):
    """Make a chat session with a fake model that calls slow_tool, then replies twice.

    :param answers: answers the user gives to questions, or exceptions to raise
    :param state: execution state reported by the fake client
    """
    model = FakeModel(seen=[], responses=[
        AIMessage("", tool_calls=[{"name": "slow_tool", "args": {}, "id": "c1"}]),
        AIMessage("after cancel"),
    ])
    agent = create_agent(model, tools=[slow_tool], checkpointer=InMemorySaver(), middleware=[
        HumanInTheLoopMiddleware(
            interrupt_on={"slow_tool": {"allowed_decisions": ["approve", "reject"]}},
            interrupt_mode="per_call",
        ),
    ])
    session = engine.ChatSession(agent, FakeClient(state), plain_ui())
    questions = []
    answers = iter(answers)

    async def ask(question):
        questions.append(question)
        answer = next(answers)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    session.ui.ask = ask
    return session, model, questions


async def check_repaired(session, model):
    """Check that the next turn works, with the cancelled call recorded as cancelled."""
    await engine.chat_turn(session, "again")
    assert model.seen[-1] == ["HumanMessage", "AIMessage", "ToolMessage", "HumanMessage"]
    messages = (await session.agent.aget_state(session.run_config)).values["messages"]
    assert messages[2].content == engine.CANCELLED_CONTENT
    assert messages[-1].content == "after cancel"


@pytest.mark.anyio
async def test_ctrl_c_at_approval_cancels_turn(capsys):
    """Test that Ctrl-C at the approval prompt cancels the turn and repairs the conversation."""
    session, model, questions = make_session([TurnInterrupted()])
    await engine.chat_turn(session, "go")
    assert "Cancelled." in capsys.readouterr().out
    # Nothing was running, so no abort was offered
    assert session.client.calls == [("get_execution_status", {"wait_s": 0})]
    await check_repaired(session, model)


@pytest.mark.anyio
async def test_sigint_during_tool_cancels_turn_and_offers_abort(capsys, monkeypatch):
    """Test that SIGINT while a tool runs cancels the turn, offering to abort the sequence."""
    monkeypatch.setattr(sys.modules[__name__], "SEND_SIGINT", True)
    session, model, questions = make_session(["y", "y"], state="running")
    with anyio.fail_after(5):
        await engine.chat_turn(session, "go")
    assert "Cancelled." in capsys.readouterr().out
    assert "Sequence 'slow_seq' is still running" in questions[-1]
    # After aborting, the outcome is shown
    assert session.client.calls == [
        ("get_execution_status", {"wait_s": 0}), ("abort_sequence", {}),
        ("get_execution_status", {"wait_s": 0}),
    ]
    # The agent is told with the next prompt
    assert session.abort_notes.notes == [
        "between your replies, the user aborted sequence 'slow_seq' using the agent's interface, "
        "and its state is now running"
    ]
    monkeypatch.setattr(sys.modules[__name__], "SEND_SIGINT", False)
    await check_repaired(session, model)
    messages = (await session.agent.aget_state(session.run_config)).values["messages"]
    assert messages[3].content.startswith("Note from the agent's interface: between your replies")
    assert messages[3].content.endswith("\n\nagain")


@pytest.mark.anyio
async def test_always_approves_sequence_for_session(capsys):
    """Test that answering 'a' allows that sequence, and only it, for the rest of the session."""
    session, _model, questions = make_session(["a", "n", ""])
    add = {"name": "execute_sequence", "args": {"name": "add", "params": {"a": 1}}}
    assert await engine.review_tool_call(add, session) == {"type": "approve"}
    assert session.auto_approved == {"execute_sequence:add": "sequence add"}
    assert "[a]lways allow sequence add" in questions[0]

    # The same sequence with other parameters runs without asking
    add_again = {"name": "execute_sequence", "args": {"name": "add", "params": {"a": 2}}}
    assert await engine.review_tool_call(add_again, session) == {"type": "approve"}
    assert len(questions) == 1
    assert "Auto-approved: Run sequence add (a=2)" in capsys.readouterr().out

    # Another sequence still needs approval
    other = {"name": "execute_sequence", "args": {"name": "abortable_sequence"}}
    assert await engine.review_tool_call(other, session) == {"type": "reject"}
    assert "[a]lways allow sequence abortable_sequence" in questions[1]


@pytest.mark.anyio
async def test_reject_with_reason():
    """Test that a rejection carries the reason given."""
    session, _model, _questions = make_session(["n", "not now"])
    request = {"name": "execute_sequence", "args": {}}
    assert await engine.review_tool_call(request, session) == {
        "type": "reject", "message": "not now",
    }


@pytest.fixture
def anyio_backend():
    """Run anyio tests with asyncio, as the agent does."""
    return "asyncio"


@pytest.mark.parametrize("name, args, expected", [
    ("execute_sequence", {"name": "add", "params": {"a": 1, "b": "x"}, "wait_s": 15},
     ToolCallDescription("Run sequence add", [("a", "1"), ("b", "x")],
                         "execute_sequence:add", "sequence add")),
    ("execute_sequence", {"name": "add"},
     ToolCallDescription("Run sequence add", [("parameters", "defaults")],
                         "execute_sequence:add", "sequence add")),
    ("call_context_method",
     {"context": "dev", "method": "write_reg", "args": [3, [1, 2]], "kwargs": {"check": True}},
     ToolCallDescription("Call dev.write_reg(3, [1, 2], check=True)", [],
                         "call_context_method:dev.write_reg", "context method dev.write_reg")),
    ("call_context_method", {"context": "dev", "method": "reset"},
     ToolCallDescription("Call dev.reset()", [],
                         "call_context_method:dev.reset", "context method dev.reset")),
    ("abort_sequence", {},
     ToolCallDescription("Abort the running sequence", [], "abort_sequence",
                         "aborting sequences")),
    ("reload_sequences", {},
     ToolCallDescription("Reload the sequence modules", [], "reload_sequences",
                         "reloading sequences")),
    ("other_tool", {"x": [1]},
     ToolCallDescription("Call tool other_tool", [("x", "[1]")], "other_tool", "tool other_tool")),
])
def test_describe_tool_call(name, args, expected):
    """Test plain-language descriptions and approval scopes of tool calls."""
    assert describe_tool_call(name, args) == expected


def test_one_line_description():
    """Test the one-line form of a tool call description."""
    assert ToolCallDescription("Run sequence add", [("a", "1"), ("b", "2")]).one_line() == (
        "Run sequence add (a=1, b=2)"
    )
    assert ToolCallDescription("Abort the running sequence").one_line() == (
        "Abort the running sequence"
    )


def test_approval_request_rendering(capsys):
    """Test that approval requests show the summary and details, in rich and plain output."""
    console = Console(
        file=io.StringIO(), force_terminal=True, width=60, record=True, color_system=None
    )
    plain_ui(console).approval_request("Run sequence add", [("a", "1"), ("b", "2")])
    text = console.export_text()
    assert "Approval needed" in text and "Run sequence add" in text
    assert "a = 1" in text and "b = 2" in text and "{" not in text
    assert "This may change the system." in text

    plain_ui().approval_request("Run sequence add", [("a", "1")])
    assert capsys.readouterr().out == (
        "Run sequence add - this may change the system.\n    a = 1\n"
    )


def command_session(results=None, state="idle", answers=()):
    """Make a chat session for testing slash commands, with plain output."""
    tools = [make_tool({"read_only_hint": True}), make_tool(None)]
    tools[0].name, tools[1].name = "list_sequences", "execute_sequence"
    session = engine.ChatSession(
        None, FakeClient(state, results), plain_ui(), tools=tools, model="p:m",
        connection="stdio",
    )
    answers = iter(answers)

    async def ask(question):
        return next(answers)

    session.ui.ask = ask
    return session


def run_command(session, line):
    """Run a slash command, returning whether it asked to quit."""
    return anyio.run(commands.run_command, session, line)


def test_command_help(capsys):
    """Test that /help lists the commands."""
    assert run_command(command_session(), "/help") is False
    out = capsys.readouterr().out
    for usage in ("/help", "/tools", "/sequences [module] [pattern]", "/status", "/abort",
                  "/approvals [reset]", "/clear", "/exit"):
        assert usage in out


def test_command_tools(capsys):
    """Test that /tools lists the tools, marking those that need approval."""
    run_command(command_session(), "/tools")
    out = capsys.readouterr().out
    assert "list_sequences  -  Do nothing." in out
    assert "execute_sequence  needed  Do nothing." in out


@pytest.mark.parametrize("line, params", [
    ("/sequences", {}),
    ("/sequences example_sequences", {"module": "example_sequences"}),
    ("/sequences *add*", {"pattern": "*add*"}),
    ("/sequences example_sequences a?d", {"module": "example_sequences", "pattern": "a?d"}),
])
def test_command_sequences_arguments(line, params):
    """Test how /sequences passes its arguments to list_sequences."""
    session = command_session({"list_sequences": {"total": 0, "matched": 0, "sequences": {}}})
    run_command(session, line)
    assert session.client.calls == [("list_sequences", params)]


def test_command_sequences_listing(capsys):
    """Test that /sequences shows sequences, or the number in each module."""
    listing = {"total": 3, "matched": 2,
               "sequences": {"mod": {"add": "Add numbers.", "sub": "Subtract."}}}
    run_command(command_session({"list_sequences": listing}), "/sequences")
    out = capsys.readouterr().out
    assert "Sequences (2 of 3):" in out
    assert "mod  add  Add numbers." in out and "mod  sub  Subtract." in out

    overview = {"total": 300, "matched": 300, "modules": {"a": 200, "b": 100},
                "message": "Too many to list."}
    run_command(command_session({"list_sequences": overview}), "/sequences")
    out = capsys.readouterr().out
    assert "a  200" in out and "b  100" in out and "Too many to list." in out


def test_command_sequences_usage(capsys):
    """Test that /sequences with too many arguments shows its usage."""
    session = command_session()
    run_command(session, "/sequences a b c")
    assert "Usage: /sequences [module] [pattern]" in capsys.readouterr().out
    assert session.client.calls == []


def test_command_status(capsys):
    """Test that /status shows the execution status and recent logs."""
    status = {
        "state": "completed", "sequence": "add", "params": {"a": 1}, "elapsed_s": 5.0,
        "result": 3, "logs": [f"line {i}" for i in range(12)],
    }
    session = command_session({"get_execution_status": status})
    run_command(session, "/status")
    out = capsys.readouterr().out
    assert session.client.calls == [("get_execution_status", {"wait_s": 0})]
    for text in ("State: completed", "Sequence: add", "Parameters: a=1", "Elapsed: 5.0 s",
                 "Result: 3", "(2 earlier log lines not shown)", "line 11"):
        assert text in out
    assert "line 1\n" not in out


def test_status_fields_running_and_failed():
    """Test the status fields shown for running and failed executions."""
    running = {"state": "running", "sequence": "s", "params": {}, "progress":
               {"current": 3, "total": 10}, "abort_requested": True}
    assert commands.status_fields(running) == [
        ("State", "running"), ("Sequence", "s"), ("Parameters", "defaults"),
        ("Progress", "3/10"), ("Abort", "requested"),
    ]
    failed = {"state": "failed", "error": "ValueError: x", "error_type": "sequence"}
    assert ("Error", "ValueError: x (sequence)") in commands.status_fields(failed)
    idle = {"state": "idle", "message": "No sequence has been executed by this server"}
    assert commands.status_fields(idle) == [
        ("State", "idle"), ("Message", "No sequence has been executed by this server"),
    ]


@pytest.mark.parametrize("answer, aborted", [("y", True), ("n", False), (None, False)])
def test_command_abort(capsys, answer, aborted):
    """Test that /abort aborts the sequence only if the user confirms, then shows the outcome."""
    session = command_session(answers=[answer], state="aborted")
    run_command(session, "/abort")
    expected = [("abort_sequence", {}), ("get_execution_status", {"wait_s": 0})]
    assert session.client.calls == (expected if aborted else [])
    out = capsys.readouterr().out
    assert ("Sequence execution aborted" in out) is aborted
    assert ("Execution status" in out) is aborted
    # A note to tell the agent with the next prompt
    assert session.abort_notes.notes == ([
        "between your replies, the user aborted sequence 'slow_seq' using the agent's interface, "
        "and its state is now aborted"
    ] if aborted else [])


def test_command_abort_without_a_sequence_leaves_no_note():
    """Test that /abort when no sequence has run doesn't tell the agent anything.

    The server says it aborted even when nothing was running.
    """
    session = command_session(answers=["y"], results={"get_execution_status": {"state": "idle"}})
    run_command(session, "/abort")
    assert session.abort_notes.notes == []


def test_abort_notes():
    """Test that notes of aborts are given as one note, once, and dropped by a new conversation."""
    notes = AbortNotes()
    assert notes.take() is None
    notes.add("one thing")
    notes.add("another")
    assert notes.take() == "Note from the agent's interface: one thing; another."
    assert notes.take() is None

    session = command_session()
    session.abort_notes.add("old")
    session.new_conversation()
    assert session.abort_notes.take() is None


@pytest.mark.anyio
async def test_abort_note_middleware_adds_notes_to_sequence_results():
    """Test that notes of aborts are added to the next result reporting a sequence, only."""

    @lc_tool
    async def list_sequences() -> str:
        """List the sequences."""
        return "[]"

    @lc_tool
    async def execute_sequence() -> str:
        """Run a sequence."""
        return '{"state": "aborted"}'

    notes = AbortNotes()
    notes.add("the user aborted it")
    model = FakeModel(seen=[], responses=[
        AIMessage("", tool_calls=[{"name": "list_sequences", "args": {}, "id": "c1"}]),
        AIMessage("", tool_calls=[{"name": "execute_sequence", "args": {}, "id": "c2"},
                                  {"name": "execute_sequence", "args": {}, "id": "c3"}]),
        AIMessage("done"),
    ])
    agent = create_agent(model, tools=[list_sequences, execute_sequence],
                         middleware=[engine.AbortNoteMiddleware(notes)])
    messages = (await agent.ainvoke({"messages": [{"role": "user", "content": "go"}]}))["messages"]
    results = [m.content for m in messages if isinstance(m, ToolMessage)]
    assert sorted(results) == sorted([
        "[]",
        '{"state": "aborted"}\n\nNote from the agent\'s interface: the user aborted it.',
        '{"state": "aborted"}',
    ])


def test_add_text_to_content_blocks():
    """Test that a note is added to a tool result with a list of content blocks as a new block."""
    message = ToolMessage(content=[{"type": "text", "text": "result"}], tool_call_id="c1")
    engine.add_text(message, "note")
    assert message.content == [{"type": "text", "text": "result"}, {"type": "text", "text": "note"}]


def test_command_approvals(capsys):
    """Test that /approvals lists and resets the session's approvals."""
    session = command_session()
    run_command(session, "/approvals")
    assert "Nothing is allowed without asking" in capsys.readouterr().out

    session.auto_approved["execute_sequence:add"] = "sequence add"
    run_command(session, "/approvals")
    assert "  sequence add" in capsys.readouterr().out

    run_command(session, "/approvals reset")
    assert session.auto_approved == {}
    run_command(session, "/approvals bogus")
    assert "Usage: /approvals [reset]" in capsys.readouterr().out


def test_command_clear():
    """Test that /clear starts a new conversation thread."""
    session = command_session()
    first = session.thread_id
    run_command(session, "/clear")
    run_command(session, "/clear")
    assert len({first, session.thread_id}) == 2
    assert session.run_config == {"configurable": {"thread_id": session.thread_id}}


@pytest.mark.parametrize("line", ["/exit", "/quit", "/EXIT"])
def test_command_exit(line):
    """Test that /exit and /quit ask to quit."""
    assert run_command(command_session(), line) is True


@pytest.mark.parametrize("line", ["/bogus", "/"])
def test_unknown_command(capsys, line):
    """Test that unknown commands point to /help."""
    assert run_command(command_session(), line) is False
    assert "Type /help for the commands." in capsys.readouterr().out


def test_command_tool_error(capsys):
    """Test that a failing tool call is reported without leaving the session."""
    session = command_session({"get_execution_status": RuntimeError("connection lost")})
    assert run_command(session, "/status") is False
    assert "/status failed: connection lost" in capsys.readouterr().out


def test_token_usage():
    """Test adding up and formatting token usage."""
    usage = TokenUsage()
    usage.add({"input_tokens": 16, "output_tokens": 0})
    usage.add({"input_tokens": 0, "output_tokens": 87})
    usage.add(None)
    assert (usage.input, usage.output) == (16, 87)
    assert str(usage) == "16 in, 87 out"
    usage.add({"input_tokens": 12300, "output_tokens": 1000})
    assert str(usage) == "12.3k in, 1.1k out"


def test_toolbar():
    """Test the toolbar text."""
    session = command_session()
    session.usage.add({"input_tokens": 1500, "output_tokens": 20})
    assert session.toolbar() == " p:m │ stdio │ tokens: 1.5k in, 20 out "


def test_short_connection():
    """Test the brief connection description shown in the toolbar."""
    assert engine.short_connection(McpAgentConfig(model="a:b", server_config="s.cfg")) == "stdio"
    assert engine.short_connection(McpAgentConfig(model="a:b", url="http://h:8000/mcp")) == (
        "h:8000"
    )


@pytest.mark.parametrize("text, expected", [
    ("/", ["/help", "/tools", "/approvals"]),
    ("/a", ["/approvals"]),
    ("/approvals ", ["reset"]),
    ("/approvals r", ["reset"]),
    ("/approvals reset ", []),
    ("/help ", []),
    ("hello", []),
    ("/x\n/", []),
])
def test_command_completer(text, expected):
    """Test completion of slash command names and arguments."""
    completer = CommandCompleter()
    completer.commands = {"help": ("show help", ()), "tools": ("list tools", ()),
                          "approvals": ("approvals", ("reset",))}
    completions = [c.text for c in completer.get_completions(Document(text), CompleteEvent())]
    assert completions == expected


@pytest.mark.anyio
async def test_stream_run_counts_tokens_and_shows_complete_messages(capsys):
    """Test that a run adds up token usage, and shows replies from models that don't stream."""
    reply = AIMessage("the reply", usage_metadata={
        "input_tokens": 10, "output_tokens": 5, "total_tokens": 15,
    })
    agent = create_agent(FakeModel(seen=[], responses=[reply]), tools=[])
    usage = TokenUsage()
    await engine.stream_run(agent, {"messages": [{"role": "user", "content": "hi"}]}, {},
                            plain_ui(), usage)
    assert "the reply" in capsys.readouterr().out
    assert (usage.input, usage.output) == (10, 5)


def test_rich_tables_show_square_brackets():
    """Test that square brackets in table and field cells aren't taken as rich markup."""
    console = Console(
        file=io.StringIO(), force_terminal=True, width=80, record=True, color_system=None
    )
    ui = plain_ui(console)
    ui.table("Commands", ["Command", "Description"], [("/sequences [module]", "[bold]x")])
    ui.fields("Status", [("Result", "[1, 2]"), ("[name]", "y")])
    text = console.export_text()
    assert "/sequences [module]" in text and "[bold]x" in text
    assert "[1, 2]" in text and "[name]" in text


def test_terminal_ui_is_an_agent_ui():
    """Test that TerminalUI provides everything the engine needs from a user interface."""
    assert isinstance(plain_ui(), AgentUI)


@pytest.mark.parametrize("answers, decision, reason", [
    (["y"], "approve", ""),
    (["a"], "always", ""),
    (["n", ""], "reject", ""),
    ([None, " not now "], "reject", "not now"),
])
def test_terminal_review(capsys, answers, decision, reason):
    """Test that TerminalUI shows the call, then asks for a decision and any reason."""
    ui, questions, answers = plain_ui(), [], iter(answers)

    async def ask(question):
        questions.append(question)
        return next(answers)

    ui.ask = ask
    description = describe_tool_call("execute_sequence", {"name": "add"})
    review = anyio.run(ui.review, description)
    assert (review.decision, review.reason) == (decision, reason)
    assert "Run sequence add - this may change the system." in capsys.readouterr().out
    assert questions[0] == "Run it? [y]es, [N]o, [a]lways allow sequence add: "


@pytest.mark.parametrize("answer, expected", [
    ("y", True), ("a", False), ("", False), (None, False),
])
def test_terminal_confirm(answer, expected):
    """Test that TerminalUI confirms only on a yes answer, with no as the default."""
    ui, questions = plain_ui(), []

    async def ask(question):
        questions.append(question)
        return answer

    ui.ask = ask
    assert anyio.run(ui.confirm, "Abort it?") is expected
    assert questions == ["Abort it? [y/N] "]


@pytest.mark.anyio
async def test_run_cancellable_uses_the_ui_cancel_source():
    """Test that work is cancelled when the UI reports a cancel request, not only on SIGINT."""
    cancel, finished = anyio.Event(), []

    class CancellingUI:
        async def wait_for_cancel(self):
            await cancel.wait()

    async def work():
        cancel.set()
        await anyio.sleep(5)
        finished.append(True)

    with anyio.fail_after(2):
        assert await run_cancellable(CancellingUI(), work) is True
    assert finished == []

    async def quick():
        finished.append(True)

    assert await run_cancellable(CancellingUI(), quick) is False
    assert finished == [True]


class FakeAdapter:
    """MCP adapter giving a read-only tool and one that needs approval, or failing to connect."""

    error: Exception | None = None

    def __init__(self, client):
        """Keep the client, as MCPAdapter does."""
        self.client = client

    async def __aenter__(self):
        """Connect, or raise the class's error."""
        if self.error is not None:
            raise self.error
        return self

    async def __aexit__(self, *exc_info):
        """Disconnect."""

    async def list_tools(self):
        """Return the server's tools."""
        def status() -> None:
            """Get the status."""

        def run() -> None:
            """Run something."""

        return [
            StructuredTool.from_function(status, metadata={
                "mcp": {"tool": {"annotations": {"read_only_hint": True}}}}),
            StructuredTool.from_function(run),
        ]


def recording_ui():
    """Make a plain user interface that records the activities and messages it is given."""
    ui = plain_ui()
    ui.activities, ui.messages = [], []
    ui.activity = ui.activities.append
    ui.info = ui.messages.append
    return ui


@pytest.fixture
def fake_startup(monkeypatch):
    """Replace the model, the MCP adapter and the prompt loop, recording the sessions run."""
    sessions = []

    async def prompt_loop(session):
        sessions.append(session)

    monkeypatch.setattr(engine, "make_llm", lambda config: FakeModel(responses=[]))
    monkeypatch.setattr(engine, "MCPAdapter", FakeAdapter)
    monkeypatch.setattr(FakeAdapter, "error", None)
    monkeypatch.setattr(engine, "prompt_loop", prompt_loop)
    return sessions


STARTUP_CONFIG = McpAgentConfig(model="a:b", url="http://h/mcp")


def test_run_session_reports_startup(fake_startup):
    """Test that the session shows startup activity, then reports the connection and model."""
    ui = recording_ui()
    anyio.run(engine.run_session, STARTUP_CONFIG, ui)

    assert ui.activities[0] == "Loading model a:b and connecting to the MCP server…"
    assert ui.activities[1:] == [None, None]
    assert ui.messages == [
        "Connected to MCP server at http://h/mcp (2 tools).", "Using model a:b.",
    ]
    [session] = fake_startup
    assert [tool.name for tool in session.tools] == ["status", "run"]
    assert (session.model, session.connection) == ("a:b", "h")
    assert session.agent is not None


def test_run_session_offers_commands_during_startup(fake_startup):
    """Test that a web client connecting while the agent starts gets the commands."""
    ui = WebUI()
    snapshots = []
    show_activity = ui.activity

    def activity(text):
        if text and not snapshots:
            snapshots.append(ui.snapshot())  # a client connecting during startup
        show_activity(text)

    ui.activity = activity
    anyio.run(engine.run_session, STARTUP_CONFIG, ui)

    [snapshot] = snapshots
    names = [command["name"] for command in snapshot["commands"]]
    assert "help" in names
    assert "exit" not in names


def test_run_session_model_error(fake_startup, monkeypatch):
    """Test that an error creating the model is raised as it is, after clearing the activity."""
    def make_llm(config):
        raise ValueError("no such model")

    monkeypatch.setattr(engine, "make_llm", make_llm)
    ui = recording_ui()
    with pytest.raises(ValueError, match="no such model"):
        anyio.run(engine.run_session, STARTUP_CONFIG, ui)
    assert ui.activities[-1] is None
    assert fake_startup == []


def test_run_session_connection_error(fake_startup, monkeypatch):
    """Test that an error connecting to the MCP server is raised as it is."""
    monkeypatch.setattr(FakeAdapter, "error", RuntimeError("Client failed to connect"))
    ui = recording_ui()
    with pytest.raises(RuntimeError, match="failed to connect"):
        anyio.run(engine.run_session, STARTUP_CONFIG, ui)
    assert ui.activities[-1] is None
    assert ui.messages == []


def test_start_in_thread():
    """Test that a function started in a thread gives its result or raises its exception."""
    assert engine.start_in_thread(lambda a, b: a + b, 1, 2).result(5) == 3
    with pytest.raises(ZeroDivisionError):
        engine.start_in_thread(lambda: 1 / 0).result(5)


def test_terminal_activity(capsys):
    """Test that activity shows a spinner in a terminal, and nothing in plain output."""
    ui = plain_ui()
    ui.activity("Starting…")
    assert ui._live is None
    ui.activity(None)
    assert capsys.readouterr().out == ""

    ui = plain_ui(Console(file=io.StringIO(), force_terminal=True, color_system=None))
    ui.activity("Starting…")
    live = ui._live
    assert live is not None and live.is_started
    # A turn started during an activity uses the same live display, and ending it stops it
    ui.start_turn()
    assert ui._live is live
    ui.end_turn()
    assert ui._live is None and not live.is_started
    ui.activity(None)
    assert ui._live is None
