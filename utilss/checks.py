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
    active_users: Set[int] = set()

    atlas_cog = cast("Atlas | None", bot.get_cog("Atlas"))
    if atlas_cog:
        for game in atlas_cog.active_games.values():
            for player in game.players:
                active_users.add(player.id)
    gameplay_cog = cast("GamePlay | None", bot.get_cog("GamePlay"))
    if gameplay_cog:
        for battle in gameplay_cog.active_battles.values():
            if hasattr(battle, 'participants'):
                active_users.update(battle.participants)
    return active_users

def check_maintenance():

    async def predicate(interaction: discord.Interaction) -> bool:
        from cogs.admin import ADMIN_IDS
        if interaction.user.id in ADMIN_IDS:
            return True
        bot = cast("WweBot", interaction.client)
        if not bot.maintenance_mode:
            return True

        active_users = get_active_session_users(bot)
        if interaction.user.id in active_users:
            return True

        await interaction.response.send_message(MAINTENANCE_MESSAGE, ephemeral=True)
        logger.warning(f"Blocked command for {interaction.user.name} due to maintenance mode.")
        return False

    return app_commands.check(predicate)
