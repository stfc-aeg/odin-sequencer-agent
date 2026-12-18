"""Tests for the web interface of the odin-sequencer MCP agent.

The agent's prompt loop runs with a fake chat model, a fake MCP client and a WebUI, in the event
loop of Starlette's test client, which also runs the web application and its WebSockets.
"""

import json
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass

import anyio
import pytest
from langchain.agents import create_agent
from langchain.agents.middleware import HumanInTheLoopMiddleware
from langchain_core.messages import AIMessage
from langchain_core.tools import tool as lc_tool
from langgraph.checkpoint.memory import InMemorySaver
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from odin_sequencer_agent import app, cli, engine
from odin_sequencer_agent.config import McpAgentConfig
from odin_sequencer_agent.session import AbortNotes, ChatSession
from odin_sequencer_agent.web import protocol, server
from odin_sequencer_agent.web.server import create_app, origin_allowed
from odin_sequencer_agent.web.ui import WebUI, content_text

from .fakes import FakeClient, FakeModel


@lc_tool
async def quick_tool() -> str:
    """Return immediately."""
    return "ok"


@lc_tool
async def slow_tool() -> str:
    """Take a long time, so that the turn can be cancelled while it runs."""
    await anyio.sleep(10)
    return "done"


def call(tool, call_id="c1"):
    """Return a model response calling a tool."""
    return AIMessage("", tool_calls=[{"name": tool.name, "args": {}, "id": call_id}])


@dataclass
class Web:
    """A running web session: the test client, the chat session and open WebSockets."""

    client: TestClient
    session: ChatSession
    sockets: ExitStack

    def connect(self, wait_idle=True):
        """Connect a WebSocket, closed when the session ends, returning it and its snapshot.

        :param wait_idle: whether to wait until the agent is waiting for a prompt
        """
        websocket = self.sockets.enter_context(self.client.websocket_connect("/ws"))
        snapshot = websocket.receive_json()
        assert snapshot["type"] == "snapshot"
        if wait_idle and snapshot["status"]["busy"]:
            receive_until(websocket, idle)
        return websocket, snapshot


@contextmanager
def web_session(responses, tools=(), state="idle", free_tools=(), client=None, **app_options):
    """Run the agent's prompt loop with a WebUI, yielding a Web.

    Tools in tools need approval, and those in free_tools don't. The fake client reports the given
    execution state, unless another client is given.
    """
    ui = WebUI(example_prompts=["List the sequences"])
    model = FakeModel(seen=[], responses=responses)
    abort_notes = AbortNotes()
    middleware = [HumanInTheLoopMiddleware(
        interrupt_on={tool.name: {"allowed_decisions": ["approve", "reject"]} for tool in tools},
        interrupt_mode="per_call",
    )] if tools else []
    agent = create_agent(model, tools=[*tools, *free_tools], checkpointer=InMemorySaver(),
                         middleware=[*middleware, engine.AbortNoteMiddleware(abort_notes)])
    client = client or FakeClient(state)
    session = ChatSession(agent, client, ui, model="p:m", connection="stdio",
                          abort_notes=abort_notes)
    engine.offer_commands(ui)  # as run_session does before startup
    with TestClient(create_app(ui, **app_options)) as test_client, ExitStack() as sockets:
        future = test_client.portal.start_task_soon(engine.prompt_loop, session)
        try:
            yield Web(test_client, session, sockets)
        finally:
            future.cancel()


def receive_until(websocket, predicate, limit=100):
    """Receive events until one matches the predicate, returning all the events received."""
    events = []
    for _ in range(limit):
        events.append(websocket.receive_json())
        if predicate(events[-1]):
            return events
    raise AssertionError(f"No matching event in {events}")


def of_type(*types):
    """Return a predicate matching events of the given types."""
    return lambda event: event["type"] in types


def idle(event):
    """Return whether an event is a status saying the agent is waiting for a prompt."""
    return event["type"] == "status" and not event["busy"]


def prompt(websocket, text):
    """Send a prompt."""
    websocket.send_json({"type": "prompt", "text": text})


def sent_messages(session):
    """Return the messages of the session's conversation, as sent to the model."""
    return session.agent.get_state(session.run_config).values["messages"]


