import discord
from discord.ext import commands
from discord import app_commands
from datetime import datetime, timedelta, timezone, date
from db import db
from config import check_rate_limit
import logging
import traceback
import asyncio
from functools import wraps

# Set up logging with proper format
logger = logging.getLogger(__name__)

# Constants
COMMAND_COOLDOWN = 3
CLAIM_COOLDOWN_HOURS = 1
SLOTS_COOLDOWN_MINUTES = 30
SPIN_COOLDOWN_HOURS = 1
DAILY_COOLDOWN_HOURS = 24
VOTE_COOLDOWN_HOURS = 12
VOTE_LINK = "https://top.gg/bot/1306262106135334993/vote"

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
    async def get_user_data(user_id): # type: ignore
        """Get user data with retry mechanism"""
        return await db.users.find_one({"user_id": user_id})

class Cooldown(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="cooldowns", description="Check your personal cooldowns for commands like /claim, /daily, and /spin.")
    async def cooldowns(self, interaction: discord.Interaction):
        user_id = str(interaction.user.id)
        target_user = interaction.user
        
        try:
            # Check rate limit for this command
            if not await check_rate_limit(user_id, "cooldowns", 1, COMMAND_COOLDOWN):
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

            current_time = datetime.now(timezone.utc)
            
            embed = discord.Embed(
                title="`⏳ Cooldowns`",
                color=discord.Color.blue()
            )
            
            cooldown_list = []
            
            try:
                next_claim_time = user_data.get("next_claim_time") if isinstance(user_data, dict) else None
                if next_claim_time:
                    if next_claim_time.tzinfo is None:
                        next_claim_time = next_claim_time.replace(tzinfo=timezone.utc)
                    if current_time < next_claim_time:
                        ready_time = int(next_claim_time.timestamp())
                        cooldown_list.append(f"**Claim**: `⏱️` <t:{ready_time}:R>")
                    else:
                        cooldown_list.append("**Claim**: `✅ Ready`")
                else:
                    cooldown_list.append("**Claim**: `✅ Ready`")
            except Exception as e:
                logger.error(f"Error checking claim cooldown: {e}")
                logger.error(traceback.format_exc())
                cooldown_list.append("**Claim**: `❓ Error`")
            
            try:
                next_slots_time = user_data.get("next_slots_time") if isinstance(user_data, dict) else None
                if next_slots_time:
                    if next_slots_time.tzinfo is None:
                        next_slots_time = next_slots_time.replace(tzinfo=timezone.utc)

                    if current_time < next_slots_time:
                        ready_time = int(next_slots_time.timestamp())
                        cooldown_list.append(f"**Slots**: `⏱️` <t:{ready_time}:R>")
                    else:
                        cooldown_list.append("**Slots**: `✅ Ready`")
                else:
                    cooldown_list.append("**Slots**: `✅ Ready`")
            except Exception as e:
                logger.error(f"Error checking slots cooldown: {e}")
                logger.error(traceback.format_exc())
                cooldown_list.append("**Slots**: `❓ Error`")
            
            # Check spin cooldown
            try:
                next_spin_time = user_data.get("next_spin_time") if isinstance(user_data, dict) else None
                if next_spin_time:
                    if isinstance(next_spin_time, str):
                        next_spin_time = datetime.fromisoformat(next_spin_time)
                    if next_spin_time.tzinfo is None:
                        next_spin_time = next_spin_time.replace(tzinfo=timezone.utc)
                    if current_time < next_spin_time:
                        ready_time = int(next_spin_time.timestamp())
                        cooldown_list.append(f"**Spin**: `⏱️` <t:{ready_time}:R>")
                    else:
                        cooldown_list.append("**Spin**: `✅ Ready`")
                else:
                    cooldown_list.append("**Spin**: `✅ Ready`")
            except Exception as e:
                logger.error(f"Error checking spin cooldown: {e}")
                logger.error(traceback.format_exc())
                cooldown_list.append("**Spin**: `❓ Error`")

            try:
                next_daily_time = user_data.get("next_daily_time") if isinstance(user_data, dict) else None
                if next_daily_time:
                    if isinstance(next_daily_time, str):
                        next_daily_time = datetime.fromisoformat(next_daily_time)
                    if next_daily_time.tzinfo is not None:
                        next_daily_time = next_daily_time.astimezone(timezone.utc)
                    if current_time < next_daily_time:
                        ready_time = int(next_daily_time.timestamp())
                        cooldown_list.append(f"**Daily**: `⏱️` <t:{ready_time}:R>")
                    else:
                        cooldown_list.append("**Daily**: `✅ Ready`")
                else:
                    cooldown_list.append("**Daily**: `✅ Ready`")
            except Exception as e:
                logger.error(f"Error checking daily cooldown: {e}")
                logger.error(traceback.format_exc())
                cooldown_list.append("**Daily**: `❓ Error`")

            try:
                next_weekly_time = user_data.get("next_weekly_time") if isinstance(user_data, dict) else None
                if next_weekly_time:
                    if next_weekly_time.tzinfo is None:
                        next_weekly_time = next_weekly_time.replace(tzinfo=timezone.utc)
                    if current_time < next_weekly_time:
                        ready_time = int(next_weekly_time.timestamp())
                        cooldown_list.append(f"**Weekly**: `⏱️` <t:{ready_time}:R>")
                    else:
                        cooldown_list.append("**Weekly**: `✅ Ready`")
                else:
                    cooldown_list.append("**Weekly**: `✅ Ready`")
            except Exception as e:
                logger.error(f"Error checking weekly cooldown: {e}", exc_info=True)
                cooldown_list.append("**Weekly**: `❓ Error`")

            try:
                next_monthly_time = user_data.get("next_monthly_time") if isinstance(user_data, dict) else None
                if next_monthly_time:
                    if next_monthly_time.tzinfo is None:
                        next_monthly_time = next_monthly_time.replace(tzinfo=timezone.utc)
                    if current_time < next_monthly_time:
                        ready_time = int(next_monthly_time.timestamp())
                        cooldown_list.append(f"**Monthly**: `⏱️` <t:{ready_time}:R>")
                    else:
                        cooldown_list.append("**Monthly**: `✅ Ready`")
                else:
                    cooldown_list.append("**Monthly**: `✅ Ready`")
            except Exception as e:
                logger.error(f"Error checking monthly cooldown: {e}", exc_info=True)
                cooldown_list.append("**Monthly**: `❓ Error`")

            try:
                daily_limit = 6
                matches_today = 0
                if isinstance(user_data, dict):
                    today = datetime.now(timezone.utc).date()
                    last_match_date_str = user_data.get("last_ring_match_date")
                    last_match_date = date.fromisoformat(last_match_date_str) if last_match_date_str else None
                    if last_match_date == today:
                        matches_today = user_data.get("ring_matches_today", 0)
                
                matches_left = daily_limit - matches_today
                daily_status = f"(`{matches_left}/{daily_limit} left`)"

                if matches_left <= 0:
                    today = datetime.now(timezone.utc).date()
                    tomorrow = today + timedelta(days=1)
                    # Set to start of tomorrow (00:00 UTC)
                    next_day_reset = datetime.combine(tomorrow, datetime.min.time()).replace(tzinfo=timezone.utc)
                    ready_time = int(next_day_reset.timestamp())
                    cooldown_list.append(f"**Ring**: `⏱️` <t:{ready_time}:R> {daily_status}")
                else:
                    # Normal case: check next_ring_time for the 30-min cooldown between matches
                    next_ring_time = user_data.get("next_ring_time") if isinstance(user_data, dict) else None
                    if next_ring_time:
                        if isinstance(next_ring_time, str):
                            next_ring_time = datetime.fromisoformat(next_ring_time)
                        if next_ring_time.tzinfo is None:
                            next_ring_time = next_ring_time.replace(tzinfo=timezone.utc)
                        if current_time < next_ring_time:
                            ready_time = int(next_ring_time.timestamp())
                            cooldown_list.append(f"**Ring**: `⏱️` <t:{ready_time}:R> {daily_status}")
                        else:
                            cooldown_list.append(f"**Ring**: `✅ Ready` {daily_status}")
                    else:
                        cooldown_list.append(f"**Ring**: `✅ Ready` {daily_status}")
            except Exception as e:
                cooldown_list.append(f"**Ring**: `❓ Error` {daily_status}")

            try:
                last_vote_time = user_data.get("last_vote_time") if isinstance(user_data, dict) else None
                if last_vote_time:
                    if last_vote_time.tzinfo is None:
                        last_vote_time = last_vote_time.replace(tzinfo=timezone.utc)
                    
                    next_vote_time = last_vote_time + timedelta(hours=VOTE_COOLDOWN_HOURS)

                    if current_time < next_vote_time:
                        ready_time = int(next_vote_time.timestamp())
                        cooldown_list.append(f"**Vote**: `⏱️` <t:{ready_time}:R>")
                    else:
                        cooldown_list.append(f"**Vote**: `✅ Ready`")
                else:
                    cooldown_list.append(f"**Vote**: `✅ Ready`")
            except Exception as e:
                logger.error(f"Error checking vote cooldown: {e}")
                logger.error(traceback.format_exc())
                cooldown_list.append("**Vote**: `❓ Error`")

            embed.description = "\n\n".join(cooldown_list)
            embed.set_footer(text=f"Owner: {target_user.display_name}", icon_url=target_user.display_avatar.url)
            
            await interaction.followup.send(embed=embed)
            logger.info(f"Displayed cooldowns for user {user_id}")
            
        except Exception as e:
            logger.error(f"Error in cooldowns command: {e}")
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
                    pass

async def setup(bot):
    await bot.add_cog(Cooldown(bot))
    logger.info("Cooldown cog loaded successfully")
