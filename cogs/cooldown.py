import discord
from discord.ext import commands
from discord import app_commands
from datetime import datetime, timedelta
from config import claim_cooldowns, slots_cooldowns, users_collection, check_rate_limit
import logging
import traceback
import asyncio
from functools import wraps

# Set up logging with proper format
logger = logging.getLogger(__name__)

# Constants
COMMAND_COOLDOWN = 3  # seconds between cooldown command uses
CLAIM_COOLDOWN_HOURS = 1  # hours between claim commands
SLOTS_COOLDOWN_MINUTES = 30  # minutes between slots commands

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
class CooldownDatabaseService:
    @staticmethod
    @with_database_retry()
    async def get_user_data(user_id):
        """Get user data with retry mechanism"""
        return await users_collection.find_one({"user_id": user_id})

class Cooldown(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="cooldown", description="Check your command cooldowns")
    async def cooldown(self, interaction: discord.Interaction):
        user_id = str(interaction.user.id)
        target_user = interaction.user
        
        try:
            # Check rate limit for this command
            if not await check_rate_limit(user_id, "cooldown", 1, COMMAND_COOLDOWN):
                await interaction.response.send_message(
                    f"Please wait before using this command again.",
                    ephemeral=True
                )
                logger.warning(f"Rate limit hit for user {user_id} on cooldown command")
                return
                
            # Defer response due to potential database operations
            await interaction.response.defer(thinking=True)
            
            try:
                # Check if the user exists in the database
                user_data = await CooldownDatabaseService.get_user_data(user_id)
            except Exception as e:
                logger.error(f"Error fetching user data: {e}")
                logger.error(traceback.format_exc())
                await interaction.followup.send(
                    "An error occurred while checking your account. Please try again.",
                    ephemeral=True
                )
                return

            if not user_data:
                await interaction.followup.send(
                    "You don't have an account. Please use the `/reset` command to create one.",
                    ephemeral=True
                )
                logger.info(f"User {user_id} attempted to check cooldowns without an account")
                return

            current_time = datetime.now()
            
            embed = discord.Embed(
                title="`⏳` Your Cooldowns",
                color=discord.Color.blue()
            )
            
            # Check claim cooldown
            try:
                if user_id in claim_cooldowns:
                    time_diff = current_time - claim_cooldowns[user_id]
                    if time_diff < timedelta(hours=CLAIM_COOLDOWN_HOURS):
                        ready_time = int((claim_cooldowns[user_id] + timedelta(hours=CLAIM_COOLDOWN_HOURS)).timestamp())
                        embed.add_field(
                            name="**Claim Command**",
                            value=f"`🕒` <t:{ready_time}:R>",
                            inline=False
                        )
                    else:
                        embed.add_field(
                            name="**Claim Command**",
                            value="`✅ Ready to use!`",
                            inline=False
                        )
                else:
                    embed.add_field(
                        name="**Claim Command**",
                        value="`✅ Ready to use!`",
                        inline=False
                    )
            except Exception as e:
                logger.error(f"Error checking claim cooldown: {e}")
                logger.error(traceback.format_exc())
                embed.add_field(
                    name="**Claim Command**",
                    value="`❓ Status unknown`",
                    inline=False
                )
            
            # Check slots cooldown
            try:
                if user_id in slots_cooldowns:
                    time_diff = current_time - slots_cooldowns[user_id]
                    if time_diff < timedelta(minutes=SLOTS_COOLDOWN_MINUTES):
                        ready_time = int((slots_cooldowns[user_id] + timedelta(minutes=SLOTS_COOLDOWN_MINUTES)).timestamp())
                        embed.add_field(
                            name="**Slots Command**",
                            value=f"`🕒` <t:{ready_time}:R>",
                            inline=False
                        )
                    else:
                        embed.add_field(
                            name="**Slots Command**",
                            value="`✅ Ready to use!`",
                            inline=False
                        )
                else:
                    embed.add_field(
                        name="**Slots Command**",
                        value="`✅ Ready to use!`",
                        inline=False
                    )
            except Exception as e:
                logger.error(f"Error checking slots cooldown: {e}")
                logger.error(traceback.format_exc())
                embed.add_field(
                    name="**Slots Command**",
                    value="`❓ Status unknown`",
                    inline=False
                )
            
            # Additional help text
            embed.set_footer(text=f"Owner: {target_user.display_name}", icon_url=target_user.display_avatar.url)
            
            await interaction.followup.send(embed=embed)
            logger.info(f"Displayed cooldowns for user {user_id}")
            
        except Exception as e:
            logger.error(f"Error in cooldown command: {e}")
            logger.error(traceback.format_exc())
            
            # Handle errors differently based on whether we've already deferred
            try:
                await interaction.followup.send(
                    "An error occurred while checking your cooldowns. Please try again.",
                    ephemeral=True
                )
            except:
                try:
                    await interaction.response.send_message(
                        "An error occurred while checking your cooldowns. Please try again.",
                        ephemeral=True
                    )
                except:
                    pass  # Last resort if all else fails

async def setup(bot):
    await bot.add_cog(Cooldown(bot))
    logger.info("Cooldown cog loaded successfully")
