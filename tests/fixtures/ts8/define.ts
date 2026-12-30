// A project helper that forwards to registerTool, as in ziyacivan/fivem-mcp (src/tools).
import type { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";

const TARGET_DESCRIPTION = "'server' = the FXServer console. " + "'client' = the game client.";

export function defineTool(server: McpServer, name: string, spec: any, handler: any): void {
  server.registerTool(name, spec, handler);
}

export function registerConsoleTools(server: McpServer): void {
  defineTool(
    server,
    "status",
    {
      title: "Connection status",
      description: "Report RCON configuration for the server. " + "Call this first.",
      inputSchema: {},
    },
    async () => ({ content: [] }),
  );
  defineTool(
    server,
    "run_command",
    {
      title: "Run command",
      description: "Run one console command on the chosen target.",
      inputSchema: { target: z.enum(["server", "client"]).describe(TARGET_DESCRIPTION) },
    },
    async () => ({ content: [] }),
  );
  // Calls handled elsewhere are not read twice.
  server.registerTool("ping", { description: "Answer with pong.", inputSchema: {} }, async () => ({}));
  // Translation helpers pass a key and options, but no schema.
  t("menu.title", { description: "A label for the menu." });
}
