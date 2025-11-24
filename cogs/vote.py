import discord
from discord.ext import commands, tasks
from datetime import datetime, timedelta, UTC
import logging
import asyncio
import random
import os
from typing import Any, Dict, List, Optional, Set, cast
from discord import app_commands
import traceback
from quart import Quart, request
from hypercorn.asyncio import serve
from hypercorn.config import Config
import aiohttp
import pytz
import json
from pymongo.results import UpdateResult
from motor.motor_asyncio import AsyncIOMotorCursor
from config import CARD_INVENTORY_LIMIT, MAX_DROPDOWN_OPTIONS
from bot_grace_utils import get_restart_time
from db import db
from discord.ui import Button, Select, View
from utils import synchronize_selected_cards

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger('vote_cog')
# Get webhook password from environment variable
WEBHOOK_PASSWORD = os.getenv('TOPGG_WEBHOOK_PASSWORD')
WEBHOOK_PATH = os.getenv('TOPGG_WEBHOOK_PATH', '/webhook')

# Constants
VOTE_REWARD_XP = 50
VOTE_REWARD_COINS = 2000
VOTE_STREAK_BONUS_THRESHOLD = 15
VOTE_STREAK_BONUS_XP = 25
VOTE_STREAK_BONUS_COINS = 500
VOTE_COOLDOWN = timedelta(hours=12)
VOTE_LINK = "https://top.gg/bot/1306262106135334993/vote"
DEFAULT_CARD_MOVES = []

# --- Helper Functions ---
def create_card_dict(base_card, card_id, level):
    """Creates a new card dictionary."""
    return {
        "_id": card_id,
        "player_name": base_card["player_name"],
        "ovr": base_card["ovr"],
        "pow": base_card["pow"],
        "tgh": base_card["tgh"],
        "spd": base_card["spd"],
        "cha": base_card["cha"],
        "value": base_card["value"],
        "sale_value": base_card["sale_value"],
        "total_attribute": base_card["total_attribute"],
        "card_image_url": base_card["card_image_url"],
        "card_type": base_card["card_type"],
        "level": level,
        "style": base_card["style"],
        "moves": DEFAULT_CARD_MOVES,
    }

def get_drop_rate(ovr):
    """Determines card drop rate."""
    if 50 <= ovr <= 60: return 0.1
    elif 61 <= ovr <= 69: return 0.1
    elif 70 <= ovr <= 75: return 0.3
    elif 76 <= ovr <= 79: return 0.4
    elif 80 <= ovr <= 82: return 0.09
    elif 83 <= ovr <= 85: return 0.01
    else: return 0

# --- Database Service ---
class VoteDatabaseService:
    @staticmethod
    async def get_user_data(user_id: str):
        return await db.users.find_one({"user_id": user_id})

    @staticmethod
    async def fetch_all_cards():
        cursor = cast(AsyncIOMotorCursor, await db.cards.find())
        return await cursor.to_list(length=None)

    @staticmethod
    async def add_card_to_user(user_id, card_data):
        try:
            user_data = await db.users.find_one({"user_id": user_id})
            existing_cards = user_data.get("cards", []) if isinstance(user_data, dict) else []
            
            next_id = max(int(c.get("_id", 0)) for c in existing_cards) + 1 if existing_cards else 0
            card_data["_id"] = next_id

            all_cards = existing_cards + [card_data]
            sorted_cards = sorted(all_cards, key=lambda x: (-x.get('ovr', 0), x.get('player_name', '').lower()))
            
            for i, card in enumerate(sorted_cards):
                card['_id'] = i

            result = await db.users.update_one(
                {"user_id": user_id},
                {"$set": {"cards": sorted_cards}, "$inc": {"total_cards": 1}},
                upsert=True
            )
            
            await synchronize_selected_cards(user_id, sorted_cards)
            return isinstance(result, UpdateResult) and result.modified_count > 0
        except Exception as e:
            logger.error(f"Error in add_card_to_user for vote: {e}")
            return False

    @staticmethod
    async def update_user_balance(user_id, amount):
        result = await db.users.update_one(
            {"user_id": user_id},
            {"$inc": {"balance": amount}},
            upsert=True
        )
        return isinstance(result, UpdateResult) and result.modified_count > 0

    @staticmethod
    async def replace_card_for_user(user_id, card_to_replace_id, new_card_data):
        try:
            user_data = await db.users.find_one({"user_id": user_id})
            if not isinstance(user_data, dict): return False
            
            existing_cards = user_data.get("cards", []) or []
            new_card_data["_id"] = card_to_replace_id
            
            all_cards = [new_card_data if c["_id"] == card_to_replace_id else c for c in existing_cards]
            sorted_cards = sorted(all_cards, key=lambda x: (-x.get('ovr', 0), x.get('player_name', '').lower()))
            
            for i, card in enumerate(sorted_cards):
                card['_id'] = i
            
            result = await db.users.update_one(
                {"user_id": user_id},
                {"$set": {"cards": sorted_cards}}
            )
            
            await synchronize_selected_cards(user_id, sorted_cards)
            return isinstance(result, UpdateResult) and result.modified_count > 0
        except Exception as e:
            logger.error(f"Error in replace_card_for_user for vote: {e}")
            return False

