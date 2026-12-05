// Shape from cyanheads/faa-traffic-delays-mcp-server, src/mcp-server/tools/definitions/list-reference.tool.ts
import { tool, z } from '@cyanheads/mcp-ts-core';

const SCOPE = 'event types, traffic-management terms and ARTCC center codes';

export const listReference = tool('faa_delays_list_reference', {
  title: 'List FAA Delay Reference Data',
  description: 'Decode the vocabulary the other faa_delays tools return: ' + SCOPE + '.',
  input: z.object({
    topic: z.preprocess(normalizeTopic, z.enum(TOPICS)).describe('What to decode.'),
  }),
  handler: async (input) => decode(input.topic),
});

// An AI SDK tool takes a single object and is not an MCP tool declaration.
export const weather = tool({ description: 'Weather for a city', parameters: z.object({}) });

// LangChain wraps a function, from googleapis/genai-toolbox docs/en/documentation/getting-started/quickstart/js/langchain/quickstart.js
const wrapped = tool(toolboxTool, { name: toolboxTool.getName(), description: toolboxTool.getDescription() });
