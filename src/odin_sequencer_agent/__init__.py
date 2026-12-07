"""Chat agent for odin-sequencer, using the tools of its MCP server.

An interactive command-line agent, ``odin-sequencer-agent``, built with LangChain, that operates
an odin-sequencer instance through the MCP server, asking the user to approve any tool call that
may change the system:

- ``app``: the ``odin-sequencer-agent`` entry point
- ``cli``: the command-line front end, running a chat session in the terminal
- ``engine``: the LangChain agent and chat session, independent of the user interface
- ``frontend``: the interface between the engine and a user interface (``AgentUI``)
- ``terminal``: the terminal user interface (``TerminalUI``)
- ``web``: the web interface, shared by browsers over a WebSocket (``WebUI``)
- ``session``, ``commands``, ``approvals``: session state, slash commands and tool call approvals
- ``config``: the agent's configuration options

The agent requires Python 3.11 or later. Install it with the extra for the chosen model
provider, e.g. ``odin-sequencer-agent[vertex]``. It depends on odin-sequencer's ``mcp`` extra,
whose configuration and logging modules it shares, and whose MCP server it can launch itself.
"""
