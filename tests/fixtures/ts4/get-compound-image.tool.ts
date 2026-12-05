// Shape from cyanheads/pubchem-mcp-server, src/mcp-server/tools/definitions/get-compound-image.tool.ts
import { tool, z } from '@cyanheads/mcp-ts-core';

export const getCompoundImage = tool('pubchem_get_compound_image', {
  title: 'Get Compound Image',
  description: 'Fetch a 2D structure diagram (PNG image) for a compound by CID.',
  annotations: { readOnlyHint: true, idempotentHint: true, openWorldHint: true },
  input: z.object({
    cid: z.number().int().positive().describe('PubChem Compound ID.'),
  }),
  output: z.object({ cid: z.number().describe('Echoed CID.') }),
  async handler(input) {
    return { cid: input.cid };
  },
});
