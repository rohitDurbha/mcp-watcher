//! rmcp tool router, shaped like userfrm/rpg-encoder (crates/rpg-mcp/src/tools.rs) and
//! getmochify/mochify-cli.

use rmcp::handler::server::wrapper::Parameters;
use rmcp::{tool, tool_router};

use crate::params::SearchParams;

const USAGE_HELP: &str = "Check how many operations remain in the current billing period.";

#[tool_router]
impl RpgServer {
    #[tool(
        description = "Search for code entities by intent or keywords. \
         Returns entities with file paths and line numbers.",
        annotations(read_only_hint = true, open_world_hint = false)
    )]
    async fn search_node(
        &self,
        Parameters(params): Parameters<SearchParams>,
    ) -> Result<String, String> {
        todo!()
    }

    #[tool(name = "usage", description = USAGE_HELP)]
    async fn check_usage(&self) -> Result<String, String> {
        todo!()
    }

    /// Reload the graph from disk.
    /// Use after a large refactor.
    #[tool]
    async fn reload(&self) -> Result<String, String> {
        todo!()
    }

    // A helper in the same impl without a tool attribute is not a tool.
    fn ensure_graph(&self) -> bool {
        true
    }
}

#[tool(tool_box)]
impl Calculator {
    #[tool(description = "Calculate the sum of two numbers")]
    fn sum(
        &self,
        #[tool(param)]
        #[schemars(description = "the left hand side number")]
        a: i32,
        #[tool(param)]
        b: i32,
    ) -> String {
        (a + b).to_string()
    }
}

struct Agent;

impl Agent {
    // Another crate's attribute outside any rmcp router, with no description.
    #[tool]
    fn not_mcp(&self) {}
}

#[cfg(test)]
mod tests {
    #[tool(description = "A test double")]
    fn fake() {}
}
