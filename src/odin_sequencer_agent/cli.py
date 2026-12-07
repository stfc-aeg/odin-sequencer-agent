"""cli.py - the command-line front end of the odin-sequencer MCP agent.

Runs a chat session in the terminal, with a TerminalUI.

Tim Nicholls, STFC Detector Systems Software Group.
"""

import anyio

from .config import McpAgentConfig
from .engine import run_session
from .terminal import TerminalUI


def run(config: McpAgentConfig) -> None:
    """Run an interactive chat session in the terminal until the user exits.

    :param config: agent configuration
    """
    anyio.run(run_session, config, TerminalUI(history_file=config.history_file))
