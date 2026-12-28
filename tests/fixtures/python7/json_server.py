"""Tools kept as a JSON string that the server parses at import time.

Shape copied from benthepythondev00/feedrail-ofac-sanctions-mcp (mcp_server.py).
"""

import json

TOOL_DEFINITIONS = json.loads("[\n  {\n    \"name\": \"fetch_ofac_sanctions\",\n    \"description\": \"Normalize and deduplicate sanctions records.\",\n    \"inputSchema\": {\n      \"type\": \"object\",\n      \"properties\": {\n        \"key_field\": {\n          \"type\": \"string\",\n          \"description\": \"Field that identifies a record.\"\n        }\n      }\n    }\n  },\n  {\n    \"name\": \"export_csv_diff\",\n    \"description\": \"Diff two record snapshots by key field.\",\n    \"inputSchema\": {\"type\": \"object\", \"properties\": {}}\n  }\n]")

LISTING = json.loads(
    """{
  "tools": [
    {
      "name": "lookup_entity",
      "description": "Look up one entity by its identifier.",
      "input_schema": {"type": "object", "properties": {}}
    }
  ]
}"""
)

SETTINGS = json.loads('{"name": "settings", "description": "Not a tool list."}')
MIXED = json.loads('[{"name": "a", "description": "b", "inputSchema": {}}, {"name": "c"}]')
BROKEN = json.loads("[{not json")
