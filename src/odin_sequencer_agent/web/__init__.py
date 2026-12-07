"""Web interface of the odin-sequencer MCP agent, shared by browsers over a WebSocket.

- ``protocol``: the JSON messages exchanged with browsers, as pydantic models
- ``ui``: ``WebUI``, the agent's user interface for browsers
- ``server``: the Starlette web server, run in the same event loop as the agent
"""
