import discord
from discord.ext import commands
from discord import app_commands
from db import db
from config import check_rate_limit
import logging
import traceback
import asyncio
from functools import wraps
from typing import cast, Any
from motor.motor_asyncio import AsyncIOMotorCursor, AsyncIOMotorLatentCommandCursor
from datetime import datetime

from cogs.ring import get_league_info
from utilss.activity import get_title
# Set up logging with proper format
logger = logging.getLogger(__name__)

# Constants
COMMAND_COOLDOWN = 10
LB_CACHE_DURATION = 30 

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
    async def get_user_data(user_id): # type: ignore
        """Get user data with retry mechanism"""
        return await db.users.find_one({"user_id": user_id})
    
    @staticmethod
    @with_database_retry()
    async def get_top_users(limit=10): # type: ignore
        """Get top users by balance directly from database"""
        cursor = cast(AsyncIOMotorCursor, await db.users.find(
            {},
            {"user_id": 1, "balance": 1}
        )).sort("balance", -1).limit(limit)
        
        return await cursor.to_list(length=limit)
    
    @staticmethod
    @with_database_retry()
    async def get_user_rank(user_id): # type: ignore
        """Get user rank and balance efficiently"""
        # First get the user's balance
        user_data = await db.users.find_one(
            {"user_id": user_id},
            {"balance": 1}
        )
        
        if not user_data:
            return None, 0
            
        user_balance = user_data.get("balance", 0) if isinstance(user_data, dict) else 0
        
        # Then count how many users have higher balance
        higher_count: Any = await db.users.count_documents(
            {"balance": {"$gt": user_balance}}
        )
        
        # User's rank is higher_count + 1
        return int(higher_count) + 1, user_balance
    
    @staticmethod
    @with_database_retry()
    async def get_top_users_by_streak(limit=10): # type: ignore
        """Get top users by battle_streak directly from database"""
        cursor = cast(AsyncIOMotorCursor, await db.users.find(
            {},
            {"user_id": 1, "battle_streak": 1}
        )).sort("battle_streak", -1).limit(limit)
        
        return await cursor.to_list(length=limit)

    @staticmethod
    @with_database_retry()
    async def get_top_users_by_atlas_wins(limit=10): # type: ignore
        """Get top users by Atlas wins directly from the database."""
        cursor = cast(AsyncIOMotorCursor, await db.users.find(
            {},
            {"user_id": 1, "activity.atlas_wins": 1}
        )).sort("activity.atlas_wins", -1).limit(limit)
        return await cursor.to_list(length=limit)

    @staticmethod
    @with_database_retry()
    async def get_top_users_by_trivia_wins(limit=10): # type: ignore
        """Get top users by Trivia wins directly from the database."""
        cursor = cast(AsyncIOMotorCursor, await db.users.find(
            {},
            {"user_id": 1, "trivia_correct": 1}
        )).sort("trivia_correct", -1).limit(limit)
        return await cursor.to_list(length=limit)

    @staticmethod
    @with_database_retry()
    async def get_top_users_by_team_value(limit=10): # type: ignore
        """Get top users by team value using an aggregation pipeline"""
        pipeline = [
            {"$project": {
                "user_id": 1,
                "team_value": {"$ifNull": [{"$sum": "$selected_cards.sale_value"}, 0]}
            }},
            {"$sort": {"team_value": -1}},
            {"$limit": limit}
        ]
        cursor = cast(AsyncIOMotorLatentCommandCursor, await db.users.aggregate(pipeline))
        return await cursor.to_list(length=limit)

    @staticmethod
    @with_database_retry()
    async def get_top_users_by_trophies(limit=10): # type: ignore
        """Get top users by trophies directly from the database."""
        cursor = cast(AsyncIOMotorCursor, await db.users.find(
            {},
            {"user_id": 1, "trophies": 1}
        )).sort("trophies", -1).limit(limit)
        return await cursor.to_list(length=limit)

    @staticmethod
    @with_database_retry()
    async def get_total_users(): # type: ignore
        """Get total count of users"""
        return await db.users.count_documents({})

    @staticmethod
    @with_database_retry()
    async def get_user_rank_by_team_value(user_id): # type: ignore
        """Helper to get user rank and team value efficiently."""
        # Get user's team value
        pipeline = [
            {"$match": {"user_id": user_id}},
            {"$project": {"team_value": {"$ifNull": [{"$sum": "$selected_cards.sale_value"}, 0]}}}
        ]
        cursor = cast(AsyncIOMotorLatentCommandCursor, await db.users.aggregate(pipeline))
        result = await cursor.to_list(length=1)
        if not result:
            return None, 0
        
        user_team_value = result[0].get("team_value", 0)

        # Count users with a higher team value
        higher_count_pipeline = [
            {"$project": {"team_value": {"$ifNull": [{"$sum": "$selected_cards.sale_value"}, 0]}}},
            {"$match": {"team_value": {"$gt": user_team_value}}},
            {"$count": "count"}
        ]
        count_cursor = cast(AsyncIOMotorLatentCommandCursor, await db.users.aggregate(higher_count_pipeline))
        count_result = await count_cursor.to_list(length=1)
        higher_count = count_result[0]['count'] if count_result else 0

        return higher_count + 1, user_team_value

    @staticmethod
    @with_database_retry()
    async def get_user_rank_by_atlas_wins(user_id): # type: ignore
        """Get user rank and Atlas wins efficiently."""
        user_data = await db.users.find_one(
            {"user_id": user_id},
            {"activity.atlas_wins": 1}
        )
        if not user_data or not isinstance(user_data, dict) or "activity" not in user_data:
            return None, 0
            
        user_atlas_wins = user_data.get("activity", {}).get("atlas_wins", 0) if isinstance(user_data, dict) else 0
        
        higher_count: Any = await db.users.count_documents({"activity.atlas_wins": {"$gt": user_atlas_wins}})
        
        return int(higher_count) + 1, user_atlas_wins

    @staticmethod
    @with_database_retry()
    async def get_user_rank_by_trivia_wins(user_id): # type: ignore
        """Get user rank and Trivia wins efficiently."""
        user_data = await db.users.find_one(
            {"user_id": user_id},
            {"trivia_correct": 1}
        )
        if not user_data or not isinstance(user_data, dict):
            return None, 0
            
        user_trivia_wins = user_data.get("trivia_correct", 0)
        higher_count: Any = await db.users.count_documents({"trivia_correct": {"$gt": user_trivia_wins}})
        return int(higher_count) + 1, user_trivia_wins

    @staticmethod
    @with_database_retry()
    async def get_user_rank_by_trophies(user_id): # type: ignore
        """Get user rank and trophies efficiently."""
        user_data = await db.users.find_one(
            {"user_id": user_id},
            {"trophies": 1}
        )
        if not user_data:
            return None, 0
        user_trophies = user_data.get("trophies", 0) if isinstance(user_data, dict) else 0
        higher_count: Any = await db.users.count_documents({"trophies": {"$gt": user_trophies}})
        return int(higher_count) + 1, user_trophies

    @staticmethod
    @with_database_retry()
    async def get_top_users_by_ring_wins(limit=10): # type: ignore
        """Get top users by ring wins directly from the database."""
        cursor = cast(AsyncIOMotorCursor, await db.users.find(
            {},
            {"user_id": 1, "activity.ring_wins": 1}
        )).sort("activity.ring_wins", -1).limit(limit)
        return await cursor.to_list(length=limit)

    @staticmethod
    @with_database_retry()
    async def get_user_rank_by_ring_wins(user_id): # type: ignore
        """Get user rank and ring wins efficiently."""
        user_data = await db.users.find_one(
            {"user_id": user_id},
            {"activity.ring_wins": 1}
        )
        if not user_data or not isinstance(user_data, dict) or "activity" not in user_data:
            return None, 0

        user_ring_wins = user_data.get("activity", {}).get("ring_wins", 0) if isinstance(user_data, dict) else 0

        higher_count: Any = await db.users.count_documents({"activity.ring_wins": {"$gt": user_ring_wins}})

        return int(higher_count) + 1, user_ring_wins

