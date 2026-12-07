odin-sequencer-agent
====================

An interactive chat agent, ``odin-sequencer-agent``, that operates an
`odin-sequencer <https://github.com/stfc-aeg/odin-sequencer>`_ instance through the
odin-sequencer MCP server. It is built with `LangChain <https://docs.langchain.com>`_, so it can
use a chat model from any provider LangChain supports, including Claude or Gemini on Vertex AI,
OpenAI or an OpenAI-compatible server, and local models served by Ollama.

The agent asks the user to approve any tool call that may change the system. It can be used in a
terminal, or served to web browsers.

For the MCP server itself, including its configuration, the context method allowlist and the
security of its network transport, see the MCP server section of odin-sequencer's
`usage documentation <https://github.com/stfc-aeg/odin-sequencer/blob/main/docs/usage.rst>`_.

Installation
------------

The agent requires Python 3.11 or later. Install it with the extra for your model provider::

    pip install "odin-sequencer-agent[vertex]"    # Claude or Gemini on Vertex AI
    pip install "odin-sequencer-agent[openai]"    # OpenAI or an OpenAI-compatible server
    pip install "odin-sequencer-agent[ollama]"    # Ollama

Other providers supported by LangChain's ``init_chat_model`` can be used by installing their
``langchain-<provider>`` package.

The agent depends on odin-sequencer's ``mcp`` extra, so the MCP server is installed with it. Until
odin-sequencer is released with the MCP server, install it first from a checkout::

    pip install -e "../odin-sequencer[mcp]"
    pip install -e ".[vertex,dev]"

Running and configuring the agent
---------------------------------

As for the MCP server, options can be given on the command line and/or in an INI-style
configuration file specified with ``--config``, and command-line options take priority. Run
``odin-sequencer-agent --help`` for the full list of options. An annotated example is provided in
``config/agent.cfg``::

    [mcp]
    url = http://127.0.0.1:8000/mcp
    ; server_config = config/mcp_server.cfg

    [model]
    model = google_anthropic_vertex:claude-opus-5-5
    ; base_url = http://localhost:11434

    [agent]
    log_level = WARNING

    [provider.google_anthropic_vertex]
    max_tokens = 16000
    ; project = my-gcp-project
    location = global

The agent reaches the MCP server in one of two ways; give exactly one of:

``url``
    the URL of an MCP server already running with the streamable HTTP transport, e.g. started with
    ``odin-sequencer-mcp --config config/mcp_server.cfg``.

``server_config``
    an MCP server configuration file. The agent launches the server itself over stdio, using the
    same Python environment, and stops it on exit. The transport set in the server's configuration
    is ignored.

Either one given on the command line (``--url`` or ``--server-config``) replaces the other in the
file.

The ``model`` option is required and has the form ``provider:model``, e.g. ``openai:gpt-5`` or
``ollama:qwen3:8b``; the model name may itself contain colons. ``base_url`` sets the address of
the provider's API, for example a self-hosted model server.

Each ``[provider.<name>]`` section gives keyword arguments passed to the chat model when the
model's provider is ``<name>``, so settings for several providers can be kept in one file and
selected with ``--model``. Unlike the other sections, the keys of these sections are not checked.
Their values are converted to Python literals where possible (numbers, ``true`` and ``false``,
quoted strings, lists), and are otherwise used as strings.

Credentials are not set in the configuration file. Each provider reads them from its own
environment variables, e.g. ``OPENAI_API_KEY``; Vertex AI uses Google application default
credentials (``gcloud auth application-default login``).

For Claude on Vertex AI (``google_anthropic_vertex``), ``project`` and ``location`` may be left
out of the provider section. The project is then taken from the ``GOOGLE_CLOUD_PROJECT`` (or
``CLOUD_ML_PROJECT_ID``) environment variable, or else from the application default credentials,
i.e. the gcloud default project. The location is taken from the ``GOOGLE_CLOUD_REGION`` (or
``CLOUD_ML_REGION``) environment variable, but otherwise defaults to ``us-central1``, which may not
serve the model you want, so set it in the provider section or the environment. Note that the
``ANTHROPIC_VERTEX_PROJECT_ID`` and ``GOOGLE_CLOUD_LOCATION`` variables are not used.

Using the agent
---------------

Type a request at the ``>`` prompt, and type ``exit`` or press Ctrl-D to quit. The agent follows
the instructions published by the MCP server: it discovers sequences and reads their descriptions
before running them. In a terminal, replies are rendered as Markdown as they stream, a spinner
shows what the agent is doing, each tool call is shown, and progress notifications from the server
are printed while a sequence runs. A toolbar below the prompt shows the model, the connection to
the MCP server and the number of tokens used in the session.

