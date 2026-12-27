// A test file beside the code, loaded through #[cfg(test)] mod tools_tests.
use serde_json::json;

fn fake_tools() -> serde_json::Value {
    json!([{"name": "fake", "description": "A test double", "inputSchema": {}}])
}
