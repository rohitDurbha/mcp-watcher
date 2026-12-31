// Shapes from stevysmith/stacktree-mcp and razepriv/open-knoqra, where the tools sit in an
// array held by a variable named TOOLS and the schema key is schema or input.
import { z } from 'zod';

const PublishHtml = z.object({
  html: z.string().describe('The HTML document to publish.'),
});

const SHARE = ' The link can be shared with anyone.';

const TOOLS = [
  { name: 'publish_html', description: 'Turn HTML into a link a person can open.' + SHARE, schema: PublishHtml },
  { name: 'delete_site', description: 'Take a page down at once.', schema: z.object({}) },
];

export interface ToolDef {
  name: string;
  description: string;
  input: z.ZodType;
}

export const tools: ToolDef[] = [
  {
    name: 'get_call_queue',
    description: 'Rank the contacts of the workspace for calling.',
    input: z.object({
      limit: z.number().describe('How many contacts to return.'),
    }),
    build: () => ({ method: 'GET', path: '/api/v1/queue' }),
  },
] as const;

// Not read. A palette of editor tools under another name, and a list of plain labels.
const EDITOR_TOOLS = [{ name: 'brush', description: 'Paint on the canvas.' }];
const tools2 = ['search_notes', 'get_note'];
