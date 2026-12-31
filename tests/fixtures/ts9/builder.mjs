// Shapes from nikolai-shilin/iyt-test, hubeiqiao/foreverlink and overmydeadbot/overmydeadbot,
// where a local arrow function builds each tool object from its own parameters.
const LANG = { type: 'string', description: 'Language of the answer, en or ru.' };
const props = { lang: LANG };
const path = { type: 'string', description: 'Path inside the shared folder.' };
const SAFE = ' Safe to call at any time.';

const tool = (name, title, description, properties, required, run) => ({
  name, title, description,
  inputSchema: { type: 'object', properties, required, additionalProperties: false },
  run,
});

export const TOOLS_A = [
  tool('list_levels', 'List levels', 'The levels with a question bank.' + SAFE, { lang: LANG }, [], () => []),
];

const liveTool = (name, title, description, extra = {}) => ({
  name, title, description,
  inputSchema: { type: 'object', properties: { ...props, ...extra }, additionalProperties: false },
});

export const live = [
  liveTool('live_status', 'Live feed status', 'Say whether the game is reporting.'),
  liveTool('quests', 'Current quest log', 'List the open quests.', {
    zone: { type: 'string', description: 'Only quests in this zone.' },
  }),
];

function fileTool(name, description, properties) {
  return { name, description, inputSchema: { type: 'object', properties } };
}

export const files = [
  fileTool('read_file', 'Read a file', { path }),
  fileTool(pickName(), 'A name that cannot be known statically', { path }),
];

// Not a tool builder, because the name is fixed inside the helper.
const fixed = (description) => ({ name: 'fixed', description, inputSchema: {} });
fixed('Never read as a tool of its own.');
