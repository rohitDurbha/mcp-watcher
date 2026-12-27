use schemars::JsonSchema;
use serde::Deserialize;

#[derive(Debug, Deserialize, JsonSchema)]
pub struct SearchParams {
    /// Free text describing what the code does.
    pub query: String,
    #[schemars(description = "Search mode, one of features, snippets or auto")]
    pub mode: Option<String>,
    pub line_nums: Option<Vec<u32>>,
}
