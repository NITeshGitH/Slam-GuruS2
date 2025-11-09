import discord
from discord.ext import commands
from discord import app_commands
import asyncio
import random
import logging
import time
from typing import Dict, List, Optional, Set
from db import db
from trivia_questions import TRIVIA_QUESTIONS
from utilss.checks import check_maintenance
from utilss.history import log_claim_action

# --- Configuration ---
logger = logging.getLogger(__name__)
TRIVIA_TIMEOUT_SECONDS = 20  # Time until the question expires
REWARD_COINS = 500  # Base coins for a correct answer


# --- Database Service ---
class TriviaDatabaseService:
    @staticmethod
    async def award_coins(user_id: int) -> Optional[int]:
        """Calculates reward based on streak, awards coins, and returns the reward amount."""
        try: # type: ignore
            user_data = await db.users.find_one({"user_id": str(user_id)})
            streak = user_data.get("trivia_streak", 0) if isinstance(user_data, dict) else 0
            
            # Calculate reward
            reward = REWARD_COINS
            if streak > 5:
                reward //= 2

            # Update DB # type: ignore
            await db.users.update_one(
                {"user_id": str(user_id)},
                {"$inc": {"balance": reward, "trivia_correct": 1, "trivia_total": 1, "trivia_streak": 1}},
                upsert=True
            )
            logger.info(f"Awarded {reward} coins to user {user_id} for winning trivia.")
            return reward
        except Exception as e:
            logger.error(f"Failed to award trivia coins to user {user_id}: {e}")
            return None
            
    @staticmethod
    async def record_incorrect_answer(user_id: int):
        """Updates stats for an incorrect answer and resets streak."""
        try: # type: ignore
            await db.users.update_one(
                {"user_id": str(user_id)},
                {
                    "$inc": {"trivia_total": 1},
                    "$set": {"trivia_streak": 0}
                },
                upsert=True
            )
        except Exception as e:
            logger.error(f"Failed to record incorrect answer for user {user_id}: {e}")


# --- Trivia View ---
class TriviaView(discord.ui.View):
    """A view that displays trivia questions with buttons for answers."""

    def __init__(self, question_data: Dict, cog_instance):
        super().__init__(timeout=TRIVIA_TIMEOUT_SECONDS)
        self.question_data = question_data
        self.cog = cog_instance
        self.winner = None
        self.message: Optional[discord.Message] = None
        self.answered_users: Set[int] = set()

        for option in self.question_data["options"]:
            button = discord.ui.Button(label=option, style=discord.ButtonStyle.secondary, custom_id=option)
            button.callback = self.button_callback
            self.add_item(button)

    def _cleanup_game_state(self):
        """Removes the game from the active list and sets the channel cooldown."""
        if not self.message: return
        channel_id = self.message.channel.id
        if channel_id in self.cog.active_trivia:
            self.cog.active_trivia.remove(channel_id)
        self.cog.channel_cooldowns[channel_id] = time.time()

    async def button_callback(self, interaction: discord.Interaction):
        if interaction.user.bot:
            return
            
        if self.winner:
            await interaction.response.send_message("Someone has already answered this question!", ephemeral=True)
            return

        if interaction.user.id in self.answered_users:
            await interaction.response.send_message("You've already attempted this question!", ephemeral=True)
            return
            
        self.answered_users.add(interaction.user.id)

        # Safely access interaction data to prevent type errors
        data = interaction.data
        if not data or not isinstance(data, dict):
            return
        button_label = data.get("custom_id")
        if not button_label:
            return
            
        is_correct = (button_label == self.question_data["correct_answer"])

        if is_correct:
            self.winner = interaction.user
            reward = await TriviaDatabaseService.award_coins(self.winner.id)

            # Log the trivia win
            await log_claim_action(str(self.winner.id), f"Won {reward} coins from trivia")

            if reward is None:
                await interaction.response.send_message("An error occurred while awarding your prize. Please contact an admin.", ephemeral=True)
                return
            
            result_embed = discord.Embed(
                title="`✅ Correct!`",
                description=f"**{self.winner.mention}** was the first to answer correctly and wins **{reward}** coins!",
                color=discord.Color.green()
            )
            result_embed.add_field(name="Question", value=f"**{self.question_data['question']}**", inline=False)
            result_embed.add_field(name="Correct Answer", value=f"`{self.question_data['correct_answer']}`", inline=False)
            
            for item in self.children:
                if isinstance(item, (discord.ui.Button, discord.ui.Select)):
                    item.disabled = True
            
            await interaction.response.edit_message(embed=result_embed, view=self)
            self._cleanup_game_state()
            self.stop() # Stop the view from listening for more interactions
        else:
            await TriviaDatabaseService.record_incorrect_answer(interaction.user.id)
            await interaction.response.send_message("❌ That's not the right answer. Try again!", ephemeral=True)
            
    async def on_timeout(self):
        if not self.winner:
            timeout_embed = discord.Embed(
                title="`⏰ Time's Up!`",
                description="Nobody answered correctly in time.",
                color=discord.Color.dark_grey()
            )
            timeout_embed.add_field(name="Question", value=f"**{self.question_data['question']}**", inline=False)
            timeout_embed.add_field(name="Correct Answer was", value=f"`{self.question_data['correct_answer']}`", inline=False)
            
            for item in self.children:
                if isinstance(item, (discord.ui.Button, discord.ui.Select)):
                    item.disabled = True
            
            if hasattr(self, 'message') and self.message:
                await self.message.edit(embed=timeout_embed, view=self)
        
        self._cleanup_game_state()


