"""config.py - configuration parsing for the odin-sequencer MCP agent.

Configuration options can be given on the command line and/or in an INI-style file specified with
the --config option, as described in odin_sequencer.mcp.config. Command-line options take priority
over the file, which takes priority over default values. An example file:

    [mcp]
    url = http://127.0.0.1:8000/mcp
    ; server_config = config/mcp_server.cfg

    [model]
    model = google_anthropic_vertex:claude-opus-5-5
    ; base_url = http://localhost:11434

    [agent]
    log_level = WARNING
    history_file = ~/.odin-sequencer-agent-history
    interface = cli

    [web]
    host = 127.0.0.1
    port = 8090
    ; static_path = /path/to/agent_app/dist
    example_prompts =
        List the sequences
        Run the add sequence with a=1 and b=2

    [provider.google_anthropic_vertex]
    max_tokens = 16000
    project = my-gcp-project
    location = global

The agent connects to the MCP server in one of two ways: give either [mcp] url, to connect to a
server already running with the streamable-http transport, or [mcp] server_config, to launch the
server over stdio with that server configuration file. Either option given on the command line
replaces the other in the file.

The [agent] interface option selects the user interface: "cli" for the interactive terminal,
or "web" to serve the agent to web browsers. The [web] section configures the web interface: the
host and port the agent listens on, the directory of the agent web app to serve (static_path), any
other origins whose pages may connect (allowed_origins) and example prompts offered to the user,
one per line.

The [model] model option is required and has the form provider:model, where the provider is one
supported by LangChain's init_chat_model, e.g. "openai:gpt-5" or "ollama:qwen3:8b".

Each [provider.<name>] section gives keyword arguments passed to the chat model when the model's
provider is <name>, e.g. max_tokens or project. Their keys are not checked, and their values are
converted to Python literals where possible. Credentials are read by each provider from its own
environment variables (e.g. OPENAI_API_KEY), not from this file.

Tim Nicholls, STFC Detector Systems Software Group.
"""

import os
from dataclasses import MISSING, dataclass, field, fields
from typing import Any, Dict, List, Optional, Sequence
from urllib.parse import urlparse

from odin_sequencer.mcp.config import (
    LOG_LEVELS,
    Option,
    build_arg_parser,
    parse_options,
    positive_int,
)

# File in which the prompts entered are kept between sessions, for recall
DEFAULT_HISTORY_FILE = "~/.odin-sequencer-agent-history"

#: user interfaces of the agent
INTERFACES = ("cli", "web")


@dataclass
class McpAgentConfig:
    """Resolved configuration of the MCP agent."""

    url: Optional[str] = None
    server_config: Optional[str] = None
    model: str = ""
    base_url: Optional[str] = None
    log_level: str = "WARNING"
    history_file: str = DEFAULT_HISTORY_FILE
    interface: str = "cli"
    web_host: str = "127.0.0.1"
    web_port: int = 8090
    static_path: Optional[str] = None
    allowed_origins: List[str] = field(default_factory=list)
    example_prompts: List[str] = field(default_factory=list)
    provider_settings: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    config_file: Optional[str] = None

    @property
    def provider(self) -> str:
        """Return the provider part of the model option."""
        return self.model.partition(":")[0]

    @property
    def model_name(self) -> str:
        """Return the model name part of the model option, which may itself contain colons."""
        return self.model.partition(":")[2]

    @property
    def model_settings(self) -> Dict[str, Any]:
        """Return the keyword arguments for the chat model of the configured provider."""
        settings = dict(self.provider_settings.get(self.provider, {}))
        if self.base_url:
            settings["base_url"] = self.base_url
        return settings


PROVIDER_PREFIX = "provider"

