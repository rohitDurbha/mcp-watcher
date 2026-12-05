// Shape from cliffhall/mcp-multicore, src/cores/gateway/controller/mcp-interface/tools/list-servers.ts
const GATEWAY = "the gateway";

const name = "list-servers";
const config = {
  title: "List Servers Tool",
  description: "Lists the servers connected to " + GATEWAY + ".",
  outputSchema: z.object({ servers: z.array(z.string().describe("Server name")) }),
};

export const registerListServersTool = (server: McpServer) => {
  server.registerTool(name, config, async () => ({ content: [] }));
};
