// Tool records named after their role, shaped after
// vitruviansoftware/vitruvian-roborock-mcp and muni-works/vcad.
use serde_json::{json, Value};

pub struct ToolDefinition {
    pub name: String,
    pub description: String,
    pub input_schema: Value,
}

const CLEAN_TEXT: &str = "Start cleaning. With no rooms, clean everywhere.";

pub fn tools() -> Vec<ToolDefinition> {
    vec![
        ToolDefinition {
            name: "get_status".to_string(),
            description: "What the vacuum is doing now.".to_string(),
            input_schema: json!({"type": "object", "properties": {}}),
        },
        ToolDefinition {
            name: "start_clean".to_string(),
            description: CLEAN_TEXT.to_string(),
            input_schema: json!({
                "type": "object",
                "properties": {
                    "rooms": {"type": "array", "description": "Rooms to clean."}
                }
            }),
        },
    ]
}

pub fn upstream_echo_tool() -> ToolDef {
    ToolDef {
        name: "upstream_echo".into(),
        description: "Echo arguments.".into(),
        input_schema: json!({"type": "object"}),
    }
}

// A record that names a tool but carries no input schema is not a tool.
pub fn history() -> ToolDefinitionLog {
    ToolDefinitionLog {
        name: "get_status".into(),
        description: "Called at noon.".into(),
    }
}
