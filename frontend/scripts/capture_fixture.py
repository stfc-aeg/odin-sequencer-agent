"""Capture the events of a short session with the agent's web interface, as a test fixture.

The session uses the fake model and MCP client of the agent's tests: a prompt whose tool call is
approved, a slash command, and a prompt whose tool call is rejected with a reason. It writes the
events received by one client, from its snapshot on, and the snapshot of a client that connects
afterwards, to src/test/session.json. Run it from the root of the agent repository:

    PYTHONPATH=. python frontend/scripts/capture_fixture.py
"""

import json
from pathlib import Path

from langchain_core.messages import AIMessage

from tests.test_agent_web import call, idle, of_type, prompt, quick_tool, receive_until, web_session

OUTPUT = Path(__file__).parent.parent / "src" / "test" / "session.json"


def main():
    """Run the session and write the events."""
    responses = [
        call(quick_tool), AIMessage("The tool **worked**.\n\n| a | b |\n|---|---|\n| 1 | 2 |"),
        call(quick_tool, "c2"), AIMessage("Not run, as you asked."),
    ]
    with web_session(responses, tools=[quick_tool]) as web:
        websocket, snapshot = web.connect(wait_idle=False)
        events = [snapshot]
        events += receive_until(websocket, idle) if snapshot["status"]["busy"] else []

        prompt(websocket, "Run the quick tool")
        events += receive_until(websocket, of_type("approval_request"))
        websocket.send_json({"type": "approval_response", "id": events[-1]["id"],
                             "decision": "approve"})
        events += receive_until(websocket, idle)

        prompt(websocket, "/help")
        events += receive_until(websocket, idle)

        prompt(websocket, "Run it again")
        events += receive_until(websocket, of_type("approval_request"))
        websocket.send_json({"type": "approval_response", "id": events[-1]["id"],
                             "decision": "reject", "reason": "not now"})
        events += receive_until(websocket, idle)

        _, late_snapshot = web.connect()
    OUTPUT.write_text(json.dumps({"events": events, "snapshot": late_snapshot}, indent=1) + "\n")
    print(f"Wrote {len(events)} events to {OUTPUT}")


if __name__ == "__main__":
    main()
