"""app.py - entry point of the odin-sequencer MCP agent.

The configuration is parsed before the agent's dependencies are imported, so that the command-line
help and configuration errors are available without them, and missing dependencies are reported
clearly.

Tim Nicholls, STFC Detector Systems Software Group.
"""

import logging
import sys
from typing import NoReturn, Optional, Sequence

from odin_sequencer.mcp.log import setup_logging

from .config import parse_config


def exit_missing_dependencies(error: ImportError) -> NoReturn:
    """Exit, explaining that the agent's dependencies are missing.

    :param error: the error raised when importing them
    """
    sys.exit(
        f"The odin-sequencer agent's dependencies are missing: reinstall it, e.g. "
        f"pip install 'odin-sequencer-agent[vertex]': {error}"
    )


def main(argv: Optional[Sequence[str]] = None) -> None:
    """Run the odin-sequencer MCP agent.

    Configuration is parsed from the command line and an optional INI-style file given with
    --config. See odin_sequencer_agent.config for details.

    :param argv: command-line arguments, defaulting to sys.argv[1:]
    """
    config = parse_config(argv)
    setup_logging(config.log_level)

    try:
        if config.interface == "web":
            from .web.server import run
        else:
            from .cli import run
    except ImportError as error:
        exit_missing_dependencies(error)

    try:
        run(config)
    except KeyboardInterrupt:
        pass
    except Exception as error:
        logging.debug("Agent failed", exc_info=True)
        sys.exit(f"[error] {type(error).__name__}: {error}")


if __name__ == "__main__":
    main()
