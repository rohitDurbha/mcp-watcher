// Tool objects that name a zod schema beside the handler that runs them.
// Shapes copied from chrisryugj/korean-law-mcp (src/tool-registry.ts) and
// qase-tms/qase-mcp-server (src/operations-v2/composites/ci-report.ts).
import { z } from "zod";

const SearchLawSchema = z.object({
  query: z.string().describe("Law name or keyword to search for."),
});

const ReportSchema = z.object({
  project: z.string().describe("Project code, for example DEMO."),
});

export const allTools: McpTool[] = [
  {
    name: "search_law",
    description: "Search laws by name and return their identifiers.",
    schema: SearchLawSchema,
    handler: searchLaw,
  },
];

toolRegistry.register({
  name: "qase_ci_report",
  title: "Report CI results",
  description: "Report a whole CI run in one call " + "and complete it.",
  schema: ReportSchema,
  handler: async (args) => report(args),
});

const lookup = {
  name: "lookup_case",
  description: "Look up one test case by its identifier.",
  schema: z.object({ id: z.number().describe("Case identifier.") }),
  async execute(args) {
    return find(args.id);
  },
};

const UserSchema = z.object({ email: z.string() });

export const tables = [
  { name: "users", description: "Every account in the workspace.", schema: UserSchema },
];
