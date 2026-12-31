# Shape from archieangelbewithus-prog/operandi-mcp, where the helper takes the extra
# schema properties as keyword arguments and spreads them beside shared ones.
IDENTIFIERS = {
    "model": {"type": "string", "description": "Complete model code including suffix."},
}
SHA = {"type": "string", "description": "Exact sha256 of a matching file."}


def tool(name, description, **required):
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": {**IDENTIFIERS, **required},
            "required": list(required),
        },
    }


TOOLS = [
    tool("lookup_manual", "Find public appliance manuals by exact model."),
    tool("read_manual_page", "Read the original text of one numbered page.", sha256=SHA),
]