def reply_text(events):
    """Return the reply text in a list of events."""
    return "".join(e["text"] for e in events if e["type"] == "reply_delta")


def test_turn_streams_reply_and_status():
    """Test that a prompt is echoed and answered, with the status busy until the turn ends."""
    with web_session([AIMessage("hello there")]) as web:
        websocket, snapshot = web.connect()
        assert snapshot["version"] == protocol.PROTOCOL_VERSION
        assert snapshot["example_prompts"] == ["List the sequences"]
        names = [command["name"] for command in snapshot["commands"]]
        assert "help" in names
        assert "exit" not in names

        prompt(websocket, "hi")
        events = receive_until(websocket, of_type("turn_end"))
        types = [e["type"] for e in events]
        assert types.index("user_prompt") < types.index("turn_start") < types.index("reply_delta")
        assert {"type": "user_prompt", "text": "hi"} in events
        assert {"type": "status", "model": "p:m", "connection": "stdio", "input_tokens": 0,
                "output_tokens": 0, "tokens": "0 in, 0 out", "busy": True, "activity": ""} in events
        assert reply_text(events) == "hello there"
        status = receive_until(websocket, idle)
        assert status[-1]["model"] == "p:m"


def test_approval_always_then_auto_approved():
    """Test approving a tool call for the session, so that the next call isn't asked about."""
    responses = [call(quick_tool), AIMessage("first done"),
                 call(quick_tool, "c2"), AIMessage("second done")]
    with web_session(responses, tools=[quick_tool]) as web:
        websocket, _ = web.connect()
        prompt(websocket, "go")
        events = receive_until(websocket, of_type("approval_request"))
        request = events[-1]
        assert request["summary"] == "Call tool quick_tool"
        assert request["scope_label"] == "tool quick_tool"
        assert "tool_call" in [e["type"] for e in events]

        websocket.send_json(
            {"type": "approval_response", "id": request["id"], "decision": "always"}
        )
        events = receive_until(websocket, lambda e: e["type"] == "reply_delta")
        assert {"type": "resolved", "id": request["id"], "outcome": "always",
                "reason": ""} in events
        assert web.session.auto_approved == {"quick_tool": "tool quick_tool"}
        receive_until(websocket, idle)

        prompt(websocket, "again")
        events = receive_until(websocket, lambda e: e["type"] == "reply_delta")
        assert "approval_request" not in [e["type"] for e in events]
        assert any(e["type"] == "message" and e["text"].startswith("Auto-approved")
                   for e in events)
        assert reply_text(events) == "second done"


def test_rejection_with_reason():
    """Test that a rejection carries its reason to the agent and every client."""
    with web_session([call(quick_tool), AIMessage("not run")], tools=[quick_tool]) as web:
        websocket, _ = web.connect()
        prompt(websocket, "go")
        request = receive_until(websocket, of_type("approval_request"))[-1]
        websocket.send_json({"type": "approval_response", "id": request["id"],
                             "decision": "reject", "reason": "not now"})
        events = receive_until(websocket, of_type("reply_delta"))
        assert {"type": "resolved", "id": request["id"], "outcome": "reject",
                "reason": "not now"} in events
        result = next(e for e in events if e["type"] == "tool_result")
        assert result["error"] is True and "not now" in result["content"]


def test_cancel_while_tool_runs_offers_abort_and_repairs():
    """Test cancelling a running turn, aborting the sequence left running, then continuing."""
    responses = [call(slow_tool), AIMessage("after cancel")]
    with web_session(responses, tools=[slow_tool], state="running") as web:
        websocket, _ = web.connect()
        prompt(websocket, "go")
        request = receive_until(websocket, of_type("approval_request"))[-1]
        websocket.send_json(
            {"type": "approval_response", "id": request["id"], "decision": "approve"}
        )
        receive_until(websocket, of_type("resolved"))
        receive_until(websocket, of_type("turn_start"))

        websocket.send_json({"type": "cancel"})
        events = receive_until(websocket, of_type("confirm_request"))
        assert {"type": "message", "level": "warning", "text": "Cancelled."} in events
        question = events[-1]
        assert question["question"] == "Sequence 'slow_seq' is still running. Abort it?"

        websocket.send_json(
            {"type": "confirm_response", "id": question["id"], "confirmed": True}
        )
        events = receive_until(
            websocket, lambda e: e["type"] == "message" and "aborted" in e["text"]
        )
        assert {"type": "resolved", "id": question["id"], "outcome": "yes", "reason": ""} in events
        assert ("abort_sequence", {}) in web.session.client.calls
        receive_until(websocket, idle)

        prompt(websocket, "again")
        events = receive_until(websocket, of_type("turn_end"))
        assert reply_text(events) == "after cancel"


