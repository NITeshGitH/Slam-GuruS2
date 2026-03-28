import discord
from discord.ext import commands
from discord import app_commands
from datetime import datetime, timedelta, timezone
import random
import logging
import traceback
import asyncio
from typing import Optional
from functools import wraps
from db import db
from config import check_rate_limit
from utilss.vote_utils import check_and_show_vote_popup

logger = logging.getLogger(__name__)

# Constants
SPIN_COOLDOWN_HOURS = 1
COMMAND_THROTTLE = 5

# Color details with probabilities & rewards
COLORS = [
    ("Red", 0.8, 9, 500, "https://raw.githubusercontent.com/WrestGit/gif/refs/heads/main/RED.gif"),        
    ("Sky Blue", 0.12, 12, 1000, "https://raw.githubusercontent.com/WrestGit/gif/refs/heads/main/SKY%20BLUE.gif"),   
    ("Blue", 0.04, 15, 2500, "https://raw.githubusercontent.com/WrestGit/gif/refs/heads/main/BLUE.gif"),       
    ("Green", 0.03, 18, 5000, "https://raw.githubusercontent.com/WrestGit/gif/refs/heads/main/GREEN.gif"),     
    ("Yellow", 0.006, 25, 10000, "https://raw.githubusercontent.com/WrestGit/gif/refs/heads/main/YELLOW.gif"),    
    ("Purple", 0.004, 60, 20000, "https://raw.githubusercontent.com/WrestGit/gif/refs/heads/main/PURPLE.gif") 
]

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
class SpinDatabaseService:
    @staticmethod
    @with_database_retry()
    async def get_user_data(user_id):
        """Get user data with retry mechanism"""
        return await db.users.find_one({"user_id": user_id})
    
    @staticmethod
    @with_database_retry()
    async def update_user_rewards(user_id, xp_star, wcoins):
        """Update user rewards with retry mechanism"""
        return await db.users.update_one(
            {"user_id": user_id},
            {"$inc": {"xp_star": xp_star, "balance": wcoins}}
        )
    
    @staticmethod
    @with_database_retry()
    async def update_spin_cooldown(user_id, next_spin_time):
        """Update user's next spin time"""
        return await db.users.update_one(
            {"user_id": user_id},
            {"$set": {"next_spin_time": next_spin_time}}
        )

class Spin(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        logger.info("Spin cog initialized")
    
    @app_commands.command(name="spin", description="Spin the wheel to win XP Stars and bonus coins.")
    async def spin(self, interaction: discord.Interaction):
        user_id = str(interaction.user.id)
        now = datetime.now(timezone.utc)
        spinning_msg: Optional[discord.Message] = None
        
        try:
            # Check command throttling
            if not await check_rate_limit(user_id, "spin_throttle", 1, COMMAND_THROTTLE):
                await interaction.response.send_message(
                    f"Please wait before using this command again.",
                    ephemeral=True
                )
                logger.warning(f"Rate limit hit for user {user_id} on spin command throttle")
                return
            
            # First, defer the response to avoid timeout
            await interaction.response.defer(thinking=True)
            
            # Get user data
            try:
                user_data = await SpinDatabaseService.get_user_data(user_id)
            except Exception as e:
                logger.error(f"Error retrieving user data for spin: {e}")
                await interaction.followup.send("An error occurred while retrieving your account data. Please try again later.")
                return
            
            # Check if user exists
            if not user_data:
                await interaction.followup.send("You don't have an account yet! Please create one first.")
                logger.info(f"User {user_id} attempted to spin without an account")
                return
            
            # Check if the user is on cooldown
            next_spin_time = user_data.get("next_spin_time") if isinstance(user_data, dict) else None
            if next_spin_time:
                # Convert to naive datetime if timezone-aware
                if next_spin_time.tzinfo is None:
                    next_spin_time = next_spin_time.replace(tzinfo=timezone.utc)
                
                if now < next_spin_time:
                    remaining = next_spin_time - now
                    minutes, seconds = divmod(int(remaining.total_seconds()), 60)
                    
                    cooldown_embed = discord.Embed(
                        title="Spin Cooldown",
                        description=f"⏳ You must wait **{minutes}m {seconds}s** before spinning again!",
                        color=discord.Color.red()
                    )
                    cooldown_embed.set_thumbnail(url="https://i.imgur.com/Pij3ldK.gif")
                    
                    await interaction.followup.send(embed=cooldown_embed)
                    logger.info(f"User {user_id} attempted to spin while on cooldown")
                    return
            
            # Create a "spinning" animation effect for suspense
            spinning_embed = discord.Embed(
                title="🎡 Spinning...",
                description="Colors flashing by...",
                color=discord.Color.gold()
            )
            spinning_msg = await interaction.followup.send(embed=spinning_embed)
            
            # Add a short delay for suspense
            await asyncio.sleep(2)
            
            # Select a random color based on probabilities
            chosen_color = random.choices(COLORS, weights=[c[1] for c in COLORS])[0]
            
            # Extract the rewards and details
            color_name, _, xp_star, wcoins, color_gif_url = chosen_color
            
            # Set the next spin time (1 hour from now)
            next_spin_time = now + timedelta(hours=SPIN_COOLDOWN_HOURS)
            
            # Try to update the database with rewards and cooldown
            try:
                # Update user's rewards
                await SpinDatabaseService.update_user_rewards(user_id, xp_star, wcoins)
                
                # Update user's next spin time
                await SpinDatabaseService.update_spin_cooldown(user_id, next_spin_time)
                
                logger.info(f"User {user_id} spun and received {color_name}: {xp_star} XP stars, {wcoins} WCoins")
            except Exception as e:
                logger.error(f"Error updating user rewards/cooldown for spin: {e}")
                await interaction.followup.send("An error occurred while updating your rewards. Please contact an administrator.")
                return
            
            # Create embed for results
            result_embed = discord.Embed(
                title=f"🎨 You got {color_name}!",
                color=discord.Color.from_str(self.get_embed_color(color_name))
            )
            
            # Set the appropriate GIF as thumbnail
            result_embed.set_thumbnail(url=color_gif_url)
            
            # Add reward information
            result_embed.add_field(
                name="Rewards", 
                value=f"**{xp_star}** <:xpstar:1345629215088836669>", 
                inline=False
            )
            
            if wcoins > 0:
                result_embed.add_field(
                    name="Bonus", 
                    value=f"**{wcoins:,}** <:wcoin:1345744175068352543>", 
                    inline=False
                )
            
            minutes, seconds = divmod(SPIN_COOLDOWN_HOURS * 3600, 60)
            result_embed.set_footer(text=f"You can spin again in {minutes}m {seconds}s")
        
            if spinning_msg:
                await spinning_msg.edit(embed=result_embed)
            
            await check_and_show_vote_popup(interaction, user_id)
            
        except Exception as e:
            logger.error(f"Unhandled error in spin command: {e}")
            logger.error(traceback.format_exc())
            try:
                await interaction.followup.send("An unexpected error occurred. Please try again later.")
            except:
                pass
    
    def get_embed_color(self, color_name):
        """Convert color name to Discord embed color"""
        color_map = {
            "Red": "#FF0000",
            "Sky Blue": "#87CEEB",
            "Blue": "#0000FF",
            "Green": "#00FF00",
            "Yellow": "#FFFF00",
            "Purple": "#800080"
        }
        return color_map.get(color_name, "#808080")

async def setup(bot):
    await bot.add_cog(Spin(bot))
    logger.info("Spin cog loaded") 
