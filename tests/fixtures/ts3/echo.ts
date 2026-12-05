// Shape from modelcontextprotocol/servers, src/everything/tools/echo.ts
import { z } from "zod";

export const EchoSchema = z.object({
  message: z.string().describe("Message to echo"),
});

const name = "echo";
const config = {
  title: "Echo Tool",
  description: "Echoes back the input string",
  inputSchema: EchoSchema,
  annotations: { readOnlyHint: true },
};

export const registerEchoTool = (server: McpServer) => {
  server.registerTool(name, config, async (args) => {
    return { content: [{ type: "text", text: `Echo: ${args.message}` }] };
  });
};