def sequence_tool_aborted_by(client):
    """Return a tool that waits like a running sequence until the client is asked to abort it."""
    @lc_tool
    async def execute_sequence() -> str:
        """Run a sequence until it is aborted."""
        with anyio.fail_after(5):
            while ("abort_sequence", {}) not in client.calls:
                await anyio.sleep(0.01)
        client.tool_returned = True
        return '{"state": "aborted"}'

    return execute_sequence


class SlowAbortClient(FakeClient):
    """Client whose abort replies only after the sequence's tool call has returned.

    The MCP server replies to abort_sequence once the sequence has stopped, which is also when a
    call waiting for the sequence returns, so the reply often comes second.
    """

    tool_returned = False

    async def call_tool(self, name, args):
        """Record the call, but reply to an abort only after the tool call has returned."""
        if name == "abort_sequence":
            self.calls.append((name, args))
            with anyio.fail_after(5):
                while not self.tool_returned:
                    await anyio.sleep(0.01)
            # Time for the result to pass back through the agent's middleware
            await anyio.sleep(0.2)
            self.calls.pop()
        return await super().call_tool(name, args)


@pytest.mark.parametrize("client_class", [
    pytest.param(FakeClient, id="quick-reply"),
    pytest.param(SlowAbortClient, id="reply-after-result"),
])
@pytest.mark.parametrize("request_abort", [
    pytest.param({"type": "abort_sequence"}, id="message"),
    pytest.param({"type": "prompt", "text": "/abort"}, id="typed"),
])
def test_abort_during_turn_leaves_turn_running(request_abort, client_class):
    """Test that an abort during a turn aborts the sequence without confirmation or cancelling.

    The turn carries on, so that the agent gets the sequence's outcome and reports it, told that
    the user asked, however the abort's reply and the tool's result are ordered.
    """
    client = client_class("running")
    tool = sequence_tool_aborted_by(client)
    with web_session([call(tool), AIMessage("It was aborted.")], free_tools=[tool],
                     client=client) as web:
        websocket, _ = web.connect()
        prompt(websocket, "run it")
        receive_until(websocket, of_type("tool_call"))

        websocket.send_json(request_abort)
        events = receive_until(websocket, of_type("turn_end"))
        messages = [e["text"] for e in events if e["type"] == "message"]
        # A slow reply may come after the fake model's instant reply has ended the turn
        expected = ["Aborting the sequence…", "Sequence execution aborted"]
        assert messages == (expected if client_class is FakeClient else expected[:1])
        # The agent is told that the user asked, with the result of the call that was waiting
        result = next(e for e in events if e["type"] == "tool_result")
        assert result["content"] == (
            '{"state": "aborted"}\n\nNote from the agent\'s interface: during your reply, the '
            "user asked to abort the running sequence, using the agent's interface rather than "
            "asking you."
        )
        assert sent_messages(web.session)[2].content == result["content"]
        assert not web.session.abort_notes.notes
        assert reply_text(events) == "It was aborted."
        # Not shown as a prompt, which would split the reply, and nothing confirmed or cancelled
        assert not [e for e in events if e["type"] in ("user_prompt", "confirm_request")]
        assert client.calls == [("abort_sequence", {})]


