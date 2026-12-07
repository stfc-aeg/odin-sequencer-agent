"""server.py - web server for the odin-sequencer MCP agent's browser interface.

The agent and a Starlette web application run in the same event loop. Browsers connect to the
WebSocket at /ws, through which they share the agent's session (see ui.py and protocol.py). The
agent's web app, released as agent_app_build with odin-sequencer-agent, is served from the
directory given by static_path; without one, a short page explains how to get it.

The WebSocket has no authentication: anyone who can reach it can approve actions on the system,
so the server listens on 127.0.0.1 unless configured otherwise. Browsers don't apply the same-origin
policy to WebSockets, so connections from pages of other origins are refused, unless the origin is
listed in allowed_origins, e.g. that of a larger odin-react app embedding the agent component.
Otherwise, a page on any web site open in the user's browser could control the agent.

Tim Nicholls, STFC Detector Systems Software Group.
"""

import json
import logging
from typing import Iterable, Optional, Sequence
from urllib.parse import urlparse

import anyio
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse
from starlette.routing import BaseRoute, Mount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocket, WebSocketDisconnect

from ..config import McpAgentConfig
from ..engine import run_session
from .ui import Connection, WebUI

logger = logging.getLogger(__name__)

#: WebSocket close code for a connection refused by policy, e.g. from another origin
POLICY_VIOLATION = 1008

NO_APP_PAGE = """<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>odin-sequencer agent</title></head>
<body style="font-family: sans-serif; max-width: 40em; margin: 2em auto;">
<h1>odin-sequencer agent</h1>
<p>The agent is running, but no web app is configured for it to serve.</p>
<p>Download <code>agent_app_build.tgz</code> from a release of
<a href="https://github.com/stfc-aeg/odin-sequencer-agent/releases">odin-sequencer-agent</a>,
extract it, and set <code>static_path</code> in the <code>[web]</code> section of the agent's
configuration (or <code>--static-path</code>) to the extracted <code>dist</code> directory.</p>
<p>Web apps can also connect to the agent's WebSocket at <code>/ws</code>.</p>
</body>
</html>
"""


def origin_allowed(origin: Optional[str], host: Optional[str], allowed: Iterable[str]) -> bool:
    """Return whether a WebSocket connection from the given origin is allowed.

    Connections without an Origin header come from clients other than browsers, e.g. scripts,
    which are not subject to the attack the check prevents.

    :param origin: the Origin header of the request, if any
    :param host: the Host header of the request, i.e. the server's host and port as the client
                 sees it
    :param allowed: other origins allowed to connect, e.g. "http://host:8888"
    :return: True if the origin is the server's own, or one of the allowed origins
    """
    if origin is None:
        return True
    if host is not None and urlparse(origin).netloc == host:
        return True
    return origin.rstrip("/") in allowed


async def no_app(request: Request) -> HTMLResponse:
    """Return a page explaining how to configure the agent's web app."""
    return HTMLResponse(NO_APP_PAGE)


def create_app(
    ui: WebUI, static_path: Optional[str] = None, allowed_origins: Sequence[str] = ()
) -> Starlette:
    """Create the web application for the agent's browser interface.

    :param ui: the user interface shared by all connected browsers
    :param static_path: directory of the agent's web app to serve, if any
    :param allowed_origins: other origins whose pages may connect to the WebSocket
    :return: the web application
    """
    allowed = [origin.rstrip("/") for origin in allowed_origins]

    async def websocket_endpoint(websocket: WebSocket) -> None:
        """Share the agent's session with a connected browser."""
        origin = websocket.headers.get("origin")
        if not origin_allowed(origin, websocket.headers.get("host"), allowed):
            logger.warning("Refused WebSocket connection from origin %s", origin)
            await websocket.close(code=POLICY_VIOLATION)
            return

        await websocket.accept()
        connection = ui.connect()
        try:
            async with anyio.create_task_group() as task_group:
                task_group.start_soon(send_events, websocket, connection)
                await receive_messages(websocket, connection, ui)
                task_group.cancel_scope.cancel()
        finally:
            ui.disconnect(connection)

    routes: list[BaseRoute] = [WebSocketRoute("/ws", websocket_endpoint)]
    if static_path:
        routes.append(Mount("/", app=StaticFiles(directory=static_path, html=True)))
    else:
        routes.append(Route("/", no_app))
    return Starlette(routes=routes)


async def send_events(websocket: WebSocket, connection: Connection) -> None:
    """Send the events queued for a client to its WebSocket."""
    async for event in connection.receive:
        await websocket.send_json(event)


async def receive_messages(websocket: WebSocket, connection: Connection, ui: WebUI) -> None:
    """Pass messages from a client's WebSocket to the user interface until it disconnects."""
    try:
        while True:
            text = await websocket.receive_text()
            try:
                data = json.loads(text)
            except json.JSONDecodeError:
                ui.handle(connection, None)
                continue
            ui.handle(connection, data)
    except WebSocketDisconnect:
        pass


async def serve(config: McpAgentConfig) -> None:
    """Run the agent with its web interface until the server is stopped, e.g. with Ctrl-C.

    :param config: agent configuration
    :raises Exception: any error that stopped the agent, e.g. failing to connect to the server
    """
    ui = WebUI(example_prompts=config.example_prompts)
    app = create_app(ui, config.static_path, config.allowed_origins)
    server = uvicorn.Server(uvicorn.Config(
        app, host=config.web_host, port=config.web_port, log_config=None,
        log_level=config.log_level.lower(), lifespan="off",
    ))
    errors: list[Exception] = []

    async def run_agent() -> None:
        """Run the agent's session, stopping the server if it ends with an error."""
        try:
            await run_session(config, ui)
        except Exception as error:
            logger.debug("Agent failed", exc_info=True)
            errors.append(error)
        server.should_exit = True

    async def start_agent_when_listening() -> None:
        """Start the agent once the server is listening, so that browsers can connect at once.

        The agent's startup includes slow, blocking steps, which would otherwise delay the server.
        """
        while not server.started:
            if server.should_exit:
                return
            await anyio.sleep(0.05)
        print(
            f"Serving the agent at http://{config.web_host}:{config.web_port}/ (Ctrl-C to stop)",
            flush=True,
        )
        await run_agent()

    async with anyio.create_task_group() as task_group:
        task_group.start_soon(start_agent_when_listening)
        await server.serve()
        task_group.cancel_scope.cancel()

    if errors:
        raise errors[0]


def run(config: McpAgentConfig) -> None:
    """Run the agent with its web interface.

    :param config: agent configuration
    """
    anyio.run(serve, config)
