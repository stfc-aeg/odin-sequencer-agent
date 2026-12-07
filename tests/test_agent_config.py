"""Tests for configuration parsing of the odin-sequencer MCP agent."""

import textwrap
from pathlib import Path

import pytest
from odin_sequencer.mcp.config import passthrough_value

from odin_sequencer_agent.config import McpAgentConfig, parse_config

FULL_CONFIG = """\
[mcp]
url = http://example.org:8000/mcp

[model]
model = ollama:qwen3:8b
base_url = http://localhost:11434

[agent]
log_level = DEBUG

[provider.ollama]
temperature = 0.2
num_ctx = 8192
reasoning = true
stop = ["</done>"]
keep_alive = 5m

[provider.openai]
max_tokens = 1000
"""

MINIMAL = ["--model", "openai:gpt-5", "--url", "http://localhost:8000/mcp"]


@pytest.fixture
def write_config(tmp_path):
    """Return a function writing a config file and returning its path."""
    def _write_config(content):
        path = tmp_path / "agent.cfg"
        path.write_text(textwrap.dedent(content))
        return str(path)
    return _write_config


def parse_error(capsys, argv):
    """Parse configuration expecting an error, returning the error message."""
    with pytest.raises(SystemExit) as excinfo:
        parse_config(argv)
    assert excinfo.value.code == 2
    return capsys.readouterr().err


def test_command_line_options():
    """Test that options are taken from the command line, with defaults for the rest."""
    config = parse_config(MINIMAL)
    assert config == McpAgentConfig(model="openai:gpt-5", url="http://localhost:8000/mcp")
    assert (config.provider, config.model_name) == ("openai", "gpt-5")
    assert config.log_level == "WARNING"
    assert config.model_settings == {}


def test_file_options(write_config):
    """Test that all options and provider settings are taken from the config file."""
    path = write_config(FULL_CONFIG)
    config = parse_config(["--config", path])
    assert config.url == "http://example.org:8000/mcp"
    assert config.server_config is None
    assert config.model == "ollama:qwen3:8b"
    assert config.log_level == "DEBUG"
    assert config.config_file == path
    assert config.provider_settings == {
        "ollama": {
            "temperature": 0.2, "num_ctx": 8192, "reasoning": True, "stop": ["</done>"],
            "keep_alive": "5m",
        },
        "openai": {"max_tokens": 1000},
    }


def test_model_name_may_contain_colons(write_config):
    """Test that only the first colon separates the provider from the model name."""
    config = parse_config(["--config", write_config(FULL_CONFIG)])
    assert (config.provider, config.model_name) == ("ollama", "qwen3:8b")


def test_model_settings_use_matching_provider_and_base_url(write_config):
    """Test that only the settings of the model's provider are used, with the base URL."""
    config = parse_config(["--config", write_config(FULL_CONFIG)])
    assert config.model_settings == {
        **config.provider_settings["ollama"], "base_url": "http://localhost:11434",
    }

    config = parse_config(["--config", write_config(FULL_CONFIG), "--model", "openai:gpt-5"])
    assert config.model_settings == {"max_tokens": 1000, "base_url": "http://localhost:11434"}


def test_command_line_overrides_file(write_config):
    """Test that command-line options take priority over the config file."""
    path = write_config(FULL_CONFIG)
    config = parse_config(["--config", path, "--model", "openai:gpt-5", "--log-level", "ERROR"])
    assert (config.model, config.log_level) == ("openai:gpt-5", "ERROR")
    assert config.base_url == "http://localhost:11434"


def test_command_line_server_config_replaces_file_url(write_config, tmp_path):
    """Test that --server-config replaces a URL given in the file."""
    server_config = tmp_path / "server.cfg"
    server_config.touch()
    config = parse_config(
        ["--config", write_config(FULL_CONFIG), "--server-config", str(server_config)]
    )
    assert (config.url, config.server_config) == (None, str(server_config))


def test_missing_server_config_file(capsys, tmp_path):
    """Test that a server configuration file that does not exist is reported."""
    missing = str(tmp_path / "missing.cfg")
    err = parse_error(capsys, ["--model", "openai:gpt-5", "--server-config", missing])
    assert f"MCP server configuration file {missing} not found" in err


def test_command_line_url_replaces_file_server_config(write_config):
    """Test that --url replaces a server configuration given in the file."""
    path = write_config("""\
        [mcp]
        server_config = s.cfg
        [model]
        model = openai:gpt-5
        """)
    config = parse_config(["--config", path, "--url", "http://h:1/mcp"])
    assert (config.url, config.server_config) == ("http://h:1/mcp", None)


def test_missing_model(capsys):
    """Test that a missing model is reported."""
    err = parse_error(capsys, ["--url", "http://localhost:8000/mcp"])
    assert "No model given" in err


@pytest.mark.parametrize("model", ["gpt-5", "openai:", ":gpt-5"])
def test_invalid_model(capsys, model):
    """Test that a model not of the form provider:model is reported."""
    err = parse_error(capsys, ["--url", "http://localhost:8000/mcp", "--model", model])
    assert "expected the form provider:model" in err


def test_missing_connection(capsys):
    """Test that giving neither a URL nor a server configuration is reported."""
    err = parse_error(capsys, ["--model", "openai:gpt-5"])
    assert "Give either --url or --server-config" in err