def test_failed_abort_during_turn_is_shown_and_turn_continues():
    """Test that an abort that fails is shown as an error, without ending the turn."""
    client = FakeClient("running", results={"abort_sequence": RuntimeError("no sequencer")})
    tool = sequence_tool_aborted_by(client)
    with web_session([call(tool), AIMessage("Finished.")], free_tools=[tool],
                     client=client) as web:
        websocket, _ = web.connect()
        prompt(websocket, "run it")
        receive_until(websocket, of_type("tool_call"))
        websocket.send_json({"type": "abort_sequence"})
        events = receive_until(websocket, of_type("turn_end"))
        assert {"type": "message", "level": "error",
                "text": "Failed to abort the sequence: no sequencer"} in events
        # Not aborted by the user, so no note
        assert {"type": "tool_result", "content": '{"state": "aborted"}', "error": False} in events
        assert reply_text(events) == "Finished."


def test_abort_when_idle_asks_first_and_is_refused_during_a_command():
    """Test that an abort request outside a turn runs /abort, which asks for confirmation.

    While that command waits for the answer, another abort request is refused.
    """
    with web_session([]) as web:
        websocket, _ = web.connect()
        websocket.send_json({"type": "abort_sequence"})
        events = receive_until(websocket, of_type("confirm_request"))
        assert "user_prompt" not in [e["type"] for e in events]
        request = events[-1]
        assert request["question"] == "Abort the running sequence?"

        websocket.send_json({"type": "abort_sequence"})
        assert receive_until(websocket, of_type("message"))[-1] == {
            "type": "message", "level": "error",
            "text": "The agent is busy: wait for it to finish, or press Stop.",
        }

        websocket.send_json({"type": "confirm_response", "id": request["id"], "confirmed": True})
        events = receive_until(websocket, idle)
        assert [e["title"] for e in events if e["type"] == "fields"] == ["Execution status"]
        assert web.session.client.calls == [
            ("abort_sequence", {}), ("get_execution_status", {"wait_s": 0}),
        ]


def test_abort_between_turns_is_told_to_the_agent_with_the_next_prompt():
    """Test that the agent is told of a sequence the user aborted between turns.

    The note goes ahead of the next prompt in the message sent to the model, and the transcript
    shows the prompt as typed.
    """
    with web_session([AIMessage("You aborted it.")], state="aborted") as web:
        websocket, _ = web.connect()
        prompt(websocket, "/abort")
        request = receive_until(websocket, of_type("confirm_request"))[-1]
        websocket.send_json({"type": "confirm_response", "id": request["id"], "confirmed": True})
        receive_until(websocket, idle)

        prompt(websocket, "What happened to that run?")
        events = receive_until(websocket, of_type("turn_end"))
        assert {"type": "user_prompt", "text": "What happened to that run?"} in events
        assert sent_messages(web.session)[0].content == (
            "Note from the agent's interface: between your replies, the user aborted sequence "
            "'slow_seq' using the agent's interface, and its state is now aborted.\n\n"
            "What happened to that run?"
        )
        assert not web.session.abort_notes.notes


def test_cancel_during_approval():
    """Test that cancelling while an approval is pending resolves it as cancelled."""
    with web_session([call(quick_tool), AIMessage("later")], tools=[quick_tool]) as web:
        websocket, _ = web.connect()
        prompt(websocket, "go")
        request = receive_until(websocket, of_type("approval_request"))[-1]
        websocket.send_json({"type": "cancel"})
        events = receive_until(websocket, idle)
        assert {"type": "resolved", "id": request["id"], "outcome": "cancelled",
                "reason": ""} in events
        assert {"type": "message", "level": "warning", "text": "Cancelled."} in events
        assert "confirm_request" not in [e["type"] for e in events]

        # A late answer is refused
        websocket.send_json(
            {"type": "approval_response", "id": request["id"], "decision": "approve"}
        )
        error = receive_until(websocket, of_type("message"))[-1]
        assert error == {"type": "message", "level": "error",
                         "text": "That question has already been answered."}


