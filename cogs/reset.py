import discord
from discord.ext import commands
from discord import app_commands
from db import db
from utilss.bot_utils import with_database_retry, safe_send, check_rate_and_reply, stamped_embed
import logging
import traceback
from datetime import datetime, timezone, timedelta
from pymongo.results import InsertOneResult

logger = logging.getLogger(__name__)

# Constants
DEFAULT_BALANCE = 0
DEFAULT_XP_STARS = 0
COMMAND_COOLDOWN = 60
SUPPORT_SERVER_LINK = "https://discord.gg/x7aBB57726"


class ResetDatabaseService:
    @staticmethod
    @with_database_retry()
    async def check_user_exists(user_id):
        return await db.users.find_one({"user_id": user_id})

    @staticmethod
    @with_database_retry()
    async def create_new_user(user_id):
        now = datetime.now(timezone.utc)
        next_daily_time = now
        
        new_user_data = {
            "user_id": user_id,
            "balance": DEFAULT_BALANCE,
            "xp_star": DEFAULT_XP_STARS,
            "battles_won": 0,
            "battles_lost": 0,
            "battle_streak": 0,
            "total_cards": 0,
            "selected_cards": [],
            "cards": [],
            "next_spin_time": now,
            "next_claim_time": now,
            "next_slots_time": now,
            "daily_streak": 0,
            "next_daily_time": next_daily_time.isoformat(),
            "next_weekly_time": now,
            "next_monthly_time": now,
            "vote_streak": 0,
            "trophies": 0,
            "activity": {
                "atlas_games": 0,
                "atlas_wins": 0
            },            
            "trivia_streak": 0,
            "trivia_correct": 0,
            "trivia_total": 0,
            "last_vote_time": now,
            "vote_reminders_enabled": True,
            "vote_popup_eligible": False,
            "last_vote_reminder_sent": None,
            "created_at": now,
            "claim_history": [],
            "battle_history": [],
            "ring_history": []
        }
        
        result = await db.users.insert_one(new_user_data)
        if isinstance(result, InsertOneResult):
            return result.inserted_id is not None
        return False

class Reset(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="reset", description="Create your player account. For new users only.")
    async def reset(self, interaction: discord.Interaction):
        user_id = str(interaction.user.id)
        if not await check_rate_and_reply(interaction, user_id, "reset", 1, COMMAND_COOLDOWN):
            return
        try:
            # Check if the user already exists in the database
            user_data = await ResetDatabaseService.check_user_exists(user_id)

            if user_data:
                await interaction.response.send_message(
                    "You already have an account. You cannot use the `/reset` command again.",
                    ephemeral=True
                )
                logger.info(f"User {user_id} attempted to reset an existing account")
                return

            # Create a new user document
            success = await ResetDatabaseService.create_new_user(user_id)
            
            if success:
                embed = discord.Embed(
                    title="`🎉 Welcome to Slam Guru! 🎉`",
                    description="Your account has been created successfully! You're now ready to enter the ring!",
                    color=discord.Color.gold()
                )
                embed.add_field(
                    name="`🚀 Join our Community!`",
                    value=f"Join the official [Slam Guru Server]({SUPPORT_SERVER_LINK}) for **Giveaways**, **Rewards**, and updates!",
                    inline=False
                )
                embed.set_thumbnail(url=interaction.user.display_avatar.url)
                embed.set_footer(text="Good luck, wrestler!")
                
                await interaction.response.send_message(embed=embed, ephemeral=True)
                logger.info(f"New account created for user {user_id}")
            else:
                await interaction.response.send_message(
                    "Failed to create your account. Please try again later.",
                    ephemeral=True
                )
                logger.error(f"Failed to create account for user {user_id}")
                
        except Exception as e:
            logger.error(f"Error in reset command: {e}\n{traceback.format_exc()}")
            await safe_send(interaction, "An error occurred. Please try again later.", ephemeral=True)

async def setup(bot):
    await bot.add_cog(Reset(bot))
    logger.info("Reset cog loaded successfully")
