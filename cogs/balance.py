from discord import app_commands
import discord
from discord.ext import commands
from db import db
from utilss.bot_utils import with_database_retry, safe_send, check_rate_and_reply, stamped_embed
import logging
from typing import Optional

logger = logging.getLogger(__name__)
COMMAND_COOLDOWN = 5


class BalanceDatabaseService:
    @staticmethod
    @with_database_retry()
    async def get_user_data(user_id):
        return await db.users.find_one({"user_id": user_id})


class Balance(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="balance", description="Check your or another user's coin and XP Star balance.")
    async def balance(self, interaction: discord.Interaction, user: Optional[discord.User] = None):
        uid = str(interaction.user.id)
        if not await check_rate_and_reply(interaction, uid, "balance", 1, COMMAND_COOLDOWN):
            return

        target = user or interaction.user
        user_data = await BalanceDatabaseService.get_user_data(str(target.id))
        if not user_data:
            msg = ("You don't have an account. Use `/reset` to create one."
                   if target.id == interaction.user.id
                   else "This user doesn't have an account yet.")
            await safe_send(interaction, msg, ephemeral=True)
            return

        balance = user_data.get("balance", 0) if isinstance(user_data, dict) else 0
        xp_stars = user_data.get("xp_star", 0) if isinstance(user_data, dict) else 0

        embed = stamped_embed(
            title=f"`{target.display_name}'s Purse`",
            color=discord.Color.gold(),
        )
        if target.display_avatar:
            embed.set_thumbnail(url=target.display_avatar.url)
        embed.add_field(name="Balance", value=f"**{balance:,}** <:wcoin:1345744175068352543>", inline=False)
        embed.add_field(name="XP Stars", value=f"**{xp_stars:,}** <:xpstar:1345629215088836669>", inline=False)
        embed.set_footer(text="Use /daily and /claim to increase your balance!")

        await safe_send(interaction, embed=embed)
        logger.info(f"User {uid} checked balance for {target.id}")


async def setup(bot):
    await bot.add_cog(Balance(bot))
    logger.info("Balance cog loaded successfully")