def test_late_tab_gets_transcript_and_can_answer():
    """Test that a tab connecting later sees the conversation, and its answer reaches all tabs."""
    responses = [AIMessage("first reply"), call(quick_tool), AIMessage("done")]
    with web_session(responses, tools=[quick_tool]) as web:
        first, _ = web.connect()
        prompt(first, "hello")
        receive_until(first, of_type("turn_end"))
        receive_until(first, idle)
        prompt(first, "go")
        request = receive_until(first, of_type("approval_request"))[-1]

        second, snapshot = web.connect(wait_idle=False)
        transcript = snapshot["transcript"]
        assert {"type": "user_prompt", "text": "hello"} in transcript
        # Reply parts are combined in the transcript
        assert {"type": "reply_delta", "text": "first reply"} in transcript
        assert transcript[-1] == request
        assert snapshot["status"]["busy"] is True

        # A prompt while the agent is busy is refused, to the sender only
        prompt(second, "interrupting")
        assert second.receive_json() == {
            "type": "message", "level": "error",
            "text": "The agent is busy: wait for it to finish, or press Stop.",
        }

        second.send_json({"type": "approval_response", "id": request["id"], "decision": "approve"})
        resolved = {"type": "resolved", "id": request["id"], "outcome": "approve", "reason": ""}
        assert resolved in receive_until(first, of_type("resolved"))
        assert resolved in receive_until(second, of_type("resolved"))
        assert reply_text(receive_until(second, of_type("turn_end"))) == "done"


def test_new_conversation_clears_transcript():
    """Test that starting a new conversation clears the transcript and the agent's history."""
    with web_session([AIMessage("old reply")]) as web:
        websocket, _ = web.connect()
        prompt(websocket, "hello")
        receive_until(websocket, idle)
        thread_id = web.session.thread_id

        websocket.send_json({"type": "new_conversation"})
        events = receive_until(websocket, idle)
        assert events[0] == {"type": "cleared"}
        assert web.session.thread_id != thread_id

        _, snapshot = web.connect()
        assert "old reply" not in json.dumps(snapshot["transcript"])
        assert all(e["type"] != "user_prompt" for e in snapshot["transcript"])


def test_reset_approvals_and_refused_prompts():
    """Test resetting approvals, and refusing exit prompts and invalid messages."""
    with web_session([]) as web:
        websocket, _ = web.connect()
        web.session.auto_approved["execute_sequence:add"] = "sequence add"
        websocket.send_json({"type": "reset_approvals"})
        receive_until(websocket, lambda e: e["type"] == "message" and "Cleared" in e["text"])
        assert web.session.auto_approved == {}
        receive_until(websocket, idle)

        prompt(websocket, "exit")
        assert "keeps running" in websocket.receive_json()["text"]
        websocket.send_json({"type": "bogus"})
        assert websocket.receive_json()["text"].startswith("Invalid message")
        websocket.send_text("not json")
        assert websocket.receive_json()["text"].startswith("Invalid message")


def test_help_leaves_out_exit():
    """Test that /help in the web interface doesn't offer /exit, which clients can't use."""
    with web_session([]) as web:
        websocket, _ = web.connect()
        prompt(websocket, "/help")
        table = receive_until(websocket, of_type("table"))[-1]
        usages = [row[0] for row in table["rows"]]
        assert "/help" in usages
        assert "/exit" not in usages


def test_activity_shown_in_status():
    """Test that the activity outside turns, at first starting, is sent in the status."""
    ui = WebUI()
    with TestClient(create_app(ui)) as client, client.websocket_connect("/ws") as websocket:
        assert websocket.receive_json()["status"]["activity"] == "Starting…"
        client.portal.call(ui.activity, "Loading model…")
        status = websocket.receive_json()
        assert status["type"] == "status"
        assert status["activity"] == "Loading model…"
        assert status["busy"]
        assert ui.snapshot()["status"]["activity"] == "Loading model…"
        client.portal.call(ui.activity, None)
        assert websocket.receive_json()["activity"] == ""


def test_transcript_combines_progress_and_is_bounded():
    """Test that consecutive progress events keep only the latest, within the size limit."""
    ui = WebUI(transcript_size=3)
    ui.info("one")
    anyio.run(ui.report_progress, 1, 10, "a")
    anyio.run(ui.report_progress, 2, 10, "b")
    assert ui.snapshot()["transcript"][-1] == {
        "type": "progress", "progress": 2.0, "total": 10.0, "message": "b",
    }
    for text in ("two", "three", "four"):
        ui.info(text)
    assert [e["text"] for e in ui.snapshot()["transcript"]] == ["two", "three", "four"]


