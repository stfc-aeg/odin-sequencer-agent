"""Fakes shared by the tests of the odin-sequencer MCP agent and its web interface."""

from types import SimpleNamespace

from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel


class FakeClient:
    """MCP client recording direct tool calls, returning a given execution state."""

    def __init__(self, state="idle", results=None):
        """Initialise the client, reporting the given execution state.

        :param state: execution state reported by get_execution_status
        :param results: results of other tools, keyed by tool name; an exception is raised
        """
        self.state = state
        self.results = results or {}
        self.calls = []

    async def call_tool(self, name, args):
        """Record a tool call, returning a result like that of the MCP server."""
        self.calls.append((name, args))
        data = {"state": self.state, "sequence": "slow_seq"}
        if name == "abort_sequence":
            data = {"aborted": True, "message": "Sequence execution aborted"}
        data = self.results.get(name, data)
        if isinstance(data, BaseException):
            raise data
        return SimpleNamespace(structured_content=data, content=[])


class FakeModel(FakeMessagesListChatModel):
    """Fake chat model that accepts tools and records the messages it is sent."""

    seen: list = []

    def bind_tools(self, tools, **kwargs):
        """Accept tools, which are ignored."""
        return self

    def _generate(self, messages, *args, **kwargs):
        """Record the types of the messages sent, then return the next response."""
        self.seen.append([type(m).__name__ for m in messages])
        return super()._generate(messages, *args, **kwargs)
