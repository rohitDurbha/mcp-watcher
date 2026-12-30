from pkg.registry import prompt, tool


@tool()
def container_inspect(id_or_name: str, host: str | None = None) -> dict:
    """Return the full inspect detail for a single container."""
    return {}


@tool(name="container_logs", description="Fetch the recent log lines of a container.")
def logs(id_or_name: str) -> str:
    """Internal docstring that the explicit description replaces."""
    return ""


@prompt()
def explain_container(id_or_name: str) -> str:
    """A prompt, so it is not a tool."""
    return ""