# --- Trivia Cog ---
class Trivia(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.active_trivia: Set[int] = set()
        self.user_cooldowns: Dict[int, float] = {}
        self.channel_cooldowns: Dict[int, float] = {}
        self.SERVER_COOLDOWN = 30 # This is now a post-game cooldown
        self.USER_COOLDOWN = 300
    @app_commands.command(name="trivia", description="Test your wrestling knowledge and win coins!")
    @check_maintenance()
    async def trivia(self, interaction: discord.Interaction):
        """Starts a trivia game in the channel."""
        if not interaction.channel_id:
            await interaction.response.send_message("This command can only be used in a channel.", ephemeral=True)
            logger.warning("Trivia command used in a context without a channel_id.")
            return

        current_time = time.time()
        
        # Channel Cooldown Check
        if interaction.channel_id in self.channel_cooldowns:
            remaining = self.SERVER_COOLDOWN - (current_time - self.channel_cooldowns[interaction.channel_id])
            if remaining > 0:
                await interaction.response.send_message(
                    f"A trivia game just ended. Try again in **{int(remaining)}** seconds.",
                    ephemeral=True
                )
                return

        # User Cooldown Check
        if interaction.user.id in self.user_cooldowns:
            remaining = self.USER_COOLDOWN - (current_time - self.user_cooldowns[interaction.user.id])
            if remaining > 0:
                await interaction.response.send_message(
                    f"Personal cooldown active. Try again in **{int(remaining // 60)}m {int(remaining % 60)}s**.",
                    ephemeral=True
                )
                return

        if interaction.channel_id in self.active_trivia:
            await interaction.response.send_message(
                "**A trivia question is already active in this channel!**",
                ephemeral=True
            )
            return

        # Set new user cooldown
        self.user_cooldowns[interaction.user.id] = current_time

        question_data = random.choice(TRIVIA_QUESTIONS)
        
        embed = discord.Embed(
            title="`🧠 Wrestling Trivia! 🧠`",
            description=f"**{question_data['question']}**\n\n_First person to answer correctly wins coins!_",
            color=discord.Color.purple()
        )
        embed.set_footer(text=f"You have {TRIVIA_TIMEOUT_SECONDS} seconds to answer.")
        
        view = TriviaView(question_data, self)
        await interaction.response.send_message(embed=embed, view=view)
        
        self.active_trivia.add(interaction.channel_id)
        message = await interaction.original_response()
        view.message = message

async def setup(bot: commands.Bot):
    await bot.add_cog(Trivia(bot))
    logger.info("Trivia cog loaded successfully")