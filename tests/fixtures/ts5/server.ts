// The tools follow @modelcontextprotocol/server-memory and @apparelhub/mcp-server on npm.
import * as schemas from "./schemas.js";
import { SearchFilters, readerPostInput } from "./schemas.js";

const WORKSPACE = z.string().describe("Workspace to act on");
const EntityTypes = z.array(z.string()).optional().describe("Entity types to keep");
const Task = z.object({ title: z.string().describe("Title of the task") });
const limit = z.number().describe("Most rows to return");
const DeleteSchema = z.object({ id: z.string().describe("Entry to delete") });
const loop = z.object({ next: loop });

server.registerTool("read_graph", {
  description: "Reads the graph.",
  inputSchema: z.object({ entityTypes: EntityTypes, workspace: WORKSPACE.optional(), limit }),
}, handler);

server.registerTool("add_tasks", {
  description: "Adds tasks.",
  inputSchema: { tasks: z.array(Task).min(1).describe("Tasks to add"), loop },
}, handler);

server.registerTool("search", {
  description: "Searches.",
  inputSchema: z.object({ ...SearchFilters, page: z.number().describe("Page number") }),
}, handler);

server.registerTool("get_post", {
  description: "Gets a post.",
  inputSchema: readerPostInput.shape,
}, handler);

export const updateLimit = {
  name: "update_limit",
  description: "Sets the limit.",
  inputSchema: schemas.updateLimitInputSchema,
};

export const deleteEntry = {
  name: "delete_entry",
  description: "Deletes an entry.",
  inputSchema: zodToJsonSchema(DeleteSchema),
};

function register(server, limit) {
  server.registerTool("wrapped", {
    description: "Takes its schema from the caller.",
    inputSchema: { limit, other: options.limit },
  }, handler);
}

// @sprigr/mcp-server picks single fields out of one generated schema like this.
server.registerTool("get_page", {
  description: "Gets a page.",
  inputSchema: { title: Task.shape.title.optional(), id: DeleteSchema.shape.id },
}, handler);

// conduyt-mcp and premiere-pro-mcp build their tools inside one function like this.
export function createServer(server, hint) {
  const days = "30 days";
  const note = "Covers the last " + days;
  const fileName = z.string().describe("Name of the file");
  const shape = { file: fileName, hint };
  server.registerTool("list_files", { description: note, inputSchema: shape }, handler);
  function nested() {
    const inner = z.string().describe("Belongs to another function");
  }
  server.registerTool("scoped", {
    description: "Uses " + hint,
    inputSchema: { inner, limit: z.number() },
  }, handler);
}
