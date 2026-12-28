from typing import Annotated

from pydantic import Field

from .registry import handler, tool

Limit = Annotated[int, Field(ge=1, le=500, description="Max messages.")]


@tool("Bot: new messages")
async def bot_get_new_messages(limit: Limit = 20) -> dict:
    """Get messages people sent the bot since the last check, oldest first."""
    return {}


@tool("Bot: send message", sends=True)
async def bot_send_message(
    chat_id: Annotated[int, Field(description="Chat to write to.")], text: str
) -> dict:
    """Send a text message to a chat."""
    return {}


@handler
async def health() -> dict:
    """Health check route."""
    return {}