Prompts are kept in a history file between sessions (``history_file``, by default
``~/.odin-sequencer-agent-history``) and can be recalled with the up and down keys. Press
Esc-Enter to start a new line within a prompt.

The conversation history is kept for the whole session, so later requests can refer to earlier
ones. When input or output is not a terminal, e.g. when requests are piped in, the agent reads
lines with plain input and prints plain text, so that it can be scripted.

Approving changes
~~~~~~~~~~~~~~~~~

Before calling any tool that the MCP server does not mark as read-only (``execute_sequence``,
``abort_sequence``, ``reload_sequences`` and ``call_context_method``), the agent describes the
call, e.g. the sequence to run and its parameters, and asks for approval:

``y``
    run it.

``a``
    run it, and allow it without asking for the rest of the session. This covers the specific
    sequence (with any parameters) or context method, not every sequence or method;
    ``abort_sequence`` and ``reload_sequences`` are allowed as a whole.

anything else
    reject it, with an optional reason that is passed back to the model.

The discovery and status tools run without asking. As with other clients, the context method
allowlist of the MCP server still limits which context methods can be called at all.

Cancelling
~~~~~~~~~~

Press Ctrl-C while the agent is replying, or when asked for approval, to cancel the current request
without leaving the agent; the conversation can then continue. Cancelling the agent does not stop a
sequence it started, so if a sequence is still running the agent asks whether to abort it.

Commands
~~~~~~~~

Input starting with ``/`` is a command, handled by the agent itself without the model. Press Tab to
complete command names.

``/help``
    show the commands.

``/tools``
    list the MCP server's tools, and which need approval.

``/sequences [module] [pattern]``
    list sequences, optionally in a module and/or with names matching a pattern, e.g.
    ``/sequences *add*``. A single argument containing ``*``, ``?`` or ``[`` is taken as a pattern,
    and otherwise as a module.

``/status``
    show the status of the current or most recent sequence execution.

``/abort``
    abort the running sequence, after confirmation.

``/approvals [reset]``
    show what is allowed without asking for the rest of the session, or reset it.

``/clear``
    start a new conversation, so that the agent no longer sees earlier messages. Approvals are
    kept.

``/exit``, ``/quit``
    quit the agent.

Commands that call the MCP server's tools, such as ``/abort``, call them directly: typing the
command is taken as approval.

Web interface
-------------

With ``--interface web`` (or ``interface = web`` in the ``[agent]`` section), the agent runs a web
server instead of reading from the terminal. Browsers connect to its WebSocket at ``/ws`` and
share one session: every open tab shows the same conversation, and an approval answered in one
tab is answered in all of them. Press Ctrl-C to stop the server; typing ``exit`` in a browser does
not stop the agent. The ``[web]`` section configures it::

    [web]
    host = 127.0.0.1
    port = 8090
    ; static_path = /path/to/agent_app/dist
    ; allowed_origins = http://localhost:8888
    example_prompts =
        List the sequences
        Run the add sequence with a=1 and b=2

``host``, ``port``
    where the web server listens, by default ``127.0.0.1:8090``.

``static_path``
    the directory of the agent's web app to serve at ``/``. Without it, the agent serves a short
    page explaining how to get the app.

``allowed_origins``
    origins of other web apps whose pages may connect to the WebSocket, e.g. a larger odin-react
    app embedding the agent's component. Pages served by the agent itself can always connect.

``example_prompts``
    prompts offered to the user in the web app, one per line.

The messages exchanged over the WebSocket are defined in ``odin_sequencer_agent.web.protocol``.
Their JSON Schema, from which the web app's TypeScript types are generated, is printed by::

    python -m odin_sequencer_agent.web.protocol

Security
~~~~~~~~

The web interface has no authentication: anyone who can reach it can approve actions on the
system. By default it listens on ``127.0.0.1``, so only the local machine can connect. Only set
``host`` to another address on a trusted network, such as an isolated instrument or control
network, as for the MCP server's streamable HTTP transport.

Browsers do not apply the same-origin policy to WebSockets, so the agent refuses connections from
pages of other origins, unless they are listed in ``allowed_origins``. Otherwise a page on any web
site open in the user's browser could control the agent. Clients other than browsers, which send
no ``Origin`` header, can always connect.

Development
-----------

Install with the ``dev`` extra, then run the tests, linter and type checker from the repository
root::

    pytest
    ruff check src tests
    mypy