@pytest.mark.parametrize("origin, allowed", [
    (None, True),
    ("http://testserver", True),
    ("http://allowed.example:8888", True),
    ("http://allowed.example:8888/", True),
    ("http://evil.example", False),
    ("null", False),
])
def test_origin_allowed(origin, allowed):
    """Test which origins may connect: the server's own, and those configured."""
    assert origin_allowed(origin, "testserver", ["http://allowed.example:8888"]) is allowed


def test_websocket_from_other_origin_refused():
    """Test that a page from another origin cannot connect, unless its origin is allowed."""
    app = create_app(WebUI(), allowed_origins=["http://allowed.example:8888/"])
    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect) as refused:
            client.websocket_connect("/ws", headers={"origin": "http://evil.example"}).__enter__()
        assert refused.value.code == server.POLICY_VIOLATION

        for origin in ("http://allowed.example:8888", "http://testserver"):
            with client.websocket_connect("/ws", headers={"origin": origin}) as websocket:
                assert websocket.receive_json()["type"] == "snapshot"


def test_static_app_served(tmp_path):
    """Test that the agent's web app is served from static_path, or a page says how to get it."""
    (tmp_path / "index.html").write_text("<h1>agent app</h1>")
    with TestClient(create_app(WebUI(), static_path=str(tmp_path))) as client:
        assert client.get("/").text == "<h1>agent app</h1>"
    with TestClient(create_app(WebUI())) as client:
        page = client.get("/")
        assert page.status_code == 200 and "static_path" in page.text


@pytest.mark.parametrize("failure", [None, RuntimeError("cannot connect")])
def test_serve_stops_when_agent_ends(monkeypatch, capsys, failure):
    """Test that the server stops when the agent ends, raising any error that ended it."""
    async def fake_session(config, ui):
        if failure is not None:
            raise failure

    monkeypatch.setattr(server, "run_session", fake_session)
    config = McpAgentConfig(model="a:b", url="http://h/mcp", interface="web", web_port=0)
    if failure is None:
        server.run(config)
    else:
        with pytest.raises(RuntimeError, match="cannot connect"):
            server.run(config)
    assert "Serving the agent at http://127.0.0.1:0/" in capsys.readouterr().out


def test_protocol_schema(capsys):
    """Test that the protocol's JSON Schema defines every message, with the type required."""
    protocol.main()
    schema = json.loads(capsys.readouterr().out)
    assert schema["version"] == protocol.PROTOCOL_VERSION
    definitions = schema["$defs"]
    assert {"Snapshot", "ApprovalRequest", "PromptMessage", "ApprovalResponse"} <= set(definitions)
    assert all("type" in definition["required"] for name, definition in definitions.items()
               if name != "CommandInfo")


@pytest.mark.parametrize("args, chosen", [([], "cli"), (["--interface", "web"], "web")])
def test_main_runs_chosen_interface(monkeypatch, args, chosen):
    """Test that the agent runs the terminal or web interface, as configured."""
    ran = []
    monkeypatch.setattr(app, "setup_logging", lambda level: None)
    monkeypatch.setattr(cli, "run", lambda config: ran.append("cli"))
    monkeypatch.setattr(server, "run", lambda config: ran.append("web"))
    app.main(["--model", "a:b", "--url", "http://h/mcp"] + args)
    assert ran == [chosen]


@pytest.mark.parametrize("content, text", [
    ("plain", "plain"),
    ([{"type": "text", "text": '{"state": "idle"}'}, "more"], '{"state": "idle"}\nmore'),
    ([{"type": "image", "url": "x"}], "{'type': 'image', 'url': 'x'}"),
    (42, "42"),
])
def test_content_text(content, text):
    """Test that tool result content blocks are shown as their text."""
    assert content_text(content) == text


def test_long_tool_result_truncated():
    """Test that long tool results are truncated."""
    ui = WebUI()
    ui.tool_result("x" * 5000, error=False)
    result = ui.snapshot()["transcript"][-1]
    assert len(result["content"]) == 4001 and result["content"].endswith("…")
