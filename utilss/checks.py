import discord
from discord import app_commands
from functools import wraps
import logging

from typing import TYPE_CHECKING, Set, cast, Any

if TYPE_CHECKING:
    from main import WweBot
    from cogs.atlas import Atlas
    from cogs.gameplay import GamePlay
    
logger = logging.getLogger(__name__)

MAINTENANCE_MESSAGE = "🛠️ The bot is currently undergoing maintenance for new features. Please try again in a few minutes. Thank you for your patience!"

def get_active_session_users(bot: "WweBot") -> Set[int]:
    """
    Collects all user IDs from currently active game sessions across cogs.
    """
    active_users: Set[int] = set()

    # Get users from Atlas games
    # We cast here to inform the type checker about the specific cog type
    atlas_cog = cast("Atlas | None", bot.get_cog("Atlas"))
    if atlas_cog:
        for game in atlas_cog.active_games.values():
            for player in game.players:
                active_users.add(player.id)

    # Get users from Battles (by checking channels with active battles)
    gameplay_cog = cast("GamePlay | None", bot.get_cog("GamePlay"))
    if gameplay_cog:
        # active_battles is a dict where keys are channel_ids and values are battle handler objects
        for battle in gameplay_cog.active_battles.values():
            if hasattr(battle, 'participants'):  # Ensure the handler has the participants set
                active_users.update(battle.participants)
    return active_users

def check_maintenance():
    """
    A decorator that checks if the bot is in maintenance mode.
    If so, it blocks the command unless the user is in an active session.
    """
    async def predicate(interaction: discord.Interaction) -> bool:
        # We cast the generic client to our specific bot class to satisfy the type checker
        # Allow admins to bypass maintenance checks
        from cogs.admin import ADMIN_IDS
        if interaction.user.id in ADMIN_IDS:
            return True
        bot = cast("WweBot", interaction.client)
        if not bot.maintenance_mode:
            return True  # Not in maintenance, allow command

        # In maintenance mode, check if user is in an active game
        active_users = get_active_session_users(bot)
        if interaction.user.id in active_users:
            return True # Allow users in active games to finish

        # Block the command and send the maintenance message
        await interaction.response.send_message(MAINTENANCE_MESSAGE, ephemeral=True)
        logger.warning(f"Blocked command for {interaction.user.name} due to maintenance mode.")
        return False

    return app_commands.check(predicate)