def test_both_connections(capsys, write_config):
    """Test that giving both a URL and a server configuration is reported."""
    err = parse_error(capsys, MINIMAL + ["--server-config", "s.cfg"])
    assert "Give either --url or --server-config" in err

    path = write_config("""\
        [mcp]
        url = http://h:1/mcp
        server_config = s.cfg
        [model]
        model = openai:gpt-5
        """)
    err = parse_error(capsys, ["--config", path])
    assert "Give either --url or --server-config" in err


def test_unknown_section(capsys, write_config):
    """Test that an unknown section is reported, listing the passthrough sections."""
    err = parse_error(capsys, MINIMAL + ["--config", write_config("[providers.openai]\n")])
    assert "Unknown section [providers.openai]" in err
    assert "provider.<name>" in err


def test_bare_provider_section_is_unknown(capsys, write_config):
    """Test that a provider section without a name is reported as unknown."""
    err = parse_error(capsys, MINIMAL + ["--config", write_config("[provider]\nx = 1\n")])
    assert "Unknown section [provider]" in err


def test_unknown_option(capsys, write_config):
    """Test that an unknown option in a fixed section is reported."""
    err = parse_error(capsys, MINIMAL + ["--config", write_config("[model]\nmodle = x\n")])
    assert "Unknown option 'modle' in section [model]" in err


@pytest.mark.parametrize("raw, expected", [
    ("16000", 16000),
    ("0.5", 0.5),
    ("-1", -1),
    ("true", True),
    ("FALSE", False),
    ("True", True),
    ("None", None),
    ("'quoted'", "quoted"),
    ("[1, 2]", [1, 2]),
    ("{'a': 1}", {"a": 1}),
    ("global", "global"),
    ("my-gcp-project", "my-gcp-project"),
    ("http://localhost:11434", "http://localhost:11434"),
    ("yes", "yes"),
    ("  padded  ", "padded"),
    ("", ""),
])
def test_passthrough_value(raw, expected):
    """Test conversion of passthrough values to Python literals."""
    assert passthrough_value(raw) == expected


def test_example_config_file():
    """Test that the example configuration file in the repository parses."""
    path = Path(__file__).parents[1] / "config" / "agent.cfg"
    config = parse_config(["--config", str(path)])
    assert config.provider == "google_anthropic_vertex"
    assert config.model_settings["max_tokens"] == 16000


def test_history_file(write_config):
    """Test the history file option: default, file, command line, and empty to disable."""
    assert parse_config(MINIMAL).history_file == "~/.odin-sequencer-agent-history"

    path = write_config("[agent]\nhistory_file = /tmp/h\n")
    assert parse_config(MINIMAL + ["--config", path]).history_file == "/tmp/h"
    assert parse_config(MINIMAL + ["--config", path, "--history-file", "/tmp/x"]).history_file \
        == "/tmp/x"

    path = write_config("[agent]\nhistory_file =\n")
    assert parse_config(MINIMAL + ["--config", path]).history_file == ""
    assert parse_config(MINIMAL + ["--history-file", ""]).history_file == ""


def test_web_defaults():
    """Test the defaults of the interface and web options."""
    config = parse_config(MINIMAL)
    assert config.interface == "cli"
    assert (config.web_host, config.web_port, config.static_path) == ("127.0.0.1", 8090, None)
    assert config.allowed_origins == [] and config.example_prompts == []


def test_web_options_from_file(write_config, tmp_path):
    """Test the web options in the file, with example prompts one per line, keeping commas."""
    path = write_config(f"""\
        [agent]
        interface = web

        [web]
        host = 0.0.0.0
        port = 9000
        static_path = {tmp_path}
        allowed_origins = http://a.example:8888, https://b.example/
        example_prompts =
            List the sequences
            Run add with a=1, b=2
        """)
    config = parse_config(MINIMAL + ["--config", path])
    assert config.interface == "web"
    assert (config.web_host, config.web_port, config.static_path) == ("0.0.0.0", 9000,
                                                                      str(tmp_path))
    assert config.allowed_origins == ["http://a.example:8888", "https://b.example"]
    assert config.example_prompts == ["List the sequences", "Run add with a=1, b=2"]


def test_web_options_from_command_line(tmp_path):
    """Test the web options on the command line, where each prompt and origin is one item."""
    config = parse_config(MINIMAL + [
        "--interface", "web", "--web-port", "9001", "--static-path", str(tmp_path),
        "--allowed-origin", "http://a.example:8888", "--example-prompt", "Run add, slowly",
    ])
    assert config.interface == "web" and config.web_port == 9001
    assert config.allowed_origins == ["http://a.example:8888"]
    assert config.example_prompts == ["Run add, slowly"]


@pytest.mark.parametrize("args, message", [
    (["--interface", "browser"], "invalid choice: 'browser'"),
    (["--static-path", "/no/such/dir"], "Web app directory /no/such/dir not found"),
    (["--allowed-origin", "a.example:8888"], "Invalid origin 'a.example:8888'"),
    (["--allowed-origin", "http://a.example/app"], "Invalid origin 'http://a.example/app'"),
    (["--web-port", "0"], "invalid positive integer value: '0'"),
])
def test_invalid_web_options(capsys, args, message):
    """Test that invalid interface and web options are reported."""
    assert message in parse_error(capsys, MINIMAL + args)
