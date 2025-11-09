from discord import app_commands
import discord
from discord.ext import commands
from db import db
from config import check_rate_limit
import logging
import traceback
import asyncio
from functools import wraps
from typing import Optional

# Set up logging with proper format
logger = logging.getLogger(__name__)

# Constants
COMMAND_COOLDOWN = 5

# Decorator for database operation retries
def with_database_retry(max_retries=3, retry_delay=1.0):
    def decorator(func):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            for attempt in range(max_retries):
                try:
                    return await func(*args, **kwargs)
                except Exception as e:
                    if attempt < max_retries - 1:
                        logger.warning(f"Database operation failed, retrying ({attempt+1}/{max_retries}): {e}")
                        await asyncio.sleep(retry_delay)
                    else:
                        logger.error(f"Database operation failed after {max_retries} attempts: {e}")
                        logger.error(traceback.format_exc())
                        raise
        return wrapper
    return decorator

# Database service class
class BalanceDatabaseService:
    @staticmethod
    @with_database_retry()
    async def get_user_data(user_id): # type: ignore
        """Get user data with retry mechanism"""
        return await db.users.find_one({"user_id": user_id})

class Balance(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="balance", description="Check your or another user's coin and XP Star balance.")
    async def balance(self, interaction: discord.Interaction, user: Optional[discord.User] = None):
        try:
            requesting_user_id = str(interaction.user.id)
            
            # Check rate limit
            if not await check_rate_limit(requesting_user_id, "balance", 1, COMMAND_COOLDOWN):
                await interaction.response.send_message(
                    f"Please wait before using this command again.",
                    ephemeral=True
                )
                logger.warning(f"Rate limit hit for user {requesting_user_id} on balance command")
                return
                
            target_user = user or interaction.user
            target_user_id = str(target_user.id)
            
            # Get user data from database
            user_data = await BalanceDatabaseService.get_user_data(target_user_id)

            if not user_data:
                message = "This user doesn't have an account yet."
                if target_user.id == interaction.user.id:
                    message = "You don't have an account. Please use the `/reset` command to create one."
                
                await interaction.response.send_message(message, ephemeral=True)
                logger.info(f"Balance check failed - no account for user {target_user_id}")
                return
            
            # Create embed
            embed = discord.Embed(
                title=f"`{target_user.display_name}'s Purse`",
                color=discord.Color.gold()
            )

            if target_user.display_avatar:
                embed.set_thumbnail(url=target_user.display_avatar.url)
            
            # Get balance and xp stars with proper formatting
            balance = user_data.get('balance', 0) if isinstance(user_data, dict) else 0
            xp_stars = user_data.get('xp_star', 0) if isinstance(user_data, dict) else 0
            
            # Add balance field with coin emoji
            embed.add_field(
                name="Balance",
                value=f"**{balance:,}** <:wcoin:1345744175068352543>",
                inline=False
            )
            
            # Add XP stars field with star emoji
            embed.add_field(
                name="XP Stars",
                value=f"**{xp_stars:,}** <:xpstar:1345629215088836669>",
                inline=False
            )

            embed.set_footer(text="Use /daily and /claim to increase your balance!")

            await interaction.response.send_message(embed=embed)
            logger.info(f"User {requesting_user_id} checked balance for {target_user_id}")
            
        except Exception as e:
            logger.error(f"Error in balance command: {e}")
            logger.error(traceback.format_exc())
            await interaction.response.send_message(
                "An error occurred while processing your request. Please try again later.",
                ephemeral=True
            )

async def setup(bot):
    await bot.add_cog(Balance(bot))
    logger.info("Balance cog loaded successfully") 