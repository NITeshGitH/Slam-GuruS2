import discord
from discord.ext import commands
from discord import app_commands
from config import users_collection, check_rate_limit
import logging
import traceback
import asyncio
from functools import wraps
from datetime import datetime

# Set up logging with proper format
logger = logging.getLogger(__name__)

# Constants
COMMAND_COOLDOWN = 3  # seconds between profile commands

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
class ProfileDatabaseService:
    @staticmethod
    @with_database_retry()
    async def get_user_data(user_id):
        """Get user data with retry mechanism"""
        return await users_collection.find_one({"user_id": user_id})
    
    @staticmethod
    @with_database_retry()
    async def get_global_ranking(user_id):
        """Get global ranking of the user based on team value"""
        try:
            # Get user data to get their team value
            user_data = await users_collection.find_one({"user_id": user_id})
            if not user_data:
                return None
                
            # Calculate team value instead of reading it
            team_value = 0
            selected_cards = user_data.get("selected_cards", [])
            for card in selected_cards:
                team_value += card.get("sale_value", 0)
            
            # Find all users, calculate their team values, and count how many have higher team value
            all_users = await users_collection.find({}, {"selected_cards": 1, "user_id": 1}).to_list(length=None)
            
            higher_count = 0
            for other_user in all_users:
                if other_user.get("user_id") == user_id:
                    continue  # Skip the current user
                    
                other_team_value = 0
                other_selected_cards = other_user.get("selected_cards", [])
                for card in other_selected_cards:
                    other_team_value += card.get("sale_value", 0)
                    
                if other_team_value > team_value:
                    higher_count += 1
            
            # Ranking is the count of higher values plus one
            return higher_count + 1
        except Exception as e:
            logger.error(f"Error getting global ranking: {e}")
            logger.error(traceback.format_exc())
            return None
    
    @staticmethod
    @with_database_retry()
    async def get_total_users():
        """Get total number of users in the system"""
        try:
            return await users_collection.count_documents({})
        except Exception as e:
            logger.error(f"Error getting total users: {e}")
            logger.error(traceback.format_exc())
            return 0
    
    @staticmethod
    @with_database_retry()
    async def get_user_stats(user_id):
        """Get user stats including wins, losses, etc."""
        try:
            user_data = await users_collection.find_one({"user_id": user_id})
            if not user_data:
                return {}
                
            # Extract battle stats
            battles_won = user_data.get("battles_won", 0)
            battles_lost = user_data.get("battles_lost", 0)
            total_matches = battles_won + battles_lost
            
            # Calculate win rate
            win_rate = 0
            if total_matches > 0:
                win_rate = round((battles_won / total_matches) * 100, 1)
                
            return {
                "battles_won": battles_won,
                "battles_lost": battles_lost,
                "total_matches": total_matches,
                "win_rate": win_rate
            }
        except Exception as e:
            logger.error(f"Error getting user stats: {e}")
            logger.error(traceback.format_exc())
            return {}

class Profile(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        logger.info("Profile cog initialized")

    @app_commands.command(name="profile", description="View your profile")
    @app_commands.describe(
        user="Optional: The user whose profile you want to view (defaults to yourself)"
    )
    async def profile(self, interaction: discord.Interaction, user: discord.User = None):
        user_id = str(interaction.user.id)
        target_user = user or interaction.user
        target_user_id = str(target_user.id)
        
        try:
            # Check rate limit
            if not await check_rate_limit(user_id, "profile", 1, COMMAND_COOLDOWN):
                await interaction.response.send_message(
                    f"Please wait before using this command again.",
                    ephemeral=True
                )
                logger.warning(f"Rate limit hit for user {user_id} on profile command")
                return
            
            # Defer the response to avoid timeout
            await interaction.response.defer(thinking=True)

            # Get target user data from database
            user_data = await ProfileDatabaseService.get_user_data(target_user_id)

            if not user_data:
                message = "You don't have an account yet. Please use the `/reset` command to create one."
                if user:
                    message = f"{target_user.display_name} doesn't have an account yet."
                    
                await interaction.followup.send(message, ephemeral=True)
                logger.info(f"Profile command: User data not found for {target_user_id}")
                return
            
            # Get user's team and stats
            selected_cards = user_data.get("selected_cards", [])
            cards = user_data.get("cards", [])
            total_cards = user_data.get("total_cards", 0) or len(cards)
            
            # Calculate team value directly (sum of selected cards' sale values)
            team_value = 0
            for card in selected_cards:
                team_value += card.get("sale_value", 0)
                
            balance = user_data.get("balance", 0)
            
            # Check for different possible streak field names
            win_streak = user_data.get("battle_streak", 0)
            if win_streak == 0:
                win_streak = user_data.get("win_streak", 0)
            if win_streak == 0:
                win_streak = user_data.get("battle_streak", 0)
            
            # Calculate team OVR (average of selected cards' OVR)
            team_ovr = 0
            if selected_cards:
                total_ovr = sum(card.get("ovr", 0) for card in selected_cards)
                team_ovr = int(total_ovr / len(selected_cards))
            
            # Get global ranking
            global_ranking = await ProfileDatabaseService.get_global_ranking(target_user_id)
            total_users = await ProfileDatabaseService.get_total_users()
            
            # Get user battle stats
            user_stats = await ProfileDatabaseService.get_user_stats(target_user_id)
            
            # Create an embed for the profile
            embed = discord.Embed(
                title=f"Team Information: {target_user.display_name}",
                color=discord.Color.gold()
            )
            
            # Add team OVR with styling
            embed.add_field(name="OVR", value=f"**{team_ovr}**", inline=True)
            
            # Set thumbnail to user's avatar
            embed.set_thumbnail(url=target_user.display_avatar.url)
            
            # Add team value and balance (purse) with coin emoji
            embed.add_field(name="Team Value", value=f"**{team_value:,}** <:wcoin:1345744175068352543>", inline=True)
            embed.add_field(name="Purse", value=f"**{balance:,}** <:wcoin:1345744175068352543>", inline=True)
            
            # Format global rankings with emojis and styling (related to balance and streak)
            rank_str = f"Rank: **{global_ranking}/{total_users}** | Streak: **{win_streak}**"
            embed.add_field(name="Global Rankings", value=rank_str, inline=False)
            
            # Add owner info in footer
            embed.set_footer(text=f"Owner: {target_user.display_name}", icon_url=target_user.display_avatar.url)
            
            await interaction.followup.send(embed=embed)
            logger.info(f"Profile displayed for user {target_user_id} by user {user_id}")
            
        except Exception as e:
            logger.error(f"Error in profile command: {e}")
            logger.error(traceback.format_exc())
            
            # If we've already deferred, use followup
            try:
                await interaction.followup.send(
                    "An error occurred while processing your request. Please try again later.",
                    ephemeral=True
                )
            except:
                # If we haven't deferred yet, use response
                try:
                    await interaction.response.send_message(
                        "An error occurred while processing your request. Please try again later.",
                        ephemeral=True
                    )
                except:
                    # Last resort if all else fails
                    pass

async def setup(bot):
    await bot.add_cog(Profile(bot))
    logger.info("Profile cog loaded successfully") 