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
COMMAND_COOLDOWN = 5  # seconds between team command uses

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
class TeamDatabaseService:
    @staticmethod
    @with_database_retry()
    async def get_user_data(user_id):
        """Get user data with retry mechanism"""
        return await users_collection.find_one({"user_id": user_id})

class Team(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="team", description="Show your selected team of WWE superstar cards")
    async def team(self, interaction: discord.Interaction, user: discord.User = None):
        try:
            requesting_user_id = str(interaction.user.id)
            
            # Check rate limit
            if not await check_rate_limit(requesting_user_id, "team", 1, COMMAND_COOLDOWN):
                await interaction.response.send_message(
                    f"Please wait before using this command again.",
                    ephemeral=True
                )
                logger.warning(f"Rate limit hit for user {requesting_user_id} on team command")
                return
                
            # Determine whose team to show
            target_user = user or interaction.user
            target_user_id = str(target_user.id)

            # Check if the user exists in the database
            user_data = await TeamDatabaseService.get_user_data(target_user_id)

            if not user_data:
                message = "This user doesn't have an account yet."
                if target_user.id == interaction.user.id:
                    message = "You don't have an account. Please use the `/reset` command to create one."
                
                await interaction.response.send_message(message, ephemeral=True)
                logger.info(f"Team check failed - no account for user {target_user_id}")
                return

            # Get the selected cards
            selected_cards = user_data.get("selected_cards", None)

            # Create an embed to show the selected team
            embed = discord.Embed(
                title=f"{target_user.display_name}'s Team",
                color=discord.Color.blue()
            )

            if not selected_cards:
                embed.description = "No cards selected. Use the `/select` command to build a team."
                logger.info(f"User {target_user_id} has no cards selected in team")
            else:
                # Sort the selected cards by OVR in descending order
                sorted_cards = sorted(selected_cards, key=lambda x: x.get('ovr', 0), reverse=True)

                # Calculate team average OVR
                if sorted_cards:
                    team_ovr = sum(card.get('ovr', 0) for card in sorted_cards) / len(sorted_cards)
                    embed.add_field(
                        name="Team OVR",
                        value=f"{team_ovr:.2f}",
                        inline=False
                    )

                # If there are selected cards, display their details
                for i, card in enumerate(sorted_cards):
                    # Get card level and moves count for additional info
                    level = card.get('level', 0)
                    moves_count = len([move for move in card.get('moves', []) if move is not None])
                    
                    embed.add_field(
                        name=f"{i+1}. {card.get('player_name', 'Unknown')}",
                        value=f"OVR: **{card.get('ovr', 0)}** | Level: **{level}** | Moves: **{moves_count}/5**\nStyle: **{card.get('style', 'Unknown')}** | Type: **{card.get('card_type', 'Unknown')}**",
                        inline=False
                    )

            await interaction.response.send_message(embed=embed)
            logger.info(f"User {requesting_user_id} viewed team for {target_user_id}")
            
        except Exception as e:
            logger.error(f"Error in team command: {e}")
            logger.error(traceback.format_exc())
            await interaction.response.send_message(
                "An error occurred while processing your request. Please try again later.",
                ephemeral=True
            )

async def setup(bot):
    await bot.add_cog(Team(bot))
    logger.info("Team cog loaded successfully")
