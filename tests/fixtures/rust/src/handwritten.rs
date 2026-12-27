//! A hand-written tools/list answer, shaped like erratumxyz/laymark (src/mcp.rs),
//! lifan-builds/agent-autofill and leakferrethq/leakferret.

use serde_json::{json, Value};

const SOURCES_HELP: &str = "List bounded configured source metadata.";

fn tools() -> Value {
    let layout_out = "Each variable has a slot, an offset and a width.";
    let budget = "Analysis budget in milliseconds, 1 to 10000.";
    json!([
        {
            "name": "storage_layout",
            "title": "Storage layout from bytecode",
            "description": format!("Recover the storage layout of an EVM contract. {layout_out}"),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "bytecode": {"type": "string", "description": "Runtime bytecode as hex."},
                    "budget_ms": {"type": "integer", "description": budget}
                },
                "required": ["bytecode"]
            }
        },
        {
            "name": "list_sources",
            "description": SOURCES_HELP,
            "input_schema": {"type": "object", "properties": {}}
        },
        {
            "name": "partial",
            "description": format!("Reads {} rows", limit()),
            "inputSchema": {"type": "object"}
        }
    ])
}

fn settings() -> Value {
    // An object with a name and a description but no input schema is not a tool.
    json!({"name": "theme", "description": "Color theme"})
}

fn methods() -> Vec<Tool> {
    vec![Tool {
        name: "scan_repository",
        description: "Walks a directory tree and returns candidate secrets.",
        input_schema: Value::Null,
    }]
}

fn errors() -> Error {
    Error::Tool { tool: "x".to_owned(), code: "tool_error".into() }
}

fn direct() -> Tool {
    Tool { name: "direct", description: String::from("Built outside any macro."), input_schema: None }
}

fn optional() -> Tool {
    // Shaped like tuananh/hyper-mcp, where the description is optional.
    Tool { name: "get_time".into(), description: Some("Returns the current time.".into()), input_schema: schema() }
}
