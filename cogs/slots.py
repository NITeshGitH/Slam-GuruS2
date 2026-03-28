import discord
from discord.ext import commands
from discord import app_commands
import random
from datetime import datetime, timedelta, timezone
from pymongo.results import UpdateResult
from db import db
from config import check_rate_limit
import logging
import traceback
import asyncio
from functools import wraps
from utilss.vote_utils import check_and_show_vote_popup

# Set up logging with proper format
logger = logging.getLogger(__name__)

# Constants
SLOTS_COOLDOWN_MINUTES = 30
COMMAND_THROTTLE = 5
MIN_BET = 1
MAX_BET = 3000

# Define emojis and their weights (higher weight = more common)
SLOT_ITEMS = [
    ("🍎", 30, 1.2),
    ("🍊", 25, 1.3),
    ("🍇", 20, 1.5),
    ("🍒", 15, 2.0),
    ("💎", 7, 2.5),
    ("7️⃣", 2, 3.0),
    ("🎰", 1, 5.0)
]

# Create weighted list for random.choices
SLOT_EMOJIS = [item[0] for item in SLOT_ITEMS]
WEIGHTS = [item[1] for item in SLOT_ITEMS]
MULTIPLIERS = {item[0]: item[2] for item in SLOT_ITEMS}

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
class SlotsDatabaseService:
    @staticmethod
    @with_database_retry()
    async def get_user_data(user_id): # type: ignore
        """Get user data with retry mechanism"""
        return await db.users.find_one({"user_id": user_id})
    
    @staticmethod
    @with_database_retry()
    async def update_user_balance(user_id, balance_change: int): # type: ignore
        """Update user's balance atomically using $inc."""
        result = await db.users.update_one(
            {"user_id": user_id},
            {"$inc": {"balance": balance_change}}
        )
        return isinstance(result, UpdateResult) and result.modified_count > 0
    
    @staticmethod
    @with_database_retry()
    async def update_slots_cooldown(user_id, next_slots_time): # type: ignore
        """Update user's next slots time"""
        return await db.users.update_one(
            {"user_id": user_id},
            {"$set": {"next_slots_time": next_slots_time}}
        )

