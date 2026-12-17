// The shared schemas follow @superblocksteam/mcp-server and kleinanzeigen-mcp-v2 on npm.
const CREDIT_LIMIT_PROPERTY = { type: "number", description: "Credit limit in whole credits" };

export const updateLimitInputSchema = {
  additionalProperties: false,
  properties: { credit_limit: CREDIT_LIMIT_PROPERTY },
};

export const SearchFilters = {
  query: z.string().max(100).describe("Keywords to search for"),
};

export const readerPostInput = z.object({
  post_id: z.number().describe("Post ID " + "from list_posts"),
});
