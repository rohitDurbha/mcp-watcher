//! Shaped like arwidcool/betterspice and raitoxlol/everett, where the Rust code declares a
//! few tools by hand and a manifest beside it lists the rest.
use serde_json::json;

const EVENT: &str = "message.created";

fn tools() -> serde_json::Value {
    json!({"tools": [
        {"name": "check_drawing", "description": "Check a drawing for errors.", "inputSchema": {"type": "object"}}
    ]})
}

fn catalog() -> serde_json::Value {
    // An event catalog entry has the same keys, but it is not a tool.
    json!({"events": [{"name": EVENT, "description": "A new message arrived.", "inputSchema": {}}]})
}
