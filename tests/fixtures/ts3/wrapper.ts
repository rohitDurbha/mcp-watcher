// Wrapper shape from karakeep-app/karakeep, apps/mcp/src/shared.ts. The parameters
// shadow the module constant, so this call declares no tool of its own.
const config = { description: "Application settings, not a tool" };

export function addTool(name: string, config: ToolConfig, callback: ToolCallback) {
  toolRegistrations.push((server) => {
    server.registerTool(name, config, callback);
  });
}

const forward = (server: McpServer, toolName: string, toolConfig: ToolConfig) =>
  server.registerTool(toolName, toolConfig, async () => ({ content: [] }));
