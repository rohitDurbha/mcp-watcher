// Tools declared with Effect AI, as in jsonresume/jsonresume.org (packages/mcp/src/jobTools.ts).
import { Schema } from "effect";
import { Tool, Toolkit } from "effect/ai";

export const JobToolkit = Toolkit.make(
  Tool.make("search_jobs", {
    description: "Search the open jobs by words, place and level.",
    parameters: Schema.Struct({ query: Schema.String }),
    success: Schema.Struct({ total: Schema.Number }),
  }),
  Tool.make(toolName(), {
    description: "A computed name is not read.",
    parameters: Schema.Struct({}),
  }),
);

export const AccountToolkit = Toolkit.make(
  Tool.make("get_account", {
    description: "Show the signed-in account and its plan.",
    success: Schema.Struct({ plan: Schema.String }),
  }),
);

// A tooltip helper also passes a key and a description, and it is not a tool.
tooltip("save_button", { description: "Save the current draft." });