OPTIONS = (
    Option("url", "mcp", "url", "--url",
           "URL of an MCP server running with the streamable-http transport, e.g. "
           "http://127.0.0.1:8000/mcp. Give either this or --server-config"),
    Option("server_config", "mcp", "server_config", "--server-config",
           "configuration file of an MCP server for the agent to launch itself over stdio. Give "
           "either this or --url", metavar="FILE"),
    Option("model", "model", "model", "--model",
           "chat model to use, of the form provider:model, with a provider supported by "
           "LangChain's init_chat_model, e.g. 'google_anthropic_vertex:claude-opus-5-5' or "
           "'ollama:qwen3:8b'. Required"),
    Option("base_url", "model", "base_url", "--base-url",
           "base URL of the provider's API, e.g. a self-hosted model server"),
    Option("log_level", "agent", "log_level", "--log-level",
           "logging level for agent diagnostics, written to stderr", choices=LOG_LEVELS),
    Option("history_file", "agent", "history_file", "--history-file",
           "file in which prompts are kept between sessions, for recall with the up and down "
           "keys. An empty value disables the history", metavar="FILE"),
    Option("interface", "agent", "interface", "--interface",
           "user interface: the interactive terminal, or a web server for browsers",
           choices=INTERFACES),
    Option("web_host", "web", "host", "--web-host",
           "host the web interface listens on. Anyone who can reach it can approve actions on "
           "the system, so use another host than 127.0.0.1 only on a trusted network"),
    Option("web_port", "web", "port", "--web-port", "port the web interface listens on",
           positive_int),
    Option("static_path", "web", "static_path", "--static-path",
           "directory of the agent web app to serve, e.g. the extracted dist directory of an "
           "odin-sequencer-agent agent_app_build release", metavar="DIR"),
    Option("allowed_origins", "web", "allowed_origins", "--allowed-origin",
           "origin, e.g. http://host:8888, of another web app whose pages may connect to the web "
           "interface, besides the agent's own pages. Can be given more than once",
           multiple=True, metavar="ORIGIN"),
    Option("example_prompts", "web", "example_prompts", "--example-prompt",
           "example prompt offered to the user in the web interface, one per line in the file. "
           "Can be given more than once", multiple=True, split_commas=False, metavar="PROMPT"),
)

_DEFAULTS = {
    f.name: f.default for f in fields(McpAgentConfig)
    if f.default is not MISSING and f.default not in (None, "")
}


def parse_config(argv: Optional[Sequence[str]] = None) -> McpAgentConfig:
    """Parse configuration from the command line and an optional config file.

    Values are resolved, in order of priority, from the command line, the config file given with
    --config, and the defaults. Errors are reported in the usual argparse way, exiting with
    status 2.

    :param argv: command-line arguments, defaulting to sys.argv[1:]
    :return: resolved configuration
    :raises SystemExit: with status 2, if the arguments or config file are invalid, the model
                        is not given in the form provider:model, or not exactly one of the url
                        and server_config options is given, or the server_config file
                        does not exist
    """
    parser = build_arg_parser(
        OPTIONS, _DEFAULTS,
        "Chat agent for odin-sequencer, using the tools of its MCP server",
    )
    parsed = parse_options(parser, OPTIONS, argv, passthrough_prefixes=(PROVIDER_PREFIX,))
    resolved = dict(parsed.resolved)

    # The way of connecting given on the command line replaces the one in the file
    cli_url, cli_server_config = parsed.args.url, parsed.args.server_config
    if cli_url is not None and cli_server_config is None:
        resolved.pop("server_config", None)
    elif cli_server_config is not None and cli_url is None:
        resolved.pop("url", None)

    config = McpAgentConfig(
        **resolved,
        provider_settings=parsed.passthrough[PROVIDER_PREFIX],
        config_file=parsed.args.config,
    )

    if not config.model:
        parser.error("No model given: set --model or model.model in the configuration file")
    if not (config.provider and config.model_name):
        parser.error(f"Invalid model '{config.model}': expected the form provider:model")

    if (config.url is None) == (config.server_config is None):
        parser.error(
            "Give either --url or --server-config (mcp.url or mcp.server_config in the "
            "configuration file), to connect to a running MCP server or launch one"
        )
    if config.server_config is not None and not os.path.isfile(config.server_config):
        parser.error(f"MCP server configuration file {config.server_config} not found")

    if config.static_path is not None and not os.path.isdir(config.static_path):
        parser.error(f"Web app directory {config.static_path} not found")
    for origin in config.allowed_origins:
        parts = urlparse(origin)
        if parts.scheme not in ("http", "https") or not parts.netloc or parts.path not in ("", "/"):
            parser.error(f"Invalid origin '{origin}': expected e.g. http://host:8888")
    config.allowed_origins = [origin.rstrip("/") for origin in config.allowed_origins]

    return config