class Leaderboard(commands.Cog):
    # Define the command group as a class attribute
    leaderboard_group = app_commands.Group(name="leaderboard", description="View various leaderboards")

    def __init__(self, bot: commands.Bot):
        self.bot = bot

        self.cached_top_users = None
        self.cached_total_users = 0
        self.last_cache_time = 0
        self.cache_lock = asyncio.Lock()
        # Cache Discord usernames to reduce API calls
        self.username_cache = {}
        self.username_cache_expiry = {}
        self.username_cache_duration = 3600

    def _format_username(self, username: str, max_length: int = 15) -> str:
        """Helper to format username with consistent padding and truncation."""
        if len(username) <= max_length:
            return username.ljust(max_length)
        else:
            if max_length < 3:
                return "." * max_length
            return username[:max_length - 3] + "..."

    async def get_username(self, user_id, interaction):
        """Get username with caching to reduce Discord API calls"""
        current_time = datetime.now().timestamp()
        
        # Check if username is cached and not expired
        if user_id in self.username_cache and current_time < self.username_cache_expiry.get(user_id, 0):
            return self.username_cache[user_id]
            
        try:
            # Fetch username from Discord
            user = await interaction.client.fetch_user(int(user_id))
            username = user.name[:15]
            
            # Cache the username
            self.username_cache[user_id] = username
            self.username_cache_expiry[user_id] = current_time + self.username_cache_duration
            
            return username
        except Exception as e:
            logger.warning(f"Error fetching username for {user_id}: {e}")
            return "Unknown User"

    async def refresh_leaderboard_cache(self):
        """Refresh the cached leaderboard data"""
        try:
            logger.info("Refreshing leaderboard cache")
            self.cached_top_users = await LeaderboardDatabaseService.get_top_users(10)
            self.cached_total_users = await LeaderboardDatabaseService.get_total_users()
            self.last_cache_time = asyncio.get_event_loop().time()
            logger.info(f"Leaderboard cache refreshed with {len(self.cached_top_users)} top users")
        except Exception as e:
            logger.error(f"Error refreshing leaderboard cache: {e}")
            logger.error(traceback.format_exc())

    async def get_cached_data(self):
        """Get leaderboard data with efficient caching"""
        current_time = asyncio.get_event_loop().time()
        
        async with self.cache_lock:
            # If cache is valid, return it
            if (self.cached_top_users is not None and 
                current_time - self.last_cache_time < LB_CACHE_DURATION):
                logger.debug("Using cached leaderboard")
                return self.cached_top_users, self.cached_total_users
            
            # Otherwise, refresh the cache
            await self.refresh_leaderboard_cache()
            return self.cached_top_users, self.cached_total_users

    @leaderboard_group.command(name="balance", description="Show the balance leaderboard")
    async def balance(self, interaction: discord.Interaction):
        user_id = str(interaction.user.id)
        
        try:
            # Rate limit check
            if not await check_rate_limit(user_id, "leaderboard_balance", 1, COMMAND_COOLDOWN):
                await interaction.response.send_message(
                    f"Please wait before using this command again.",
                    ephemeral=True
                )
                logger.warning(f"Rate limit hit for user {user_id} on leaderboard command")
                return
                
            await interaction.response.defer(thinking=True)

            user_data = await LeaderboardDatabaseService.get_user_data(user_id)

            if not user_data:
                await interaction.followup.send(
                    "You don't have an account. Please use the `/reset` command to create one.",
                    ephemeral=True
                )
                logger.info(f"User {user_id} attempted to view leaderboard without an account")
                return

            try:
                top_users, total_users = await self.get_cached_data()
                
                if not top_users:
                    await interaction.followup.send(
                        "📊 No users found in the leaderboard! This might be a temporary issue, please try again later.",
                        ephemeral=True
                    )
                    logger.warning("Leaderboard command returned empty user list")
                    return
                
                user_rank, user_balance = await LeaderboardDatabaseService.get_user_rank(user_id)
                
                leaderboard_text = "`Top 10 Richest Players`\n```yaml\n"

                leaderboard_text += "Rank | Owner           |     Balance\n"
                leaderboard_text += "-----+-----------------+------------\n"

                for index, user_data in enumerate(top_users):
                    try:
                        raw_username = await self.get_username(user_data["user_id"], interaction)
                        
                        formatted_username = self._format_username(raw_username, 15)
                        
                        balance = user_data.get('balance', 0)
                        balance_str = f"{balance:,}".rjust(11)
                        
                        rank_display = f"{index + 1}".ljust(4)
                        
                        leaderboard_text += f"{rank_display} | {formatted_username} | {balance_str}\n"
                            
                    except Exception as e:
                        logger.error(f"Error processing leaderboard entry {user_data['user_id']}: {e}")
                        logger.error(traceback.format_exc())
                        continue

                leaderboard_text += "```\n"

                is_user_in_top10 = any(u.get("user_id") == user_id for u in top_users)
                if not is_user_in_top10 and user_rank:
                    leaderboard_text += f"`{' '*16}📍 Your Rank{' '*16}`\n```yaml\n"
                    
                    try:
                        user_display_name = interaction.user.name
                        formatted_user = self._format_username(user_display_name, 15)
                        user_balance_str = f"{user_balance:,}".rjust(11)
                        user_rank_str = f"{user_rank}".ljust(4)
                        
                        leaderboard_text += f"{user_rank_str} | {formatted_user} | {user_balance_str}\n"
                    except Exception as e:
                        logger.error(f"Error adding user rank to leaderboard: {e}")
                        formatted_unknown = self._format_username("Unknown", 15)
                        user_balance_str = f"{user_balance:,}".rjust(11)
                        user_rank_str = f"{user_rank}".ljust(4)
                        leaderboard_text += f"{user_rank_str} | {formatted_unknown} | {user_balance_str}\n"
                    
                    leaderboard_text += "```"

                embed = discord.Embed(
                    title= "`🏆 Balance Leaderboard`",
                    description=leaderboard_text,
                    color=discord.Color.gold()
                )

                embed.set_footer(text=f"Total Users: {total_users}")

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

    @leaderboard_group.command(name="streak", description="Show the battle streak leaderboard")
    async def streak(self, interaction: discord.Interaction):
        user_id = str(interaction.user.id)
        
        try:
            # Rate limit check
            if not await check_rate_limit(user_id, "leaderboard_streak", 1, COMMAND_COOLDOWN):
                await interaction.response.send_message(
                    f"Please wait before using this command again.",
                    ephemeral=True
                )
                logger.warning(f"Rate limit hit for user {user_id} on streak leaderboard command")
                return
                
            await interaction.response.defer(thinking=True)

            user_data = await LeaderboardDatabaseService.get_user_data(user_id)
            if not user_data:
                await interaction.followup.send(
                    "You don't have an account. Please use the `/reset` command to create one.",
                    ephemeral=True
                )
                return

            try:
                top_users = await LeaderboardDatabaseService.get_top_users_by_streak(10)
                total_users = await LeaderboardDatabaseService.get_total_users()
                
                if not top_users:
                    await interaction.followup.send("📊 No users found on the streak leaderboard!", ephemeral=True)
                    return
                
                # Get user's rank by streak
                user_rank, user_streak = await self.get_user_rank_by_streak(user_id)
                
                leaderboard_text = "`Top 10 Longest Battle Streaks`\n```yaml\n"
                leaderboard_text += "Rank | Owner           |   Streak\n"
                leaderboard_text += "-----+-----------------+----------\n"

                for index, user_data in enumerate(top_users):
                    try:
                        raw_username = await self.get_username(user_data["user_id"], interaction)
                        formatted_username = self._format_username(raw_username, 15)
                        streak = user_data.get('battle_streak', 0)
                        streak_str = f"{streak}".rjust(9)
                        rank_display = f"{index + 1}".ljust(4)
                        leaderboard_text += f"{rank_display} | {formatted_username} | {streak_str}\n"
                    except Exception as e:
                        logger.error(f"Error processing streak leaderboard entry {user_data['user_id']}: {e}")
                        continue

                leaderboard_text += "```\n"

                is_user_in_top10 = any(u.get("user_id") == user_id for u in top_users)
                if not is_user_in_top10 and user_rank:
                    leaderboard_text += f"`{' '*16}📍 Your Rank{' '*16}`\n```yaml\n"
                    try:
                        user_display_name = interaction.user.name
                        formatted_user = self._format_username(user_display_name, 15)
                        user_streak_str = f"{user_streak}".rjust(9)
                        user_rank_str = f"{user_rank}".ljust(4)
                        leaderboard_text += f"{user_rank_str} | {formatted_user} | {user_streak_str}\n"
                    except Exception as e:
                        logger.error(f"Error adding user rank to streak leaderboard: {e}")
                    leaderboard_text += "```"

                embed = discord.Embed(
                    title="`🔥 Battle Streak Leaderboard`",
                    description=leaderboard_text,
                    color=discord.Color.gold()
                )
                embed.set_footer(text=f"Total Users: {total_users}")

                await interaction.followup.send(embed=embed)
                logger.info(f"User {user_id} viewed streak leaderboard (rank: {user_rank})")

            except Exception as e:
                logger.error(f"Error processing streak leaderboard data: {e}")
                logger.error(traceback.format_exc())
                await interaction.followup.send(
                    "An error occurred while processing the leaderboard data. Please try again.",
                    ephemeral=True
                )

        except Exception as e:
            logger.error(f"Error in streak leaderboard command: {e}")
            logger.error(traceback.format_exc())
            try:
                await interaction.followup.send("An error occurred. Please try again later.", ephemeral=True)
            except:
                pass

    async def get_user_rank_by_streak(self, user_id):
        """Helper to get user rank and streak."""
        user_data = await db.users.find_one({"user_id": user_id}, {"battle_streak": 1})
        if not user_data:
            return None, 0
        user_streak = user_data.get("battle_streak", 0) if isinstance(user_data, dict) else 0
        higher_count: Any = await db.users.count_documents({"battle_streak": {"$gt": user_streak}})
        return int(higher_count) + 1, user_streak

    @leaderboard_group.command(name="team", description="Show the team value leaderboard")
    async def team(self, interaction: discord.Interaction):
        user_id = str(interaction.user.id)
        
        try:
            # Rate limit check
            if not await check_rate_limit(user_id, "leaderboard_team", 1, COMMAND_COOLDOWN):
                await interaction.response.send_message(
                    f"Please wait before using this command again.",
                    ephemeral=True
                )
                logger.warning(f"Rate limit hit for user {user_id} on team leaderboard command")
                return
                
            await interaction.response.defer(thinking=True)

            if not await LeaderboardDatabaseService.get_user_data(user_id):
                await interaction.followup.send(
                    "You don't have an account. Please use the `/reset` command to create one.",
                    ephemeral=True
                )
                return

            top_users = await LeaderboardDatabaseService.get_top_users_by_team_value(10)
            total_users = await LeaderboardDatabaseService.get_total_users()
            
            if not top_users:
                await interaction.followup.send("📊 No users found on the team value leaderboard!", ephemeral=True)
                return
            
            user_rank, user_team_value = await LeaderboardDatabaseService.get_user_rank_by_team_value(user_id)
            
            leaderboard_text = "`Top 10 Most Valuable Teams`\n```yaml\n"
            leaderboard_text += "Rank | Owner           | Team Value\n"
            leaderboard_text += "-----+-----------------+-----------\n"

            for index, user_data in enumerate(top_users):
                raw_username = await self.get_username(user_data["user_id"], interaction)
                formatted_username = self._format_username(raw_username, 15)
                team_value = user_data.get('team_value', 0)
                team_value_str = f"{team_value:,}".rjust(10)
                rank_display = f"{index + 1}".ljust(4)
                leaderboard_text += f"{rank_display} | {formatted_username} | {team_value_str}\n"

            leaderboard_text += "```\n"

            is_user_in_top10 = any(u.get("user_id") == user_id for u in top_users)
            if not is_user_in_top10 and user_rank:
                leaderboard_text += f"`{' '*16}📍 Your Rank{' '*16}`\n```yaml\n"
                user_display_name = interaction.user.name
                formatted_user = self._format_username(user_display_name, 15)
                user_team_value_str = f"{user_team_value:,}".rjust(10)
                user_rank_str = f"{user_rank}".ljust(4)
                leaderboard_text += f"{user_rank_str} | {formatted_user} | {user_team_value_str}\n"
                leaderboard_text += "```"

            embed = discord.Embed(
                title="`💎 Team Value Leaderboard`",
                description=leaderboard_text,
                color=discord.Color.gold()
            )
            embed.set_footer(text=f"Total Users: {total_users}")
            await interaction.followup.send(embed=embed)
        except Exception as e:
            logger.error(f"Error in team leaderboard command: {e}", exc_info=True)
            await interaction.followup.send("An error occurred while showing the leaderboard. Please try again.", ephemeral=True)

    @leaderboard_group.command(name="atlas", description="Show the Atlas wins leaderboard")
    async def atlas(self, interaction: discord.Interaction):
        user_id = str(interaction.user.id)
        
        try:
            # Rate limit check
            if not await check_rate_limit(user_id, "leaderboard_atlas", 1, COMMAND_COOLDOWN):
                await interaction.response.send_message(
                    f"Please wait before using this command again.",
                    ephemeral=True
                )
                logger.warning(f"Rate limit hit for user {user_id} on atlas leaderboard command")
                return
                
            await interaction.response.defer(thinking=True)

            if not await LeaderboardDatabaseService.get_user_data(user_id):
                await interaction.followup.send(
                    "You don't have an account. Please use the `/reset` command to create one.",
                    ephemeral=True
                )
                return

            top_users = await LeaderboardDatabaseService.get_top_users_by_atlas_wins(10)
            total_users = await LeaderboardDatabaseService.get_total_users()
            
            if not top_users:
                await interaction.followup.send("📊 No users found on the Atlas leaderboard! Go play some games to be the first!", ephemeral=True)
                return
            
            user_rank, user_atlas_wins = await LeaderboardDatabaseService.get_user_rank_by_atlas_wins(user_id)
            
            leaderboard_text = "`Top 10 Atlas Champions`\n```yaml\n"
            leaderboard_text += "Rank | Owner           |   Wins\n"
            leaderboard_text += "-----+-----------------+----------\n"

            for index, user_data in enumerate(top_users):
                raw_username = await self.get_username(user_data["user_id"], interaction)
                formatted_username = self._format_username(raw_username, 15)
                wins = user_data.get('activity', {}).get('atlas_wins', 0)
                wins_str = f"{wins}".rjust(9)
                rank_display = f"{index + 1}".ljust(4)
                leaderboard_text += f"{rank_display} | {formatted_username} | {wins_str}\n"

            leaderboard_text += "```\n"

            is_user_in_top10 = any(u.get("user_id") == user_id for u in top_users)
            if not is_user_in_top10 and user_rank:
                leaderboard_text += f"`{' '*16}📍 Your Rank{' '*16}`\n```yaml\n"
                user_display_name = interaction.user.name
                formatted_user = self._format_username(user_display_name, 15)
                user_wins_str = f"{user_atlas_wins}".rjust(9)
                user_rank_str = f"{user_rank}".ljust(4)
                leaderboard_text += f"{user_rank_str} | {formatted_user} | {user_wins_str}\n"
                leaderboard_text += "```"

            embed = discord.Embed(
                title="`🌐 Atlas Wins Leaderboard`",
                description=leaderboard_text,
                color=discord.Color.gold()
            )
            embed.set_footer(text=f"Total Users: {total_users}")
            await interaction.followup.send(embed=embed)
        except Exception as e:
            logger.error(f"Error in atlas leaderboard command: {e}", exc_info=True)
            await interaction.followup.send("An error occurred while showing the leaderboard. Please try again.", ephemeral=True)

    @leaderboard_group.command(name="trophies", description="Show the Ring Match trophy leaderboard.")
    async def trophies(self, interaction: discord.Interaction):
        user_id = str(interaction.user.id)
        
        try:
            # Rate limit check
            if not await check_rate_limit(user_id, "leaderboard_trophies", 1, COMMAND_COOLDOWN):
                await interaction.response.send_message(
                    f"Please wait before using this command again.",
                    ephemeral=True
                )
                logger.warning(f"Rate limit hit for user {user_id} on trophies leaderboard command")
                return
                
            await interaction.response.defer(thinking=True)

            if not await LeaderboardDatabaseService.get_user_data(user_id):
                await interaction.followup.send(
                    "You don't have an account. Please use the `/reset` command to create one.",
                    ephemeral=True
                )
                return

            top_users = await LeaderboardDatabaseService.get_top_users_by_trophies(10)
            total_users = await LeaderboardDatabaseService.get_total_users()
            
            if not top_users:
                await interaction.followup.send("📊 No users found on the trophy leaderboard! Go play some `/ring` matches to be the first!", ephemeral=True)
                return
            
            user_rank, user_trophies = await LeaderboardDatabaseService.get_user_rank_by_trophies(user_id)
            
            leaderboard_text = "`Top 10 Players by Trophies`\n```yaml\n"
            leaderboard_text += "Rank | Owner      | Trophies  | League\n"
            leaderboard_text += "-----+------------+-----------+-------------\n"

            for index, user_data in enumerate(top_users):
                raw_username = await self.get_username(user_data["user_id"], interaction)
                formatted_username = self._format_username(raw_username, 10)
                trophies = user_data.get('trophies', 0)
                trophies_str = f"{trophies:,}".rjust(9)
                league_name = get_league_info(trophies).get("name", "Unranked")[:15]
                rank_display = f"{index + 1}".ljust(4)
                leaderboard_text += f"{rank_display} | {formatted_username} | {trophies_str} | {league_name}\n"

            leaderboard_text += "```\n"

            is_user_in_top10 = any(u.get("user_id") == user_id for u in top_users)
            if not is_user_in_top10 and user_rank is not None:
                leaderboard_text += f"`{' '*16}📍 Your Rank{' '*16}`\n```yaml\n"
                user_display_name = interaction.user.name
                formatted_user = self._format_username(user_display_name, 10)
                user_trophies_str = f"{user_trophies:,}".rjust(9)
                user_league_name = get_league_info(user_trophies).get("name", "Unranked")[:15]
                user_rank_str = f"{user_rank}".ljust(4)
                leaderboard_text += f"{user_rank_str} | {formatted_user} | {user_trophies_str} | {user_league_name}\n"
                leaderboard_text += "```"

            embed = discord.Embed(
                title="`🏆 Trophy Leaderboard`",
                description=leaderboard_text,
                color=discord.Color.gold()
            )
            embed.set_footer(text=f"Total Users: {total_users}")
            await interaction.followup.send(embed=embed)
        except Exception as e:
            logger.error(f"Error in trophies leaderboard command: {e}", exc_info=True)
            await interaction.followup.send("An error occurred while showing the leaderboard. Please try again.", ephemeral=True)

    @leaderboard_group.command(name="trivia", description="Show the trivia leaderboard.")
    async def trivia(self, interaction: discord.Interaction):
        user_id = str(interaction.user.id)
        
        try:
            if not await check_rate_limit(user_id, "leaderboard_trivia", 1, COMMAND_COOLDOWN):
                await interaction.response.send_message(
                    f"Please wait before using this command again.",
                    ephemeral=True
                )
                return
                
            await interaction.response.defer(thinking=True)

            if not await LeaderboardDatabaseService.get_user_data(user_id):
                await interaction.followup.send(
                    "You don't have an account. Please use the `/reset` command to create one.",
                    ephemeral=True
                )
                return

            top_users = await LeaderboardDatabaseService.get_top_users_by_trivia_wins(10)
            total_users = await LeaderboardDatabaseService.get_total_users()
            
            if not top_users:
                await interaction.followup.send("📊 No users found on the trivia leaderboard! Go play some `/trivia` to be the first!", ephemeral=True)
                return
            
            user_rank, user_trivia_wins = await LeaderboardDatabaseService.get_user_rank_by_trivia_wins(user_id)
            
            leaderboard_text = "`Top 10 Trivia Masters`\n```yaml\n"
            leaderboard_text += "Rank | Owner           | Correct\n"
            leaderboard_text += "-----+-----------------+----------\n"

            for index, user_data in enumerate(top_users):
                raw_username = await self.get_username(user_data["user_id"], interaction)
                formatted_username = self._format_username(raw_username, 15)
                wins = user_data.get('trivia_correct', 0)
                wins_str = f"{wins}".rjust(8)
                rank_display = f"{index + 1}".ljust(4)
                leaderboard_text += f"{rank_display} | {formatted_username} | {wins_str}\n"

            leaderboard_text += "```\n"

            is_user_in_top10 = any(u.get("user_id") == user_id for u in top_users)
            if not is_user_in_top10 and user_rank:
                leaderboard_text += f"`{' '*16}📍 Your Rank{' '*16}`\n```yaml\n"
                user_display_name = interaction.user.name
                formatted_user = self._format_username(user_display_name, 15)
                user_wins_str = f"{user_trivia_wins}".rjust(8)
                user_rank_str = f"{user_rank}".ljust(4)
                leaderboard_text += f"{user_rank_str} | {formatted_user} | {user_wins_str}\n"
                leaderboard_text += "```"

            embed = discord.Embed(title="`🧠 Trivia Leaderboard`", description=leaderboard_text, color=discord.Color.gold())
            embed.set_footer(text=f"Total Users: {total_users}")
            await interaction.followup.send(embed=embed)
        except Exception as e:
            logger.error(f"Error in trivia leaderboard command: {e}", exc_info=True)
            await interaction.followup.send("An error occurred while showing the leaderboard. Please try again.", ephemeral=True)

    @leaderboard_group.command(name="ring", description="Show the Ring Match wins leaderboard.")
    async def ring(self, interaction: discord.Interaction):
        user_id = str(interaction.user.id)

        try:
            if not await check_rate_limit(user_id, "leaderboard_ring", 1, COMMAND_COOLDOWN):
                await interaction.response.send_message(
                    f"Please wait before using this command again.",
                    ephemeral=True
                )
                return

            await interaction.response.defer(thinking=True)

            if not await LeaderboardDatabaseService.get_user_data(user_id):
                await interaction.followup.send(
                    "You don't have an account. Please use the `/reset` command to create one.",
                    ephemeral=True
                )
                return

            top_users = await LeaderboardDatabaseService.get_top_users_by_ring_wins(10)
            total_users = await LeaderboardDatabaseService.get_total_users()

            if not top_users:
                await interaction.followup.send("📊 No users found on the ring wins leaderboard! Go play some `/ring` matches to be the first!", ephemeral=True)
                return

            user_rank, user_ring_wins = await LeaderboardDatabaseService.get_user_rank_by_ring_wins(user_id)

            leaderboard_text = "`Top 10 Ring Champions`\n```yaml\n"
            leaderboard_text += "Rank | Owner           | Wins  | Title\n"
            leaderboard_text += "-----+-----------------+-------+-------------\n"

            for index, user_data in enumerate(top_users):
                raw_username = await self.get_username(user_data["user_id"], interaction)
                formatted_username = self._format_username(raw_username, 15)
                wins = user_data.get('activity', {}).get('ring_wins', 0)
                title_info = get_title(wins)
                title_name = title_info.get('emoji', '') + ' ' + title_info['name'].split(' ', 1)[-1] if ' ' in title_info['name'] else title_info['name']
                wins_str = f"{wins}".rjust(5)
                rank_display = f"{index + 1}".ljust(4)
                leaderboard_text += f"{rank_display} | {formatted_username} | {wins_str} | {title_name[:13]}\n"

            leaderboard_text += "```\n"

            is_user_in_top10 = any(u.get("user_id") == user_id for u in top_users)
            if not is_user_in_top10 and user_rank:
                leaderboard_text += f"`{' '*16}📍 Your Rank{' '*16}`\n```yaml\n"
                user_display_name = interaction.user.name
                formatted_user = self._format_username(user_display_name, 15)
                user_wins_str = f"{user_ring_wins}".rjust(5)
                user_title_info = get_title(user_ring_wins)
                user_title_name = user_title_info.get('emoji', '') + ' ' + user_title_info['name'].split(' ', 1)[-1] if ' ' in user_title_info['name'] else user_title_info['name']
                user_rank_str = f"{user_rank}".ljust(4)
                leaderboard_text += f"{user_rank_str} | {formatted_user} | {user_wins_str} | {user_title_name[:13]}\n"
                leaderboard_text += "```"

            embed = discord.Embed(title="`🥊 Ring Wins Leaderboard`", description=leaderboard_text, color=discord.Color.gold())
            embed.set_footer(text=f"Total Users: {total_users}")
            await interaction.followup.send(embed=embed)
        except Exception as e:
            logger.error(f"Error in ring leaderboard command: {e}", exc_info=True)
            await interaction.followup.send("An error occurred while showing the leaderboard. Please try again.", ephemeral=True)

async def setup(bot):
    await bot.add_cog(Leaderboard(bot))
    logger.info("Leaderboard cog loaded successfully")
