// Local helpers that hand the name straight to registerTool, as in ryamgoh/terminal-mcp
// (src/server.ts) and vmarea/mcp-server (src/tools.ts).
import { z } from "zod";

export function registerTerminalTools(server: any, audit: any): void {
  const register = (name: string, def: any, fn: any) => {
    server.registerTool(name, def, async (args: any) => {
      audit.info({ tool: name });
      return fn(args);
    });
  };

  register(
    "terminal_start",
    {
      description: "Start a new terminal session and return its session_id.",
      inputSchema: z.object({ command: z.string().optional().describe("Program to run") }),
    },
    async () => ({}),
  );
}

const TOOLS = { create: "jobs_create" } as const;

export function registerJobTools(server: any): void {
  // The key only maps to the real name, as in firecrawl/firecrawl-mcp-server (src/job-runs.ts).
  function register(action: keyof typeof TOOLS, tool: any): void {
    server.addTool({ ...tool, name: TOOLS[action] });
  }

  register("create", {
    description: "Create a job from a list of operations.",
    parameters: z.object({}),
  });
}
