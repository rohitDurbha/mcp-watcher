package mcpserver

// Hand-written servers that answer tools/list themselves, shaped after
// abahmed/kwatch, suhui-organization/ratchet, prest/prest,
// whisper-sec/whisper-cli and ltaoo/wx_channels_download.

import "github.com/modelcontextprotocol/go-sdk/mcp"

type tool struct {
	Name        string         `json:"name"`
	Description string         `json:"description"`
	InputSchema map[string]any `json:"inputSchema"`
}

const (
	nameList  = "list_incidents"
	queryTool = "graph_query"
)

func schema(props map[string]any, required ...string) map[string]any {
	return map[string]any{"type": "object", "properties": props, "required": required}
}

func tools() []tool {
	return []tool{
		{Name: nameList,
			Description: "List incidents, " +
				"newest first.",
			InputSchema: schema(map[string]any{})},
		{
			Name:        "ratchet_scan",
			Description: "List the MCP servers configured on this machine.",
			InputSchema: map[string]any{"type": "object", "properties": map[string]any{
				"home": map[string]any{"type": "string", "description": "Directory to scan"},
			}},
		},
	}
}

func more(tools []tool, name string) []tool {
	tools = append(tools, tool{Name: "list_schemas", Description: "List readable schemas.", InputSchema: schema(nil)})
	// A name known only at run time is left out.
	return append(tools, tool{Name: name, Description: "Dynamic.", InputSchema: schema(nil)})
}

var sdkTools = []*mcp.Tool{{Name: "echo", Description: "Echo the input back."}}

// Records that are not tools.
type toolbox struct {
	Name        string
	Description string
}

type resource struct {
	Name        string
	Description string
	InputSchema map[string]any
}

var boxes = []toolbox{{Name: "red", Description: "A red box."}}
var docs = []resource{{Name: "docs", Description: "The docs.", InputSchema: nil}}

func mapTools() []map[string]any {
	return []map[string]any{
		{
			"name": queryTool,
			"description": "Execute a Cypher query against the graph. " +
				"Returns rows keyed by column.",
			"inputSchema": map[string]any{
				"type": "object",
				"properties": map[string]any{
					"cypher": map[string]any{"type": "string", "description": "the Cypher statement"},
					"params": map[string]interface{}{"type": "object", "description": "bound parameters"},
				},
			},
		},
	}
}

func anyTools() []any {
	return []any{
		map[string]any{
			"name":        "deploy_worker",
			"description": "Deploy the query worker and return its address.",
			"inputSchema": map[string]any{"type": "object"},
		},
		// An event has no input schema, so it is not a tool.
		map[string]any{"name": "tool_called", "description": "Sent after a call."},
	}
}
