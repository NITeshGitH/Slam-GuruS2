import asyncio
import logging
import traceback
from datetime import datetime, timezone
from functools import wraps

import discord

logger = logging.getLogger(__name__)


def with_database_retry(max_retries: int = 3, retry_delay: float = 1.0):
    """Decorator that retries an async DB call up to max_retries times."""
    def decorator(func):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            for attempt in range(max_retries):
                try:
                    return await func(*args, **kwargs)
                except Exception as e:
                    if attempt < max_retries - 1:
                        logger.warning(
                            f"DB call '{func.__name__}' failed, retrying "
                            f"({attempt + 1}/{max_retries}): {e}"
                        )
                        await asyncio.sleep(retry_delay)
                    else:
                        logger.error(
                            f"DB call '{func.__name__}' failed after {max_retries} attempts: {e}\n"
                            + traceback.format_exc()
                        )
                        raise
        return wrapper
    return decorator


async def safe_send(
    interaction: discord.Interaction,
    content: str | None = None,
    *,
    embed: discord.Embed | None = None,
    ephemeral: bool = False,
    **kwargs,
) -> None:
    """Send to an interaction, automatically choosing response vs followup."""
    send_kwargs: dict = {"ephemeral": ephemeral, **kwargs}
    if content is not None:
        send_kwargs["content"] = content
    if embed is not None:
        send_kwargs["embed"] = embed
    try:
        if not interaction.response.is_done():
            await interaction.response.send_message(**send_kwargs)
        else:
            await interaction.followup.send(**send_kwargs)
    except discord.HTTPException as e:
        logger.warning(f"safe_send failed for {interaction.user}: {e}")

async def check_rate_and_reply(
    interaction: discord.Interaction,
    user_id: str,
    command_key: str,
    limit: int,
    window: int,
) -> bool:
    """
    Run check_rate_limit and send an ephemeral cooldown message if hit.
    Returns True if the command should proceed, False if rate-limited.
    """
    from config import check_rate_limit
    if not await check_rate_limit(user_id, command_key, limit, window):
        await safe_send(
            interaction,
            "⏳ Please wait a moment before using this command again.",
            ephemeral=True,
        )
        logger.warning(f"Rate limit hit: user={user_id} command={command_key}")
        return False
    return True


def stamped_embed(
    title: str | None = None,
    description: str | None = None,
    color: discord.Color = discord.Color.blurple(),
    **kwargs,
) -> discord.Embed:
    """Create an Embed pre-populated with a UTC timestamp."""
    embed = discord.Embed(title=title, description=description, color=color, **kwargs)
    embed.timestamp = datetime.now(timezone.utc)
    return embed
