import discord
from discord.ext import commands
from discord import app_commands
from db import db
from utilss.bot_utils import with_database_retry, safe_send, check_rate_and_reply, stamped_embed
import logging
import traceback
from typing import Optional

logger = logging.getLogger(__name__)
COMMAND_COOLDOWN = 5


class TeamDatabaseService:
    @staticmethod
    @with_database_retry()
    async def get_user_data(user_id):
        return await db.users.find_one({"user_id": user_id})


class Team(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="team", description="View your currently selected team of superstars for battles.")
    async def team(self, interaction: discord.Interaction, user: Optional[discord.User] = None):
        uid = str(interaction.user.id)
        if not await check_rate_and_reply(interaction, uid, "team", 1, COMMAND_COOLDOWN):
            return
        try:
            target = user or interaction.user
            target_id = str(target.id)
            user_data = await TeamDatabaseService.get_user_data(target_id)

            if not user_data:
                msg = ("You don't have an account. Use `/reset` to create one."
                       if target.id == interaction.user.id
                       else "This user doesn't have an account yet.")
                await safe_send(interaction, msg, ephemeral=True)
                return

            selected_cards = user_data.get("selected_cards", None) if isinstance(user_data, dict) else None
            sorted_cards = sorted(selected_cards, key=lambda x: x.get("ovr", 0), reverse=True) if selected_cards else []
            team_ovr = int(sum(c.get("ovr", 0) for c in sorted_cards) / 3) if sorted_cards else 0

            title = f"`{target.name}'s Team | OVR:{team_ovr}`" if sorted_cards else f"`{target.name}'s Team`"
            embed = stamped_embed(title=title, color=discord.Color.blue())

            if not selected_cards:
                embed.description = "No cards selected. Use `/select` to build a team."
            else:
                for i, card in enumerate(sorted_cards):
                    moves_count = len([m for m in card.get("moves", []) if m is not None])
                    embed.add_field(
                        name=f"{i+1}. {card.get('player_name', 'Unknown')}",
                        value=f"```yaml\nOVR: {card.get('ovr', 0)} | Level: {card.get('level', 0)} | Moves: {moves_count}/5\nStyle: {card.get('style', 'Unknown')} | Type: {card.get('card_type', 'Unknown')}```",
                        inline=False
                    )

            await safe_send(interaction, embed=embed)
            logger.info(f"User {uid} viewed team for {target_id}")

        except Exception as e:
            logger.error(f"Error in team command: {e}\n{traceback.format_exc()}")
            await safe_send(interaction, "An error occurred. Please try again later.", ephemeral=True)


async def setup(bot):
    await bot.add_cog(Team(bot))
    logger.info("Team cog loaded successfully")