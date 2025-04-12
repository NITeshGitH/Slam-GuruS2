import discord
from discord.ext import commands
from discord import app_commands
from config import users_collection, check_rate_limit
import logging
import traceback
import asyncio
from functools import wraps

# Set up logging with proper format
logger = logging.getLogger(__name__)

# Constants
COMMAND_COOLDOWN = 10  # seconds between leaderboard command uses
LB_CACHE_DURATION = 300  # cache leaderboard for 5 minutes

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
class LeaderboardDatabaseService:
    @staticmethod
    @with_database_retry()
    async def get_user_data(user_id):
        """Get user data with retry mechanism"""
        return await users_collection.find_one({"user_id": user_id})
    
    @staticmethod
    @with_database_retry()
    async def get_all_users():
        """Get all users with retry mechanism"""
        cursor = users_collection.find(
            {},
            {"user_id": 1, "balance": 1}
        )
        
        # Convert cursor to list and handle missing balances
        all_users = []
        try:
            async for user in cursor:
                all_users.append({
                    "user_id": user["user_id"],
                    "balance": user.get("balance", 0)  # Default to 0 if balance doesn't exist
                })
            # Sort users by balance after handling missing values
            all_users.sort(key=lambda x: x["balance"], reverse=True)
            return all_users
        except Exception as e:
            logger.error(f"Error fetching all users: {e}")
            logger.error(traceback.format_exc())
            return []

class Leaderboard(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.cached_leaderboard = None
        self.last_cache_time = 0
        self.cache_lock = asyncio.Lock()

    async def get_cached_leaderboard(self):
        """Get leaderboard with caching"""
        current_time = asyncio.get_event_loop().time()
        
        async with self.cache_lock:
            # If cache is valid, return it
            if self.cached_leaderboard is not None and current_time - self.last_cache_time < LB_CACHE_DURATION:
                logger.debug("Using cached leaderboard")
                return self.cached_leaderboard
            
            # Otherwise, fetch and cache new leaderboard
            try:
                logger.info("Refreshing leaderboard cache")
                self.cached_leaderboard = await LeaderboardDatabaseService.get_all_users()
                self.last_cache_time = current_time
                return self.cached_leaderboard
            except Exception as e:
                logger.error(f"Error refreshing leaderboard cache: {e}")
                logger.error(traceback.format_exc())
                # If we have an existing cache, return it even if expired
                if self.cached_leaderboard is not None:
                    logger.warning("Returning expired leaderboard cache due to error")
                    return self.cached_leaderboard
                return []

    @app_commands.command(name="leaderboard balance", description="Show the balance leaderboard")
    async def leaderboard(self, interaction: discord.Interaction):
        user_id = str(interaction.user.id)
        
        try:
            # Check rate limit
            if not await check_rate_limit(user_id, "leaderboard balance", 1, COMMAND_COOLDOWN):
                await interaction.response.send_message(
                    f"Please wait before using this command again.",
                    ephemeral=True
                )
                logger.warning(f"Rate limit hit for user {user_id} on leaderboard command")
                return
                
            # Defer response due to potential database operations
            await interaction.response.defer(thinking=True)

            # Check if the user exists in the database
            user_data = await LeaderboardDatabaseService.get_user_data(user_id)

            if not user_data:
                await interaction.followup.send(
                    "You don't have an account. Please use the `/reset` command to create one.",
                    ephemeral=True
                )
                logger.info(f"User {user_id} attempted to view leaderboard without an account")
                return

            try:
                # Get all users from cache or database
                all_users = await self.get_cached_leaderboard()
                
                if not all_users:
                    await interaction.followup.send(
                        "No users found in the leaderboard! This might be a temporary issue, please try again later.",
                        ephemeral=True
                    )
                    logger.warning("Leaderboard command returned empty user list")
                    return
                    
                # Find command user's rank
                user_rank = None
                user_data = None
                for index, data in enumerate(all_users, 1):
                    if data["user_id"] == user_id:
                        user_rank = index
                        user_data = data
                        break
                        
                # If user not found, create entry with 0 balance
                if not user_data:
                    user_data = {"user_id": user_id, "balance": 0}
                    user_rank = len(all_users) + 1
                    
                # Get top 10 users
                top_users = all_users[:10]
                
                # Add rank emojis
                rank_emojis = ["🥇", "🥈", "🥉", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]

                # Add top 10 users in a single field
                leaderboard_text = "`Top 10 Richest Players`\n**`Rank   Owner             Balance    `**\n"
                
                for index, user_data in enumerate(top_users, 0):
                    try:
                        # Fetch Discord user object with error handling
                        try:
                            user = await interaction.client.fetch_user(int(user_data["user_id"]))
                            username = user.name[:15]
                        except (discord.NotFound, discord.HTTPException, ValueError) as e:
                            logger.warning(f"Error fetching user {user_data['user_id']}: {e}")
                            username = "Unknown User"
                        
                        # Format username to be 15 characters, pad with spaces
                        username = f"{username:<15}"
                        
                        # Add user to leaderboard text
                        leaderboard_text += f"`{rank_emojis[index]}     {username} {user_data.get('balance', 0):,}`\n"
                            
                    except Exception as e:
                        logger.error(f"Error processing leaderboard entry {user_data['user_id']}: {e}")
                        logger.error(traceback.format_exc())
                        continue
                
                # Add separator if user is not in top 10
                if user_rank and user_rank > 10:
                    leaderboard_text += f"\n`Your Rank`\n"
                    try:
                        leaderboard_text += f"`#{user_rank}    {interaction.user.name[:15]:<15} {user_data.get('balance', 0):,}`\n"
                    except Exception as e:
                        logger.error(f"Error adding user rank to leaderboard: {e}")
                        leaderboard_text += f"`#{user_rank}    Unknown        {user_data.get('balance', 0):,}`\n"
                
                # Create embed with the complete leaderboard text
                embed = discord.Embed(
                    title= "`🏆 Balance Leaderboard`",
                    description=leaderboard_text,
                    color=discord.Color.gold()
                )
            
                # Add footer with total users and cache info
                embed.set_footer(text=f"Total Users: {len(all_users)} | Updated: just now")
                
                await interaction.followup.send(embed=embed)
                logger.info(f"User {user_id} viewed leaderboard (rank: {user_rank})")

            except Exception as e:
                logger.error(f"Error processing leaderboard data: {e}")
                logger.error(traceback.format_exc())
                await interaction.followup.send(
                    "An error occurred while processing the leaderboard data. Please try again.",
                    ephemeral=True
                )

        except Exception as e:
            logger.error(f"Error in leaderboard command: {e}")
            logger.error(traceback.format_exc())
            # Handle errors differently based on whether we've already deferred
            try:
                await interaction.followup.send(
                    "An error occurred while showing the leaderboard. Please try again.",
                    ephemeral=True
                )
            except:
                try:
                    await interaction.response.send_message(
                        "An error occurred while showing the leaderboard. Please try again.",
                        ephemeral=True
                    )
                except:
                    pass  # Last resort if all else fails

async def setup(bot):
    await bot.add_cog(Leaderboard(bot))
    logger.info("Leaderboard cog loaded successfully")
