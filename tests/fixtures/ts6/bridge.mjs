#!/usr/bin/env node
// Handlers built by a factory call, as in borsty2103/viventii-mcp (bin/viventii-mcp.mjs).
import { McpServer } from '@modelcontextprotocol/sdk/server/mcp.js';
import { z } from 'zod';

const server = new McpServer({ name: 'bridge', version: '1.0.0' });
const readOnly = { readOnlyHint: true };
const CITY_HELP = 'City name, ' + 'for example Lisbon.';

function wrapTool(toolName) {
  return async (params) => ({ content: [{ type: 'text', text: toolName + JSON.stringify(params) }] });
}

server.tool(
  'search_events',
  'Searches events and places across cities and dates.',
  { query: z.string().optional().describe('Words to search for'), city: z.string().describe(CITY_HELP) },
  readOnly,
  wrapTool('search_events')
);

server.tool(
  'get_tonight_in_city',
  'Returns events happening ' + 'tonight in the specified city.',
  { city: z.string() },
  wrapTool('get_tonight_in_city')
);

// A call that only names something and builds a value is not a tool registration.
cache.tool('session', makeEntry());