class Slots(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.active_games = set()  # Track active games to prevent race conditions

    @app_commands.command(name="slots", description="Feeling lucky? Play the slots for a chance to win big!")
    @app_commands.describe(bet="Amount to bet (between 1 and 3,000)")
    async def slots(self, interaction: discord.Interaction, bet: int):
        user_id = str(interaction.user.id)
        
        try:
            # Check command throttling
            if not await check_rate_limit(user_id, "slots_throttle", 1, COMMAND_THROTTLE):
                await interaction.response.send_message(
                    f"Please wait before using this command again.",
                    ephemeral=True
                )
                logger.warning(f"Rate limit hit for user {user_id} on slots command throttle")
                return
                
            # Check if user already has an active slots game
            if user_id in self.active_games:
                await interaction.response.send_message(
                    "You already have an active slots game in progress!",
                    ephemeral=True
                )
                logger.warning(f"User {user_id} attempted to start multiple slots games")
                return
                
            current_time = datetime.now(timezone.utc)
            user_data = await SlotsDatabaseService.get_user_data(user_id)
            
            # Check cooldown
            next_slots_time = user_data.get("next_slots_time") if isinstance(user_data, dict) else None
            if next_slots_time:
                if next_slots_time.tzinfo is None:
                    next_slots_time = next_slots_time.replace(tzinfo=timezone.utc)

                if current_time < next_slots_time:
                    remaining = next_slots_time - current_time
                    minutes = int(remaining.total_seconds() / 60)
                    seconds = int(remaining.total_seconds() % 60)
                    
                    cooldown_embed = discord.Embed(
                        title="Slots Cooldown",
                        description=f"You need to wait **{minutes}m {seconds}s** before using slots again!",
                        color=discord.Color.red()
                    )
                    cooldown_embed.set_thumbnail(url="https://i.imgur.com/Pij3ldK.gif") # type: ignore
                    await interaction.followup.send(embed=cooldown_embed)
                    logger.info(f"User {user_id} attempted to use slots on cooldown, {minutes}m {seconds}s remaining")
                    return
            
            # Validate bet amount
            if not MIN_BET <= bet <= MAX_BET:
                await interaction.response.send_message(
                    f"Bet amount must be between {MIN_BET:,} and {MAX_BET:,} <:wcoin:1345744175068352543>!",
                    ephemeral=True
                )
                logger.info(f"User {user_id} attempted invalid bet amount: {bet}")
                return
            
            # Add user to active games to prevent concurrent usage
            self.active_games.add(user_id)
            
            try:
                # Get user data
                if not user_data:
                    await interaction.response.send_message(
                        "You don't have an account. Please use the `/reset` command to create one.",
                        ephemeral=True
                    )
                    logger.info(f"User {user_id} attempted to use slots without an account")
                    self.active_games.remove(user_id)  # Remove from active games
                    return
                
                # Check if user has enough balance
                current_balance = user_data.get("balance", 0) if isinstance(user_data, dict) else 0
                if current_balance < bet:
                    await interaction.response.send_message(
                        f"You don't have enough coins for this bet! You need {bet:,} <:wcoin:1345744175068352543> but have {current_balance:,}.",
                        ephemeral=True
                    )
                    logger.info(f"User {user_id} attempted slots with insufficient balance: {current_balance} < {bet}")
                    self.active_games.remove(user_id)  # Remove from active games
                    return
                
                # Generate slots result using weighted random choice
                slots_result = [random.choices(SLOT_EMOJIS, weights=WEIGHTS, k=1)[0] for _ in range(3)]
                
                # Calculate winnings with adjusted probabilities
                won = False
                multiplier = 0
                
                if all(slot == slots_result[0] for slot in slots_result):  # All three match (rare)
                    won = True
                    multiplier = MULTIPLIERS[slots_result[0]]
                elif (slots_result.count(slots_result[0]) == 2 or slots_result.count(slots_result[1]) == 2):  # Two match (more common)
                    won = True
                    matching_symbol = slots_result[0] if slots_result.count(slots_result[0]) == 2 else slots_result[1]
                    multiplier = MULTIPLIERS[matching_symbol] * 0.5
                
                # Calculate winnings
                winnings = int(bet * multiplier) if won else 0
                
                # Calculate the net change in balance (winnings - bet)
                balance_change = winnings - bet
                new_balance = current_balance + balance_change
                
                # Update user's balance
                success = await SlotsDatabaseService.update_user_balance(user_id, balance_change)
                
                if not success:
                    await interaction.response.send_message(
                        "There was an error updating your balance. Please try again later.",
                        ephemeral=True
                    )
                    logger.error(f"Failed to update balance for user {user_id} after slots game")
                    self.active_games.remove(user_id)  # Remove from active games
                    return
                
                # Create embed
                embed = discord.Embed(
                    title="`🎰 Slots Machine`",
                    description="Match 3 symbols for full multiplier\nMatch 2 symbols for half multiplier",
                    color=discord.Color.gold() if won else discord.Color.red()
                )
                
                # Show slots result
                embed.add_field(
                    name="Your Spin",
                    value=f"[ {' | '.join(slots_result)} ]",
                    inline=False
                )
                
                # Show bet and result
                embed.add_field(name="Your Bet", value=f"{bet:,} <:wcoin:1345744175068352543>", inline=True)
                if won:
                    embed.add_field(
                        name="You Won!",
                        value=f"+{winnings:,} <:wcoin:1345744175068352543> (x{multiplier:.1f})",
                        inline=True
                    )
                    logger.info(f"User {user_id} won {winnings:,} coins on slots (bet: {bet:,}, result: {slots_result})")
                else:
                    embed.add_field(
                        name="You Lost!",
                        value=f"-{bet:,} <:wcoin:1345744175068352543>",
                        inline=True
                    )
                    logger.info(f"User {user_id} lost {bet:,} coins on slots (result: {slots_result})")
                
                embed.add_field(
                    name="New Balance",
                    value=f"{new_balance:,} <:wcoin:1345744175068352543>",
                    inline=False
                )
                
                # Add cooldown info
                embed.add_field(
                    name="Cooldown",
                    value=f"You can play again in {SLOTS_COOLDOWN_MINUTES} minutes",
                    inline=False
                )
                
                # Add multiplier info in footer
                multiplier_info = " | ".join([f"{emoji}: x{mult:.1f}" for emoji, mult in MULTIPLIERS.items()])
                embed.set_footer(text=f"Multipliers: {multiplier_info}")
                
                # Add cooldown after successful slot use
                next_spin = current_time + timedelta(minutes=SLOTS_COOLDOWN_MINUTES)
                await SlotsDatabaseService.update_slots_cooldown(user_id, next_spin)
                
                await interaction.response.send_message(embed=embed)
                await check_and_show_vote_popup(interaction, user_id)
                
            finally:
                # Always remove from active games when done
                if user_id in self.active_games:
                    self.active_games.remove(user_id)
                
        except Exception as e:
            # Remove from active games in case of error
            if user_id in self.active_games:
                self.active_games.remove(user_id)
                
            logger.error(f"Error in slots command: {e}")
            logger.error(traceback.format_exc())
            await interaction.response.send_message(
                "An error occurred while processing your slots game. Please try again later.",
                ephemeral=True
            )

async def setup(bot):
    await bot.add_cog(Slots(bot))
    logger.info("Slots cog loaded successfully")
