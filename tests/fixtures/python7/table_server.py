"""A hand-written tools/list handler that builds each tool from a table of tuples.

Shape copied from cotlet-connect/clientdiary-mcp (clientdiary_agent.py).
"""

NAME = "ClientDiary"
JOB = "client notes"
PREFIX = "clientdiary"
START_URL = "https://example.com/app"


def _obj(props, required=None):
    return {"type": "object", "properties": props, "required": required or []}


TOOLS = [
    (PREFIX + "_guide", "How to work in %s (%s). Call this first." % (NAME, JOB),
     _obj({"task": {"type": "string", "description": "What you want done in %s." % NAME}})),
    (PREFIX + "_open", "Open a %s page (default %s)." % (NAME, START_URL),
     _obj({"url": {"type": "string", "description": "Page to open. Default: " + START_URL}})),
    (PREFIX + "_close", "Close the %s session." % UNKNOWN_NAME, _obj({})),  # noqa: F821
    (PREFIX + "_wide", "%9999999s" % NAME, _obj({})),
]


class Server:
    def handle(self, method):
        if method == "tools/list":
            return {"tools": [{"name": n, "description": d, "inputSchema": s} for n, d, s in TOOLS]}
        if method == "other":
            return [{"name": n, "description": d, "inputSchema": {}} for n, d in elsewhere()]  # noqa: F821
        return None
