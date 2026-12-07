"""approvals.py - describing tool calls for approval, and interpreting the user's answers.

Tool calls that may change the system are shown to the user for approval in plain language, e.g.
"Run sequence add" with its parameters, rather than as raw tool arguments.

The user can also allow a call for the rest of the session. That approval has a scope: a specific
sequence or context method, so that approving one sequence doesn't allow every other sequence to
run without asking. Other tools are approved as a whole.

Which tools need approval at all is decided from the MCP tool annotations: see needs_approval.

Tim Nicholls, STFC Detector Systems Software Group.
"""

from dataclasses import dataclass, field
from typing import Any, Literal

from langchain_core.tools import BaseTool

Approval = Literal["approve", "reject", "always"]

# Maximum length of the arguments shown by format_call
MAX_ARGS_LENGTH = 200


@dataclass(frozen=True)
class ToolCallDescription:
    """Plain-language description of a tool call, and the scope of an approval for it."""

    #: what the call does, e.g. "Run sequence add"
    summary: str
    #: details of the call, as (name, value) pairs, e.g. the parameters of a sequence
    details: list[tuple[str, str]] = field(default_factory=list)
    #: identifies what an "always allow" approval covers, e.g. "execute_sequence:add"
    scope: str = ""
    #: describes what an "always allow" approval covers, e.g. "sequence add"
    scope_label: str = ""

    def one_line(self) -> str:
        """Return the description on one line, e.g. "Run sequence add (a=1, b=2)"."""
        if not self.details:
            return self.summary
        return f"{self.summary} ({', '.join(f'{name}={value}' for name, value in self.details)})"


def format_value(value: Any) -> str:
    """Format an argument value for display: strings unquoted, other values as Python literals.

    :param value: the value
    :return: the formatted value
    """
    return value if isinstance(value, str) else repr(value)


def format_call(name: str, args: dict[str, Any], max_length: int = MAX_ARGS_LENGTH) -> str:
    """Format a tool call compactly, e.g. "execute_sequence(name='add', params={'a': 1})".

    :param name: name of the tool
    :param args: arguments of the call
    :param max_length: maximum length of the arguments, beyond which they are truncated
    :return: the formatted call
    """
    formatted = ", ".join(f"{key}={value!r}" for key, value in args.items())
    if len(formatted) > max_length:
        formatted = formatted[: max_length - 1] + "…"
    return f"{name}({formatted})"


def describe_tool_call(name: str, args: dict[str, Any]) -> ToolCallDescription:
    """Describe a tool call of the odin-sequencer MCP server in plain language.

    Arguments that only control how the call is made, such as how long to wait for a sequence to
    complete, are left out.

    :param name: name of the tool
    :param args: arguments of the call
    :return: the description
    """
    if name == "execute_sequence":
        sequence = str(args.get("name", "?"))
        params = args.get("params") or {}
        details = [(key, format_value(value)) for key, value in params.items()]
        if not details:
            details = [("parameters", "defaults")]
        return ToolCallDescription(
            f"Run sequence {sequence}", details,
            scope=f"{name}:{sequence}", scope_label=f"sequence {sequence}",
        )

    if name == "call_context_method":
        method = f"{args.get('context', '?')}.{args.get('method', '?')}"
        arguments = [repr(value) for value in args.get("args") or []]
        arguments += [f"{key}={value!r}" for key, value in (args.get("kwargs") or {}).items()]
        return ToolCallDescription(
            f"Call {method}({', '.join(arguments)})",
            scope=f"{name}:{method}", scope_label=f"context method {method}",
        )

    if name == "abort_sequence":
        return ToolCallDescription(
            "Abort the running sequence", scope=name, scope_label="aborting sequences"
        )

    if name == "reload_sequences":
        return ToolCallDescription(
            "Reload the sequence modules", scope=name, scope_label="reloading sequences"
        )

    return ToolCallDescription(
        f"Call tool {name}", [(key, format_value(value)) for key, value in args.items()],
        scope=name, scope_label=f"tool {name}",
    )


def parse_approval(answer: str | None) -> Approval:
    """Interpret the user's answer to an approval request.

    :param answer: the answer, or None at the end of input
    :return: "approve" for y or yes, "always" for a or always, otherwise "reject"
    """
    answer = (answer or "").strip().lower()
    if answer in {"y", "yes"}:
        return "approve"
    if answer in {"a", "always"}:
        return "always"
    return "reject"


def needs_approval(tool: BaseTool) -> bool:
    """Return whether a tool may change the system, so it needs approval before it runs.

    Uses the MCP tool annotations: a tool is assumed to change the system unless the server
    marks it read-only, which is the default given by the MCP specification.

    :param tool: the tool
    :return: True if the tool needs approval
    """
    annotations = (tool.metadata or {}).get("mcp", {}).get("tool", {}).get("annotations") or {}
    return not annotations.get("read_only_hint", False)
