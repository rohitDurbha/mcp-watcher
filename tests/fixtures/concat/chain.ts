// Long descriptions written as one literal per line, as in drbradstanfield/roadmap.
const LIST_DESCRIPTION =
  "Part one. " +
  "Part two. " +
  "Part three. " +
  "Part four. " +
  "Part five. " +
  "Part six. " +
  "Part seven. " +
  "Part eight. " +
  "Part nine. " +
  "Part ten. " +
  "Part eleven. " +
  "Part twelve.";

export function register(server: McpServer, region: string) {
  server.registerTool(
    "ts_list",
    {
      description: LIST_DESCRIPTION,
      inputSchema: {
        folder: z
          .string()
          .describe(
            "Folder one. " +
              "Folder two. " +
              "Folder three. " +
              "Folder four. " +
              "Folder five. " +
              "Folder six. " +
              "Folder seven. " +
              "Folder eight. " +
              "Folder nine. " +
              "Folder ten.",
          ),
      },
    },
    async () => ({ content: [] }),
  );
  server.tool(
    "ts_region",
    "Line one. " +
      "Line two. " +
      ("Line three. " + "Line four. ") +
      "Line five. " +
      "Line six. " +
      region +
      " Line seven. " +
      "Line eight. " +
      "Line nine. " +
      "Line ten. " +
      "Line eleven.",
    {},
    async () => ({ content: [] }),
  );
}
