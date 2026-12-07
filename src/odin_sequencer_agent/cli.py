"""cli.py - the command-line front end of the odin-sequencer MCP agent.

Runs a chat session in the terminal, with a TerminalUI.

Tim Nicholls, STFC Detector Systems Software Group.
"""

import anyio

from .app import exit_missing_dependencies
from .config import McpAgentConfig
from .terminal import TerminalUI


def run(config: McpAgentConfig) -> None:
    """Run an interactive chat session in the terminal until the user exits.

    :param config: agent configuration
    """
    ui = TerminalUI(history_file=config.history_file)
    # Importing the engine, with LangChain and the MCP client, takes a second or two, so a spinner
    # is shown first
    ui.activity("Starting…")
    try:
        try:
            from .engine import run_session
        except ImportError as error:
            exit_missing_dependencies(error)
        anyio.run(run_session, config, ui)
    finally:
        ui.activity(None)
