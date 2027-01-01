// Paid API routes that each declare the MCP tool they become, shaped after
// br0ski777/address-validator-x402 and br0ski777/phone-validation-x402.
import type { ApiConfig } from "./shared";

const AVOID = "Do NOT use for email validation.";

export const API_CONFIG: ApiConfig = {
  name: "phone-validation",
  description: "Validate phone numbers worldwide.",
  routes: [
    {
      method: "GET",
      path: "/api/validate",
      description: "Validate a phone number",
      toolName: "phone_validate_number",
      toolDescription: `Use this when you need to validate a phone number. ` + AVOID,
      inputSchema: {
        type: "object",
        properties: {
          phone: { type: "string", description: "Phone number to validate" },
        },
        required: ["phone"],
      },
      outputSchema: {
        type: "object",
        properties: { valid: { type: "boolean", description: "Whether the number is valid" } },
      },
    },
  ],
};

// An agent handed over as a tool keeps no input schema here, so it is not read.
export const handoff = agent.asTool({
  toolName: "summarizer",
  toolDescription: "Summarize the text.",
});