# --- UI View for Card Reward ---
class VoteCardRewardView(View):
    def __init__(self, card: Dict[str, Any], interaction_user_id: str, user_cards: List[Dict[str, Any]]):
        super().__init__(timeout=120)
        self.card = card
        self.interaction_user_id = interaction_user_id
        valid_user_cards = [c for c in user_cards if c is not None]
        self.user_cards = sorted(valid_user_cards, key=lambda x: x.get('ovr', 0))
        self.message: Optional[discord.Message] = None
        self.action_taken = False

        self.release_button = Button(label="Sell", style=discord.ButtonStyle.danger, emoji="<:sell:1345627441351360574>")
        self.release_button.callback = self.release_callback
        self.add_item(self.release_button)
        
        options = [
            discord.SelectOption(
                label=f"{c['player_name']} (OVR: {c['ovr']})",
                description=f"Level: {c.get('level', 0)}",
                value=str(c['_id'])
            ) for c in self.user_cards
        ]
        
        self.replace_select = Select(
            placeholder="Or replace an existing card...",
            options=options,
            min_values=1,
            max_values=1
        )
        self.replace_select.callback = self.replace_callback
        self.add_item(self.replace_select)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return str(interaction.user.id) == self.interaction_user_id

    async def release_callback(self, interaction: discord.Interaction):
        await interaction.response.defer()
        selling_price = self.card['sale_value']
        success = await VoteDatabaseService.update_user_balance(self.interaction_user_id, selling_price)
        
        if success:
            self.action_taken = True
            await interaction.edit_original_response(
                content=f"You sold **{self.card['player_name']}** for {selling_price:,} <:wcoin:1345744175068352543>.", 
                embed=None, view=None
            )
        else:
            await interaction.edit_original_response(content="Failed to sell the card.", embed=None, view=None)
        self.stop()

    async def replace_callback(self, interaction: discord.Interaction):
        await interaction.response.defer()
        card_id_to_replace = int(self.replace_select.values[0])
        
        replaced_card = next((c for c in self.user_cards if c["_id"] == card_id_to_replace), None)
        if not replaced_card:
            await interaction.edit_original_response(content="Could not find the card to replace.", embed=None, view=None)
            return

        new_card_data = create_card_dict(self.card, 0, 100)
        success = await VoteDatabaseService.replace_card_for_user(self.interaction_user_id, card_id_to_replace, new_card_data)

        if success:
            self.action_taken = True
            await interaction.edit_original_response(
                content=f"You replaced **{replaced_card['player_name']}** with **{self.card['player_name']}**.",
                embed=None, view=None
            )
        else:
            await interaction.edit_original_response(content="Failed to replace the card.", embed=None, view=None)
        self.stop()

    async def on_timeout(self):
        if not self.action_taken and self.message:
            selling_price = self.card['sale_value']
            success = await VoteDatabaseService.update_user_balance(self.interaction_user_id, selling_price)
            if success:
                await self.message.edit(
                    content=f"You took too long to decide. **{self.card['player_name']}** was automatically sold for {selling_price:,} <:wcoin:1345629215088836669>.",
                    embed=None, view=None
                )
            else:
                await self.message.edit(content="Timed out and failed to sell the card.", embed=None, view=None)
            self.stop()

class VoteCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.user_vote_times: Dict[str, datetime] = {}
        self.user_reminders_enabled: Set[str] = set()
        self.user_vote_streaks: Dict[str, int] = {}

        # Caches
        self.cached_top_voters = None
        self.cached_total_voters = 0
        self.last_cache_time = 0
        self.cache_lock = asyncio.Lock()
        self.card_cache: List[Dict[str, Any]] = []
        self.card_cache_last_update: Optional[datetime] = None
        self.card_cache_duration = timedelta(hours=1)
    
    async def cog_load(self):
        """Called when the cog is loaded"""
        await self.load_data()
        self.reminder_check.start()
        self.sync_with_db.start()  # Start periodic DB sync task
        # Start the webhook server
        self.webhook_task = asyncio.create_task(self.run_webhook_server())
        await self.get_cards() # Initial card cache
        logger.info("VoteCog loaded and data initialized")
    
    async def load_data(self):
        """Load vote data from MongoDB"""
        try:
            # Find users with vote_streak field - use proper async method
            cursor = cast(AsyncIOMotorCursor, await db.users.find({"vote_streak": {"$exists": True}}))
            # Use proper to_list method with a length parameter
            users_with_votes = await cursor.to_list(length=None)  # Set a reasonable limit
            
            # Update our in-memory data with DB data
            for user in users_with_votes:
                user_id = user.get("user_id")
                if user_id:
                    # Update vote streak from DB if available
                    if "vote_streak" in user:
                        self.user_vote_streaks[user_id] = user["vote_streak"]
                    
                    # Update last vote time from DB if available
                    if "last_vote_time" in user:
                        self.user_vote_times[user_id] = user["last_vote_time"]
                        
                    # Update reminder settings from DB
                    if "vote_reminders_enabled" in user and user["vote_reminders_enabled"]:
                        self.user_reminders_enabled.add(user_id)
            
            logger.info(f"Synced vote data with MongoDB for {len(users_with_votes)} users")
                
        except Exception as e:
            logger.error(f"Error syncing with MongoDB: {e}")
            logger.error(traceback.format_exc())
    
    def cog_unload(self):
        """Stop tasks when cog is unloaded"""
        self.reminder_check.cancel()
        self.sync_with_db.cancel()
        # Cancel the webhook task when unloading
        if hasattr(self, 'webhook_task'):
            self.webhook_task.cancel()
        logger.info("VoteCog unloaded and tasks cancelled")
    
    async def add_to_inventory(self, user_id: str, xp: int, coins: int):
        """Add rewards to user inventory"""
        try:
            # Update the user's inventory in MongoDB including vote_streak
            streak = self.user_vote_streaks.get(user_id, 0)
            now = datetime.now(UTC)
            
            # Log before update
            logger.info(f"Adding to inventory - User: {user_id}, XP: {xp}, Coins: {coins}, Streak: {streak}")
            
            result = await db.users.update_one(
                {"user_id": user_id},
                {
                    "$inc": {
                        "xp_star": xp,
                        "balance": coins
                    },
                    "$set": {
                        "vote_streak": streak,
                        "last_vote_time": now
                    },
                    "$push": {
                        "transactions": {
                            "type": "vote_reward",
                            "xp": xp,
                            "coins": coins,
                            "streak": streak,
                            "timestamp": now
                        }
                    }
                },
                upsert=True
            )
            
            if isinstance(result, UpdateResult):
                # Log after update
                logger.info(f"DB update result: matched={result.matched_count}, modified={result.modified_count}")
            logger.info(f"Added {xp} XP Stars and {coins} coins to user {user_id}, vote streak: {streak}")
            return True
        except Exception as e:
            logger.error(f"Error adding rewards to user {user_id}: {e}")
            logger.error(traceback.format_exc())
            return False

    async def update_vote_streak(self, user_id: str, now: datetime) -> int:
        """Update user vote streak, handle grace periods, and return the current streak."""
        last_vote = self.user_vote_times.get(user_id)
        current_streak = self.user_vote_streaks.get(user_id, 0)

        # 1. Handle first-time voters
        if not last_vote:
            self.user_vote_streaks[user_id] = 1
            logger.info(f"First vote for user {user_id}, setting streak to 1")
            return 1

        # 2. Ensure timezone awareness for comparison
        if not last_vote.tzinfo:
            last_vote = last_vote.replace(tzinfo=UTC)

        # 3. Check voting window
        time_diff = now - last_vote

        # Voted too soon (within 11 hours), so streak is maintained but not incremented
        if time_diff < timedelta(hours=11):
            logger.info(f"User {user_id} voted too soon ({time_diff.total_seconds() / 3600:.1f} hours), maintaining streak at {current_streak}")
            return current_streak

        # Voted too late (after 24 hours)
        if time_diff > timedelta(hours=24):
            # Check for grace period due to bot restart
            streak_break_time = last_vote + timedelta(hours=24)
            restart_time = await get_restart_time()
            if restart_time and streak_break_time < restart_time < now:
                logger.info(f"Vote streak for user {user_id} preserved due to bot downtime.")
            else:
                # No grace period, reset streak
                self.user_vote_streaks[user_id] = 1
                logger.info(f"Streak reset for user {user_id}: waited {time_diff.total_seconds() / 3600:.1f} hours")
                return 1

        # 4. Voted within the valid window (11-24 hours) or grace period applies, so increment streak
        new_streak = current_streak + 1
        self.user_vote_streaks[user_id] = new_streak
        logger.info(f"User {user_id} vote streak increased to {new_streak}")
        return new_streak
    
    def calculate_rewards(self, user_id: str) -> tuple[int, int]:
        """Calculate rewards based on streak"""
        streak = self.user_vote_streaks.get(user_id, 0)
        bonus_multiplier = streak // VOTE_STREAK_BONUS_THRESHOLD
        
        xp = VOTE_REWARD_XP + (VOTE_STREAK_BONUS_XP * bonus_multiplier)
        coins = VOTE_REWARD_COINS + (VOTE_STREAK_BONUS_COINS * bonus_multiplier)
        
        return xp, coins
    
    # Replaces on_dbl_vote - new method that both webhook and admin test can use
    async def process_vote(self, data):
        """Process a vote regardless of source"""
        dm_failed = False
        try:
            # Ensure user_id is a string
            user_id = str(data["user"])
            logger.info(f"Processing vote from user {user_id}")
            
            # Check if user exists in the database
            user_data = await db.users.find_one({"user_id": user_id})
            if not user_data:
                logger.info(f"User {user_id} voted but doesn't have an account. Skipping reward.")
                return False, dm_failed
            
            # Update streak and vote time
            now = datetime.now(UTC)
            streak = await self.update_vote_streak(user_id, now)
            self.user_vote_times[user_id] = now
            
            # Calculate rewards
            xp, coins = self.calculate_rewards(user_id)
            
            # Give rewards
            success = await self.add_to_inventory(user_id, xp=xp, coins=coins)
            
            if not success:
                logger.error(f"Failed to add rewards for user {user_id}")
                return False, dm_failed
            
            # Create vote confirmation embed
            embed = discord.Embed(
                title="`Thanks for voting for Slam Guru!`",
                description="Your rewards:",
                color=discord.Color.blurple()
            )
            embed.add_field(name="XP Stars", value=f"{xp} <:xpstar:1345629215088836669>", inline=True)
            embed.add_field(name="W Coins", value=f"{coins} <:wcoin:1345744175068352543>", inline=True)
            embed.add_field(name="Vote Streak", value=f"{streak} votes", inline=True)
            
            if streak % VOTE_STREAK_BONUS_THRESHOLD == 0:
                embed.add_field(
                    name="🎯 Streak Bonus!", 
                    value=f"**Congratulations!** You've reached a {streak} vote streak and earned bonus rewards!",
                    inline=False
                )
            
            # Add next vote time with better formatting
            next_vote_time = now + VOTE_COOLDOWN
            embed.add_field(
                name="⏰ Next Vote", 
                value=f"You can vote again <t:{int(next_vote_time.timestamp())}:R>",
                inline=False
            )
            embed.set_footer(text="💡 Pro tip: Enable vote reminders with /reminder to never miss a vote!")
            
            # Send DM
            try:
                user = await self.bot.fetch_user(int(user_id)) # This is already here
                await user.send(embed=embed)
                logger.info(f"Sent vote confirmation to user {user_id}")
            except discord.Forbidden:
                dm_failed = True
                logger.warning(f"Couldn't DM user {user_id} - DMs might be closed")
                # Try to send a temporary message in a channel if available
                try:
                    channel = await user.create_dm()
                    await channel.send("I couldn't send you a DM. Please enable DMs to receive vote rewards and notifications!")
                except:
                    pass
            except Exception as e:
                dm_failed = True
                logger.error(f"Error sending vote confirmation to user {user_id}: {e}")
            
            # --- New Card Drop Logic ---
            try:
                card_to_give = await self.select_random_card()
                if card_to_give:
                    user = await self.bot.fetch_user(int(user_id))
                    # Re-fetch user_data to get the most current card count
                    current_user_data = await VoteDatabaseService.get_user_data(user_id)
                    user_cards = current_user_data.get("cards", []) if isinstance(current_user_data, dict) else []

                    card_embed = discord.Embed(
                        title=f"`Bonus Reward:`{card_to_give['player_name']}",
                        color=discord.Color.gold()
                    )
                    if card_to_give.get("card_image_url"):
                        card_embed.set_image(url=card_to_give["card_image_url"])

                    if len(user_cards) < CARD_INVENTORY_LIMIT:
                        new_card = create_card_dict(card_to_give, 0, 100)
                        await VoteDatabaseService.add_card_to_user(user_id, new_card)
                        card_embed.description = "This card has been added to your collection!"
                        await user.send(embed=card_embed)
                    
                    elif len(user_cards) <= MAX_DROPDOWN_OPTIONS:
                        card_embed.description = "Your inventory is full! You can sell this card for its value or replace an existing card."
                        view = VoteCardRewardView(card_to_give, user_id, user_cards)
                        message = await user.send(embed=card_embed, view=view)
                        view.message = message

                    else: # Auto-sell
                        selling_price = card_to_give['sale_value']
                        await VoteDatabaseService.update_user_balance(user_id, selling_price)
                        card_embed.title="Inventory Full - Card Auto-Sold"
                        card_embed.description=f"Your inventory is over the display limit. The card you received, **{card_to_give['player_name']}**, has been automatically sold for **{selling_price:,}** <:wcoin:1345744175068352543>."
                        await user.send(embed=card_embed)
            except Exception as e:
                logger.error(f"Error giving card reward for vote to user {user_id}: {e}")
                logger.error(traceback.format_exc())

            return True, dm_failed
        except Exception as e:
            logger.error(f"Error processing vote: {e}")
            logger.error(traceback.format_exc())
            return False, True
    
    # For backward compatibility, keep the event listeners but have them call the new process_vote method
    @commands.Cog.listener()
    async def on_dbl_vote(self, data):
        """Handle TopGG vote webhook data"""
        await self.process_vote(data)
    
    @commands.Cog.listener()
    async def on_dbl_test(self, data):
        """Handle test votes from TopGG"""
        await self.process_vote(data)
    
    @app_commands.command(name="vote", description="Vote for Slam Guru on Top.gg and claim rewards!")
    async def vote(self, interaction: discord.Interaction):
        try:
            user_id = str(interaction.user.id)
            now = datetime.now(UTC)
            
            # Fetch user data from MongoDB to ensure we have most up-to-date streak
            user_data = await db.users.find_one({"user_id": user_id})
            
            # Check if user exists in the database
            if not user_data:
                await interaction.response.send_message(
                    "You don't have an account. Please use the `/reset` command to create one.",
                    ephemeral=False
                )
                logger.info(f"User {user_id} attempted to use vote command without an account")
                return
            
            # Get last vote time from either MongoDB or in-memory data
            last_vote = None
            if isinstance(user_data, dict) and "last_vote_time" in user_data:
                last_vote = user_data["last_vote_time"]
                if last_vote and not last_vote.tzinfo:
                    last_vote = last_vote.replace(tzinfo=UTC)
            else:
                last_vote = self.user_vote_times.get(user_id)
                if last_vote and not last_vote.tzinfo:
                    last_vote = last_vote.replace(tzinfo=UTC)
            
            # Get streak info similarly
            streak = user_data.get("vote_streak", 0) if isinstance(user_data, dict) else self.user_vote_streaks.get(user_id, 0)
            
            # Create embed with improved visuals
            embed = discord.Embed(
                title="`🎯 Slam Guru - Vote`",
                description="Support Slam Guru by voting on Top.gg and earn amazing rewards!",
                color=discord.Color.blurple()
            )
            
            # Vote eligibility and cooldown with better formatting
            if last_vote:
                next_vote_time = (last_vote + VOTE_COOLDOWN)
                if not next_vote_time.tzinfo:
                    next_vote_time = next_vote_time.replace(tzinfo=UTC)
                time_left = next_vote_time - now
                
                if time_left.total_seconds() > 0:
                    # Not eligible to vote yet
                    timestamp = int(next_vote_time.timestamp())
                    embed.add_field(
                        name="⏳ Next Vote",
                        value=f"<t:{timestamp}:R> (<t:{timestamp}:f>)",
                        inline=False
                    )
                else:
                    # Eligible to vote now
                    embed.add_field(
                        name="Vote Status",
                        value="✅ You can vote now!",
                        inline=False
                    )
            else:
                # First time voter
                embed.add_field(
                    name="Vote Status",
                    value="✅ You can vote now!",
                    inline=False
                )
            
            # Reward information
            xp, coins = self.calculate_rewards(user_id)
            embed.add_field(name="XP Reward", value=f"{xp} <:xpstar:1345629215088836669>", inline=True)
            embed.add_field(name="Coin Reward", value=f"{coins} <:wcoin:1345744175068352543>", inline=True)
            
            # Vote streak information
            embed.add_field(name="Current Streak", value=f"{streak} votes", inline=True)
            
            if streak > 0:
                next_milestone = ((streak // VOTE_STREAK_BONUS_THRESHOLD) + 1) * VOTE_STREAK_BONUS_THRESHOLD
                votes_needed = next_milestone - streak
                if votes_needed > 0:
                    embed.add_field(
                        name="Next Streak Bonus",
                        value=f"{votes_needed} more votes for bonus rewards!",
                        inline=False
                    )
            
            # Add vote link button
            view = discord.ui.View()
            view.add_item(discord.ui.Button(
                label="Vote", 
                url=VOTE_LINK,
                style=discord.ButtonStyle.link
            ))
            
            # Reminder status
            reminder_status = "Enabled 🔔" if user_id in self.user_reminders_enabled else "Disabled 🔕"
            embed.add_field(
                name="Vote Reminders", 
                value=f"{reminder_status} (Use `/reminder` to toggle)",
                inline=False
            )
            
            # Add warning if streak might be at risk with better formatting
            if last_vote:
                time_since_last_vote = now - last_vote
                if timedelta(hours=12) < time_since_last_vote < timedelta(hours=24):
                    hours_left = 24 - time_since_last_vote.total_seconds() / 3600
                    embed.add_field(
                        name="⚠️ Streak at Risk", 
                        value=f"Vote within `{hours_left:.1f}` hours to maintain your streak!", 
                        inline=True
                    )
            
            # Add footer with user info
            embed.set_footer(
                text=f"Requested by {interaction.user} • Vote regularly to climb the leaderboard!",
                icon_url=interaction.user.display_avatar.url
            )
            
            await interaction.response.send_message(embed=embed, view=view, ephemeral=False)
        except Exception as e:
            logger.error(f"Error in vote command for user {interaction.user.id}: {e}")
            await interaction.response.send_message(
                "An error occurred while processing your vote command. Please try again later.",
                ephemeral=False
            )
    
    @app_commands.command(name="reminder", description="Toggle your vote reminder setting")
    async def reminder(self, interaction: discord.Interaction):
        user_id = str(interaction.user.id)
        
        # Check if user exists in the database
        user_data = await db.users.find_one({"user_id": user_id})
        if not user_data:
            await interaction.response.send_message(
                "You don't have an account. Please use the `/reset` command to create one.",
                ephemeral=False
            )
            logger.info(f"User {user_id} attempted to use reminder command without an account")
            return
        
        # Ensure vote_reminders_enabled field exists
        if isinstance(user_data, dict) and "vote_reminders_enabled" not in user_data:
            # Initialize the field with the default value
            await db.users.update_one(
                {"user_id": user_id},
                {"$set": {"vote_reminders_enabled": True}}
            )
            logger.info(f"Added missing vote_reminders_enabled field for user {user_id}")
            # Add to in-memory set
            self.user_reminders_enabled.add(user_id)
        
        if user_id in self.user_reminders_enabled:
            self.user_reminders_enabled.remove(user_id)
            enabled = False
        else:
            self.user_reminders_enabled.add(user_id)
            enabled = True
        
        # Update reminder setting in MongoDB
        try:
            await db.users.update_one(
                {"user_id": user_id},
                {"$set": {"vote_reminders_enabled": enabled}}
            )
            logger.info(f"Updated vote reminder setting for user {user_id}: {enabled}")
        except Exception as e:
            logger.error(f"Failed to update reminder setting: {e}")
        
        embed = discord.Embed(
            title="`Vote Reminder Settings`",
            description=(
                "🔔 **Vote reminders enabled!**\n"
                "You'll receive a DM when you can vote again."
            ) if enabled else (
                "🔕 **Vote reminders disabled!**\n"
                "You won't receive vote reminder DMs."
            ),
            color=discord.Color.green() if enabled else discord.Color.red()
        )
        
        await interaction.response.send_message(embed=embed, ephemeral=False)
    
    async def get_cards(self) -> List[Dict[str, Any]]:
        if self.card_cache and self.card_cache_last_update and (datetime.now() - self.card_cache_last_update < self.card_cache_duration):
            return self.card_cache
        
        cards = await VoteDatabaseService.fetch_all_cards()
        if cards:
            self.card_cache = cards
            self.card_cache_last_update = datetime.now()
        return self.card_cache

    async def select_random_card(self) -> Optional[Dict[str, Any]]:
        cards = await self.get_cards()
        if not cards: return None
        
        eligible_cards = [card for card in cards if 50 <= card.get('ovr', 0) <= 85]
        if not eligible_cards: return None
        
        weights = [get_drop_rate(card.get('ovr', 0)) for card in eligible_cards]
        if all(w == 0 for w in weights):
            weights = [1] * len(eligible_cards)
            
        return random.choices(eligible_cards, weights=weights, k=1)[0]

    @app_commands.command(name="votestreak", description="Check your current vote streak and stats")
    async def votestreak(self, interaction: discord.Interaction):
        user_id = str(interaction.user.id)
        
        # Check if user exists in the database
        user_data = await db.users.find_one({"user_id": user_id})
        if not user_data:
            await interaction.response.send_message(
                "You don't have an account. Please use the `/reset` command to create one.",
                ephemeral=False
            )
            logger.info(f"User {user_id} attempted to use votestreak command without an account")
            return
        
        # Defer response for longer operations
        await interaction.response.defer(thinking=True, ephemeral=False)
        
        # Ensure vote-related fields exist for this user
        update_fields = {}
        
        if isinstance(user_data, dict) and "vote_streak" not in user_data:
            update_fields["vote_streak"] = 0
            logger.info(f"Added missing vote_streak field for user {user_id}")
        
        if isinstance(user_data, dict) and "last_vote_time" not in user_data:
            update_fields["last_vote_time"] = datetime.now(UTC)
            logger.info(f"Added missing last_vote_time field for user {user_id}")
        
        if update_fields:
            await db.users.update_one(
                {"user_id": user_id},
                {"$set": update_fields}
            )
            logger.info(f"Updated missing vote fields for user {user_id}")
            
            # Get updated user data
            user_data = await db.users.find_one({"user_id": user_id})
            if not user_data:
                # This is an edge case, but good to handle.
                await interaction.followup.send("An error occurred while fetching your updated data. Please try again.", ephemeral=True)
                return
        
        # Get streak from MongoDB if it exists, otherwise fallback to in-memory data
        streak = user_data.get("vote_streak", 0) if isinstance(user_data, dict) else 0
        
        # Get last vote from MongoDB if it exists, otherwise fallback to in-memory data
        last_vote = None
        if isinstance(user_data, dict):
            last_vote = user_data.get("last_vote_time")
            # Ensure last_vote has timezone info
            if last_vote and not last_vote.tzinfo:
                last_vote = last_vote.replace(tzinfo=UTC)
        
        if not last_vote: # Fallback to in-memory if not in DB
            last_vote = self.user_vote_times.get(user_id)
            # Ensure last_vote has timezone info
            if last_vote and not last_vote.tzinfo:
                last_vote = last_vote.replace(tzinfo=UTC)
        
        embed = discord.Embed(
            title="`Vote Streak Stats`",
            color=discord.Color.gold()
        )
        
        embed.add_field(name="Current Streak", value=f"{streak} votes", inline=False)
        
        if streak > 0:
            # Calculate bonus tier and next milestone
            current_tier = streak // VOTE_STREAK_BONUS_THRESHOLD
            next_milestone = (current_tier + 1) * VOTE_STREAK_BONUS_THRESHOLD
            votes_needed = next_milestone - streak
            
            # Current bonus calculation
            xp_bonus = current_tier * VOTE_STREAK_BONUS_XP
            coin_bonus = current_tier * VOTE_STREAK_BONUS_COINS
            
            if current_tier > 0:
                embed.add_field(
                    name="Current Bonus Tier", 
                    value=f"Tier {current_tier}", 
                    inline=True
                )
                embed.add_field(
                    name="Bonus Rewards", 
                    value=f"+{xp_bonus} XP, +{coin_bonus} coins", 
                    inline=True
                )
            
            embed.add_field(
                name="Next Milestone", 
                value=f"{next_milestone} votes ({votes_needed} more)", 
                inline=False
            )
            
            next_xp_bonus = (current_tier + 1) * VOTE_STREAK_BONUS_XP
            next_coin_bonus = (current_tier + 1) * VOTE_STREAK_BONUS_COINS
            
            embed.add_field(
                name="Next Milestone Rewards", 
                value=f"+{next_xp_bonus} XP, +{next_coin_bonus} coins", 
                inline=True
            )
        
        # Last vote information
        if last_vote:
            embed.add_field(
                name="Last Vote", 
                value=f"<t:{int(last_vote.timestamp())}:R> (<t:{int(last_vote.timestamp())}:f>)", 
                inline=False
            )
            
            # Next vote availability
            next_vote_time = last_vote + VOTE_COOLDOWN
            now = datetime.now(UTC)
            
            # Ensure next_vote_time has timezone info
            if not next_vote_time.tzinfo:
                next_vote_time = next_vote_time.replace(tzinfo=UTC)
            
            if next_vote_time <= now:
                embed.add_field(
                    name="Next Vote", 
                    value="✅ Available now!", 
                    inline=True
                )
                
                # Add warning if streak might be at risk (only if within 24 hours)
                time_since_last_vote = now - last_vote
                if timedelta(hours=12) < time_since_last_vote < timedelta(hours=24):
                    hours_left = 24 - time_since_last_vote.total_seconds() / 3600
                    embed.add_field(
                        name="⚠️ Streak at Risk", 
                        value=f"Vote within {hours_left:.1f} hours to maintain your streak!", 
                        inline=True
                    )
            else:
                embed.add_field(
                    name="Next Vote Available", 
                    value=f"<t:{int(next_vote_time.timestamp())}:R> (<t:{int(next_vote_time.timestamp())}:f>)", 
                    inline=True
                )
        else:
            embed.add_field(
                name="Vote Status", 
                value="You haven't voted yet. Vote now to start your streak!", 
                inline=False
            )
        
        # Add vote link button
        view = discord.ui.View()
        view.add_item(discord.ui.Button(
            label="Vote", 
            url=VOTE_LINK,
            style=discord.ButtonStyle.link
        ))
        
        await interaction.followup.send(embed=embed, view=view)
    
    @app_commands.command(name="leaderboard-vote", description="View the top voters leaderboard")
    async def voteleaderboard(self, interaction: discord.Interaction):
        user_id = str(interaction.user.id)
        
        try:
            # Check if the user exists in the database
            user_data = await db.users.find_one({"user_id": user_id})
            if not user_data:
                await interaction.response.send_message(
                    "You don't have an account. Please use the `/reset` command to create one.",
                    ephemeral=False
                )
                logger.info(f"User {user_id} attempted to view vote leaderboard without an account")
                return
                
            # Defer response due to potential database operations
            await interaction.response.defer(thinking=True, ephemeral=False)
            
            # Get cached leaderboard data
            top_voters_db, total_voters = await self.get_cached_leaderboard_data()
            
            if not top_voters_db:
                await interaction.followup.send(
                    "📊 No vote data available yet. Be the first to vote!", 
                    ephemeral=False
                )
                return
            
            # Get user's own rank
            user_vote_streak = user_data.get("vote_streak", 0) if isinstance(user_data, dict) else 0
            higher_rank_count: Any = await db.users.count_documents(
                {"vote_streak": {"$gt": user_vote_streak}}
            )
            user_rank = int(higher_rank_count) + 1 if user_vote_streak > 0 else None

            def format_username(username: str, max_length: int = 15) -> str:
                """Format username with proper length and truncation"""
                if len(username) <= max_length:
                    return username.ljust(max_length)
                else:
                    if max_length < 3:
                        return "." * max_length
                    return username[:max_length - 3] + "..."

            leaderboard_text = "`Top 10 Most Loyal Voters`\n```yaml\n"
            
            # Create header with separators
            leaderboard_text += "Rank | Voter           |      Streak\n"
            leaderboard_text += "-----+-----------------+------------\n"

            # Process top voters
            is_user_in_top10 = False
            
            for index, user_data in enumerate(top_voters_db):
                try:
                    # Get username with Discord API
                    user_id_from_db = user_data["user_id"]
                    if user_id_from_db == user_id:
                        is_user_in_top10 = True
                    try:
                        fetched_user = await self.bot.fetch_user(int(user_id_from_db))
                        raw_username = fetched_user.name
                    except:
                        raw_username = f"User {user_id_from_db}"
                    
                    # Format username with proper truncation and alignment
                    formatted_username = format_username(raw_username, 15)
                    
                    # Format streak with right alignment
                    streak = user_data.get("vote_streak", 0)
                    streak_str = f"{streak:,}".rjust(11)  # Right align streak
                    
                    # Create rank with proper spacing
                    rank_display = f"{index + 1}".ljust(4)  # Left align rank
                    
                    # Add user to leaderboard text with proper formatting
                    leaderboard_text += f"{rank_display} | {formatted_username} | {streak_str}\n"
                    
                except Exception as e:
                    logger.error(f"Error processing leaderboard entry {user_data.get('user_id')}: {e}")
                    continue

            leaderboard_text += "```\n"

            # Add separator and user rank if user is not in top 10 and has voted
            if not is_user_in_top10 and user_rank and user_vote_streak > 0:
                leaderboard_text += f"`{' '*16}📍 Your Rank{' '*16}`\n```yaml\n"
                
                try:
                    # Format user's own data
                    user_display_name = interaction.user.name
                    formatted_user = format_username(user_display_name, 15)
                    user_streak_str = f"{user_vote_streak:,}".rjust(11)
                    user_rank_str = f"{user_rank}".ljust(4)
                    
                    leaderboard_text += f"{user_rank_str} | {formatted_user} | {user_streak_str}\n"
                except Exception as e:
                    logger.error(f"Error adding user rank to leaderboard: {e}")
                    formatted_unknown = format_username("Unknown", 15)
                    user_streak_str = f"{user_vote_streak:,}".rjust(11)
                    user_rank_str = f"{user_rank}".ljust(4)
                    leaderboard_text += f"{user_rank_str} | {formatted_unknown} | {user_streak_str}\n"
                
                leaderboard_text += "```"

            # Create the embed with the complete leaderboard text
            embed = discord.Embed(
                title="`🏆 Vote Streak Leaderboard`",
                description=leaderboard_text,
                color=discord.Color.gold()
            )

            # Add footer with total voters
            embed.set_footer(text=f"Total Voters: {total_voters} | Vote regularly to climb the leaderboard!")

            # Add vote link button
            view = discord.ui.View()
            view.add_item(discord.ui.Button(
                label="Vote", 
                url=VOTE_LINK,
                style=discord.ButtonStyle.link
            ))

            await interaction.followup.send(embed=embed, view=view)
            logger.info(f"User {user_id} viewed vote leaderboard (rank: {user_rank if user_rank else 'N/A'})")

        except Exception as e:
            logger.error(f"Error in voteleaderboard command: {e}")
            logger.error(traceback.format_exc())
            # Handle errors differently based on whether we've already deferred
            try:
                await interaction.followup.send(
                    "An error occurred while showing the vote leaderboard. Please try again.",
                    ephemeral=False
                )
            except:
                try:
                    await interaction.response.send_message(
                        "An error occurred while showing the vote leaderboard. Please try again.",
                        ephemeral=False
                    )
                except:
                    pass
    
    @tasks.loop(minutes=15)
    async def reminder_check(self):
        """Check for users who can vote again and send reminders"""
        now = datetime.now(UTC)
        reminded_users = []
        
        # Keep track of users we've already reminded to avoid duplicate notifications
        if not hasattr(self, '_reminded_users_this_cycle'):
            self._reminded_users_this_cycle = set()
        
        for user_id, last_vote_time in self.user_vote_times.items():
            # Make sure last_vote_time is timezone-aware
            if not last_vote_time.tzinfo:
                last_vote_time = last_vote_time.replace(tzinfo=UTC)
                self.user_vote_times[user_id] = last_vote_time
            
            # Skip if reminders are disabled for this user
            if user_id not in self.user_reminders_enabled:
                continue

            # Skip if we've already reminded this user in this cycle
            if user_id in self._reminded_users_this_cycle:
                continue
            
            # Calculate when the user becomes eligible to vote again
            eligible_time = last_vote_time + VOTE_COOLDOWN
            if not eligible_time.tzinfo:
                eligible_time = eligible_time.replace(tzinfo=UTC)
            
            # Check if user just became eligible to vote (within the last 15 minutes)
            time_since_eligible = now - eligible_time
            
            # Only send reminder if they just became eligible (0 to 15 minutes ago)
            if timedelta(minutes=0) <= time_since_eligible <= timedelta(minutes=15):
                try:
                    user = await self.bot.fetch_user(int(user_id))
                    
                    # Calculate streak information
                    streak = self.user_vote_streaks.get(user_id, 0)
                    xp, coins = self.calculate_rewards(user_id)
                    
                    # Create reminder embed with improved visuals
                    embed = discord.Embed(
                        title="`🔔 Your vote is now ready`",
                        description="You can now vote for Slam Guru again and claim your rewards!",
                        color=discord.Color.blurple()
                    )
                    
                    embed.add_field(name="XP Reward", value=f"{xp} <:xpstar:1345629215088836669>", inline=True)
                    embed.add_field(name="Coin Reward", value=f"{coins} <:wcoin:1345744175068352543>", inline=True)
                    embed.add_field(name="Current Streak", value=f"{streak} votes", inline=True)
                    
                    # Add vote link button
                    view = discord.ui.View()
                    view.add_item(discord.ui.Button(
                        label="Vote", 
                        url=VOTE_LINK,
                        style=discord.ButtonStyle.link
                    ))
                    
                    embed.set_footer(text="💡 Pro tip: Vote regularly to maintain your streak and earn bonus rewards!")
                    
                    await user.send(embed=embed, view=view)
                    reminded_users.append(user_id)
                    self._reminded_users_this_cycle.add(user_id)
                    
                    # Add a small delay between DMs to avoid hitting rate limits
                    await asyncio.sleep(0.5)
                    
                except discord.Forbidden:
                    # Can't DM this user, disable reminders automatically
                    logger.warning(f"Couldn't DM user {user_id}, disabling reminders")
                    if user_id in self.user_reminders_enabled:
                        self.user_reminders_enabled.remove(user_id)
                        # Update database to reflect disabled reminders
                        try:
                            await db.users.update_one(
                                {"user_id": user_id},
                                {"$set": {"vote_reminders_enabled": False}}
                            )
                            channel = await user.create_dm()
                            await channel.send("I couldn't send you a DM. Please enable DMs to receive vote rewards and notifications!")
                        except Exception as db_error:
                            logger.error(f"Failed to update reminder setting in DB for user {user_id}: {db_error}")
                except Exception as e:
                    logger.error(f"Error sending reminder to {user_id}: {e}")
        
        # Clear the reminded users set periodically (every hour) to allow for re-reminders
        # This prevents users from being permanently blocked from reminders
        if not hasattr(self, '_last_clear_time'):
            self._last_clear_time = now
        
        if now - self._last_clear_time >= timedelta(hours=1):
            self._reminded_users_this_cycle.clear()
            self._last_clear_time = now
            logger.info("Cleared reminded users cache")
        
        if reminded_users:
            logger.info(f"Sent vote reminders to {len(reminded_users)} users")
    
    @reminder_check.before_loop
    async def before_reminder_check(self):
        """Wait until the bot is ready before starting the reminder task"""
        await self.bot.wait_until_ready()

    # New task to periodically sync in-memory data with DB
    @tasks.loop(minutes=30)
    async def sync_with_db(self):
        """Periodically sync in-memory data with database for consistency"""
        try:
            logger.info("Starting periodic sync with MongoDB")
            await self.load_data()
            logger.info("Periodic sync with MongoDB completed")
        except Exception as e:
            logger.error(f"Error during periodic sync with MongoDB: {e}")
            logger.error(traceback.format_exc())
    
    @sync_with_db.before_loop
    async def before_sync_with_db(self):
        """Wait until the bot is ready before starting the sync task"""
        await self.bot.wait_until_ready()
        # Wait a bit after startup to prevent immediate sync after load_data in cog_load
        await asyncio.sleep(300)  # Wait 5 minutes after startup

    async def refresh_leaderboard_cache(self):
        """Refresh the cached leaderboard data"""
        try:
            logger.info("Refreshing vote leaderboard cache")
            
            # Use a single aggregation pipeline for better performance
            pipeline = [
                {"$match": {"vote_streak": {"$exists": True}}},
                {"$sort": {"vote_streak": -1}},
                {"$limit": 10}
            ]
            
            # Execute pipeline
            cursor = cast(AsyncIOMotorCursor, await db.users.aggregate(pipeline))
            self.cached_top_voters = await cursor.to_list(length=10)
            
            # Get total count in parallel
            self.cached_total_voters = await db.users.count_documents(
                {"vote_streak": {"$exists": True}}
            )
            
            self.last_cache_time = asyncio.get_event_loop().time()
            logger.info(f"Vote leaderboard cache refreshed with {len(self.cached_top_voters)} top voters")
        except Exception as e:
            logger.error(f"Error refreshing vote leaderboard cache: {e}")
            logger.error(traceback.format_exc())
            raise

    async def get_cached_leaderboard_data(self):
        """Get leaderboard data with efficient caching"""
        cache_duration = 60  # Cache for 60 seconds
        current_time = asyncio.get_event_loop().time()
        
        async with self.cache_lock:
            # If cache is valid, return it
            if (self.cached_top_voters is not None and 
                current_time - self.last_cache_time < cache_duration):
                logger.debug("Using cached vote leaderboard")
                return self.cached_top_voters, self.cached_total_voters
            
            try:
                # Otherwise, refresh the cache
                await self.refresh_leaderboard_cache()
                return self.cached_top_voters, self.cached_total_voters
            except Exception as e:
                logger.error(f"Error refreshing leaderboard cache: {e}")
                logger.error(traceback.format_exc())
                # Return cached data even if expired in case of error
                return self.cached_top_voters or [], self.cached_total_voters or 0

    async def run_webhook_server(self):
        """Run the webhook server to handle Top.gg votes"""
        try:
            app = Quart(__name__)
            
            @app.route("/")
            async def index():
                return {'status': 'online', 'webhook': 'active'}
            
            @app.route(WEBHOOK_PATH, methods=["POST"])
            async def topgg_webhook():
                try:
                    # Verify authorization
                    auth_header = request.headers.get('Authorization')
                    if not auth_header or auth_header != WEBHOOK_PASSWORD:
                        logger.warning("Unauthorized webhook attempt")
                        return {'error': '401 Unauthorized'}, 401
                    
                    # Parse vote data with validation
                    try:
                        data = json.loads(await request.data)
                        if not isinstance(data, dict) or 'user' not in data:
                            raise ValueError("Invalid vote data format")
                        user_id = str(data['user'])
                    except json.JSONDecodeError:
                        logger.error("Invalid JSON in webhook data")
                        return {'error': 'Invalid JSON data'}, 400
                    except ValueError as e:
                        logger.error(f"Invalid vote data: {e}")
                        return {'error': str(e)}, 400
                    
                    # Convert current UTC time to IST
                    ist = pytz.timezone('Asia/Kolkata')
                    current_time = datetime.now(UTC).astimezone(ist).strftime('%I:%M %p, %d %b %Y')
                    
                    # Log the vote
                    logger.info(f"Received vote from user ID: {user_id}")
                    
                    # Make sure data has string user_id
                    data["user"] = user_id
                    
                    # Process the vote
                    success, dm_failed = await self.process_vote(data)
                    
                    if success:
                        # Send notification to Discord webhook
                        await self.send_vote_notification(user_id, current_time, dm_failed=dm_failed)
                        logger.info(f"Successfully processed vote for user {user_id}")
                        return {'status': 'vote logged and processed'}
                    else:
                        logger.error(f"Failed to process vote for user {user_id}")
                        return {'error': 'Vote processing failed'}, 500
                except Exception as e:
                    logger.error(f"Error processing webhook: {e}")
                    logger.error(traceback.format_exc())
                    return {'error': 'Internal server error'}, 500
            
            # Run the webhook server with error handling
            port = int(os.getenv('PORT', 8000))
            logger.info(f"Starting TopGG webhook server on port {port}")

            # Use Hypercorn for a more robust server
            config = Config()
            config.bind = [f"0.0.0.0:{port}"]

            try:
                await serve(app, config)
            except Exception as e:
                logger.error(f"Error starting webhook server: {e}")
                logger.error(traceback.format_exc())
                # You might want to handle restarts more gracefully
                await asyncio.sleep(5)
                self.webhook_task = asyncio.create_task(self.run_webhook_server())
                
        except Exception as e:
            logger.error(f"Error running webhook server: {e}")
            logger.error(traceback.format_exc())

    async def send_vote_notification(self, user_id, timestamp, dm_failed=False):
        """Send a notification to a Discord webhook when someone votes"""
        try:
            # Get user details from Discord API
            try:
                user = await self.bot.fetch_user(int(user_id))
                username = f"{user.name} (ID: {user_id})"
            except:
                username = f"Unknown (ID: {user_id})"
            
            webhook_url = os.getenv('VOTE_NOTIFICATION_WEBHOOK')
            if not webhook_url:
                logger.warning("Vote notification webhook URL not set in environment variables")
                return
            
            description = f"User: `{username}` just voted on top.gg!🎉"
            if dm_failed:
                description += "\n\n**Note:** The user has DMs disabled and did not receive the confirmation message."

            # Prepare webhook embed
            embed = {
                "username": "Vote Notification",
                "embeds": [
                    {
                        "title": "`Thank you for voting 🎉`",
                        "description": description,
                        "color": 0x00ff00,
                        "footer": {"text": f"Time (IST): {timestamp}"}
                    }
                ]
            }
            
            # Send to webhook
            async with aiohttp.ClientSession() as session:
                async with session.post(webhook_url, json=embed) as response:
                    if response.status != 204:
                        logger.error(f"Failed to send webhook notification: {response.status}")
                    else:
                        logger.info(f"Vote notification sent for user {user_id}")
        except Exception as e:
            logger.error(f"Error sending vote notification: {e}")

async def setup(bot):
    """Setup function to add the cog to the bot"""
    # Create and add the cog
    cog = VoteCog(bot)
    await bot.add_cog(cog)
    
    # Don't try to run the webhook during setup, just log that the cog loaded
    logger.info("Vote cog loaded successfully")

# Helper function to run the webhook server
async def run_webhook_server(cog, port):
    """Run the webhook server in a separate task"""
    await cog.topgg_webhook.run(port)
    logger.info(f"TopGG webhook started on port {port}")