import discord
from discord.ext import commands
from discord import app_commands
from datetime import datetime, timedelta, timezone
import logging
import traceback
import asyncio
import random
from functools import wraps
from typing import Optional, List, Dict, Any, cast
from motor.motor_asyncio import AsyncIOMotorCursor
from pymongo.results import UpdateResult
from discord.ui import Button, View, Select
from db import db
from config import check_rate_limit, CARD_INVENTORY_LIMIT, SUPPORT_SERVER_LINK
from utils import synchronize_selected_cards
from utilss.history import log_claim_action
from utilss.checks import check_maintenance
from utilss.vote_utils import check_and_show_vote_popup

logger = logging.getLogger(__name__)

# Constants
DAILY_COOLDOWN_HOURS = 24
COMMAND_THROTTLE = 5
STREAK_BREAK_HOURS = DAILY_COOLDOWN_HOURS * 2
DAILY_REWARD_COINS = 5000
DAILY_REWARD_XP = 10
DEFAULT_CARD_MOVES = []
WEEKLY_COOLDOWN_DAYS = 7
MONTHLY_COOLDOWN_DAYS = 30
WEEKLY_REWARD_OVR = 84
MONTHLY_REWARD_OVR = 85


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

from bot_grace_utils import get_restart_time


# Database service class
class DailyDatabaseService:
    @staticmethod
    @with_database_retry()
    async def get_user_data(user_id): # type: ignore
        """Get user data with retry mechanism"""
        return await db.users.find_one({"user_id": user_id})
    
    @staticmethod
    @with_database_retry()
    async def update_user_rewards(user_id, xp_star, wcoins): # type: ignore
        """Update user rewards with retry mechanism"""
        return await db.users.update_one(
            {"user_id": user_id},
            {"$inc": {"xp_star": xp_star, "balance": wcoins}}
        )
    
    @staticmethod
    @with_database_retry()
    async def update_user_balance(user_id, amount): # type: ignore
        """Update user's balance"""
        result = await db.users.update_one(
            {"user_id": user_id},
            {"$inc": {"balance": amount}},
            upsert=True
        )
        return isinstance(result, UpdateResult) and result.modified_count > 0
    
    @staticmethod
    @with_database_retry()
    async def update_daily_cooldown(user_id, next_daily_time, streak): # type: ignore
        """Update user's next daily time and streak"""
        return await db.users.update_one(
            {"user_id": user_id},
            {"$set": {"next_daily_time": next_daily_time, "daily_streak": streak}}
        )
    
    @staticmethod
    @with_database_retry()
    async def fetch_cards_by_ovr_range(min_ovr, max_ovr): # type: ignore
        """Fetch cards within the specified OVR range"""
        cursor = cast(AsyncIOMotorCursor, await db.cards.find({
            "ovr": {"$gte": min_ovr, "$lte": max_ovr}
        }))
        return await cursor.to_list(length=None)
    
    @staticmethod
    @with_database_retry()
    async def add_card_to_user(user_id, card_data): # type: ignore
        """Add a card to user's collection and sort by OVR"""
        try:
            # First get the current cards
            user_data = await db.users.find_one({"user_id": user_id})
            existing_cards = user_data.get("cards", []) if isinstance(user_data, dict) else []
            
            # Add new card and sort all cards by OVR in descending order
            existing_cards.append(card_data)
            sorted_cards = sorted(existing_cards, key=lambda x: (-x.get('ovr', 0), x.get('player_name', '').lower()))
            
            # Reassign _id values sequentially
            for i, card in enumerate(sorted_cards):
                card['_id'] = i
            
            # Update with sorted cards
            result = await db.users.update_one(
                {"user_id": user_id},
                {
                    "$set": {"cards": sorted_cards, "total_cards": len(sorted_cards)}
                },
                upsert=True
            )
            
            # Synchronize selected_cards with the updated card IDs
            await synchronize_selected_cards(user_id, sorted_cards)
            
            return isinstance(result, UpdateResult) and result.modified_count > 0
        except Exception as e:
            logger.error(f"Error in add_card_to_user: {e}")
            logger.error(traceback.format_exc())
            return False

class StreakBonusView(View):
    def __init__(self, card: Dict[str, Any], interaction: discord.Interaction, user_cards: List[Dict[str, Any]]):
        super().__init__(timeout=60)
        self.card = card
        self.original_interaction = interaction
        self.claimed = False
        self.sold = False
        self.message: Optional[discord.Message] = None
        self.card_data: Optional[Dict[str, Any]] = None
        self.user_cards = user_cards
        
        # Setup buttons immediately based on inventory
        if len(user_cards) < CARD_INVENTORY_LIMIT:
            self.claim_button = Button(label="Claim", style=discord.ButtonStyle.gray, emoji="<:claim:1345629396215791616>")
            self.claim_button.callback = self.claim_callback
            self.add_item(self.claim_button)
        
        # Always add sell button
        self.sell_button = Button(label="Sell", style=discord.ButtonStyle.gray, emoji="<:sell:1345627441351360574>")
        self.sell_button.callback = self.sell_callback
        self.add_item(self.sell_button)
        
        # If inventory is at/over limit, add replace dropdown
        if len(user_cards) >= CARD_INVENTORY_LIMIT:
            options = []
            sorted_cards = sorted(user_cards, key=lambda x: x.get('ovr', 0))
            for card in sorted_cards[:25]:
                options.append(discord.SelectOption(
                    label=f"{card['player_name']} (OVR: {card['ovr']})",
                    description=f"Level: {card.get('level', 0)}",
                    value=str(card['_id'])
                ))
            
            if options:
                self.replace_select = Select(
                    placeholder="Replace an existing card...",
                    options=options,
                    min_values=1,
                    max_values=1
                )
                self.replace_select.callback = self.replace_callback
                self.add_item(self.replace_select)

    async def claim_callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.original_interaction.user.id:
            await interaction.response.send_message("You cannot claim someone else's card!", ephemeral=True)
            return

        # Disable buttons to prevent multiple clicks
        if hasattr(self, 'claim_button'): self.claim_button.disabled = True
        if hasattr(self, 'sell_button'): self.sell_button.disabled = True
        if hasattr(self, 'replace_select'): self.replace_select.disabled = True
        await interaction.response.edit_message(view=self)

        try:
            user_id = str(interaction.user.id)
            
            # Add the card to the user's collection
            success = await DailyDatabaseService.add_card_to_user(user_id, self.card_data)
            
            if success:
                self.claimed = True
                # Edit the original message to remove the view and show the final state.
                await interaction.edit_original_response(content=f"{interaction.user.mention} has claimed **{self.card['player_name']}**!", view=None)
                logger.info(f"User {user_id} claimed streak bonus card {self.card['player_name']}")
                # Log the claim action
                await log_claim_action(user_id, f"Claimed card: {self.card['player_name']}")
            else:
                await interaction.followup.send(
                    "Failed to claim the card. Please try again.",
                    ephemeral=True
                )
                logger.warning(f"Failed to claim streak bonus card for user {user_id}")

        except Exception as e:
            logger.error(f"Error in claim_callback: {e}")
            logger.error(traceback.format_exc())
            await interaction.followup.send(
                "An error occurred while processing your request. Please try again later.",
                ephemeral=True
            )

    async def on_timeout(self):
        """Handle view timeout. Auto-claim if inventory has space, otherwise auto-sell."""
        if not self.claimed and not self.sold and self.message:
            try:
                user_id = str(self.original_interaction.user.id)
                
                # Check inventory space
                if len(self.user_cards) < CARD_INVENTORY_LIMIT:
                    # Auto-claim the card
                    success = await DailyDatabaseService.add_card_to_user(user_id, self.card_data)
                    
                    if success:
                        self.claimed = True
                        await self.message.edit(
                            content=f"{self.original_interaction.user.mention} has claimed **{self.card['player_name']}** (auto-claimed after timeout)",
                            view=None
                        )
                        logger.info(f"User {user_id} auto-claimed streak bonus card {self.card['player_name']} after timeout")
                        await log_claim_action(user_id, f"Auto-claimed streak bonus card: {self.card['player_name']}")
                    else:
                        await self.message.edit(content=f"The streak bonus for **{self.card['player_name']}** has expired (auto-claim failed).", view=None)
                        logger.warning(f"Failed to auto-claim streak bonus card for user {user_id} after timeout")
                else:
                    # Auto-sell the card
                    selling_price = self.card['sale_value']
                    success = await DailyDatabaseService.update_user_balance(user_id, selling_price)
                    
                    if success:
                        self.sold = True
                        await self.message.edit(
                            content=f"{self.original_interaction.user.mention} has decided to sell **{self.card['player_name']}** (auto-sold after timeout)",
                            view=None
                        )
                        logger.info(f"User {user_id} auto-sold streak bonus card {self.card['player_name']} for {selling_price:,} coins after timeout")
                        await log_claim_action(user_id, f"Auto-sold streak bonus card '{self.card['player_name']}' for {selling_price:,} coins")
                    else:
                        await self.message.edit(content=f"The streak bonus for **{self.card['player_name']}** has expired (auto-sell failed).", view=None)
                        logger.warning(f"Failed to auto-sell streak bonus card for user {user_id} after timeout")
            except discord.NotFound:
                pass  # Message was likely deleted
            except Exception as e:
                logger.error(f"Error in StreakBonusView timeout: {e}")
                logger.error(traceback.format_exc())
    
    async def sell_callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.original_interaction.user.id:
            await interaction.response.send_message("You cannot sell someone else's card!", ephemeral=True)
            return
        
        # Disable buttons to prevent multiple clicks
        if hasattr(self, 'claim_button'): self.claim_button.disabled = True
        if hasattr(self, 'sell_button'): self.sell_button.disabled = True
        if hasattr(self, 'replace_select'): self.replace_select.disabled = True
        await interaction.response.edit_message(view=self)

        try:
            user_id = str(interaction.user.id)
            selling_price = self.card['sale_value']
            
            success = await DailyDatabaseService.update_user_balance(user_id, selling_price)
            
            if success:
                self.sold = True
                # Edit the original message to show the final state
                await interaction.edit_original_response(content=f"{interaction.user.mention} has decided to sell **{self.card['player_name']}** for {selling_price:,} <:wcoin:1345744175068352543>.", view=None)
                logger.info(f"User {user_id} sold streak bonus card {self.card['player_name']}")
                await log_claim_action(user_id, f"Sold card drop '{self.card['player_name']}'")
            else:
                await interaction.followup.send(
                    "Failed to sell the card. Please try again.",
                    ephemeral=True
                )
                logger.warning(f"Failed to sell streak bonus card for user {user_id}")
                
        except Exception as e:
            logger.error(f"Error in sell_callback: {e}")
            logger.error(traceback.format_exc())
            await interaction.followup.send(
                "An error occurred while processing your request. Please try again later.",
                ephemeral=True
            )
    
    async def replace_callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.original_interaction.user.id:
            await interaction.response.send_message("You cannot replace someone else's card!", ephemeral=True)
            return
            
        # Disable buttons to prevent multiple clicks
        if hasattr(self, 'claim_button'): self.claim_button.disabled = True
        if hasattr(self, 'sell_button'): self.sell_button.disabled = True
        if hasattr(self, 'replace_select'): self.replace_select.disabled = True
        await interaction.response.edit_message(view=self)

        try:
            user_id = str(interaction.user.id)
            card_id_to_replace = int(self.replace_select.values[0])
            
            # Find the card being replaced to get its name
            user_data = await DailyDatabaseService.get_user_data(user_id)
            if not user_data:
                await interaction.response.send_message(
                    "Could not find your user data. Please try again.",
                    ephemeral=True
                )
                logger.error(f"Could not find user data for {user_id} in replace_callback.")
                return
            user_cards = user_data.get("cards", []) if isinstance(user_data, dict) else []
            replaced_card = next((card for card in user_cards if int(card.get("_id", -1)) == card_id_to_replace), None)
            
            if not replaced_card:
                await interaction.response.send_message(
                    "Could not find the card you selected. Please try again.",
                    ephemeral=True
                )
                return
            
            replaced_player_name = replaced_card["player_name"]
            
            # Create new card data with the same ID as the replaced card
            new_card_data = create_card_dict(self.card, card_id_to_replace, 100)

            # Replace the card in the list
            existing_cards = [new_card_data if card["_id"] == card_id_to_replace else card for card in user_cards]

            # Sort cards by OVR and name
            sorted_cards = sorted(
                existing_cards,
                key=lambda x: (-x.get('ovr', 0), x.get('player_name', '').lower())
            )

            # Reassign _id values sequentially
            for i, card in enumerate(sorted_cards):
                card['_id'] = i

            # Update user's cards with sorted list
            result = await db.users.update_one(
                {"user_id": user_id},
                {"$set": {"cards": sorted_cards}}
            )

            if isinstance(result, UpdateResult) and result.modified_count > 0:
                self.claimed = True
                # Edit the original message to show the final state
                await interaction.edit_original_response(content=f"{interaction.user.mention} has replaced **{replaced_player_name}** with **{self.card['player_name']}**.", view=None)
                logger.info(f"User {user_id} replaced {replaced_player_name} (ID: {card_id_to_replace}) with {self.card['player_name']}")
                # Log the replace action
                await log_claim_action(user_id, f"Replaced '{replaced_player_name}' with '{self.card['player_name']}'")

                # Synchronize selected_cards with the updated card IDs
                await synchronize_selected_cards(user_id, sorted_cards)
            else:
                await interaction.followup.send(
                    "Failed to add the new card. Please try again.",
                    ephemeral=True
                )
                logger.warning(f"Failed to add replacement card for user {user_id}")
        except Exception as e:
            logger.error(f"Error in replace_callback: {e}")
            logger.error(traceback.format_exc())
            await interaction.followup.send(
                "An error occurred while processing your request. Please try again later.",
                ephemeral=True
            )

class Daily(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.card_cache = []
        self.last_cache_update = None
        self.cache_duration = timedelta(hours=1)
        logger.info("Daily cog initialized")
    
    async def fetch_cards_from_cache(self, min_ovr, max_ovr):
        """Fetch cards from cache or database"""
        current_time = datetime.now()
        
        # If we have a fresh cache, use it
        if self.card_cache and self.last_cache_update and (current_time - self.last_cache_update < self.cache_duration):
            # Filter cards by OVR range from cache
            filtered_cards = [card for card in self.card_cache if min_ovr <= card.get('ovr', 0) <= max_ovr]
            if filtered_cards:
                return filtered_cards
        
        # Otherwise fetch from database
        try:
            cards = await DailyDatabaseService.fetch_cards_by_ovr_range(min_ovr, max_ovr)
            if cards:
                # Update the cache with all fetched cards
                self.card_cache = cards
                self.last_cache_update = current_time
                logger.info(f"Updated card cache with {len(cards)} cards")
                return cards
            return []
        except Exception as e:
            logger.error(f"Error fetching cards: {e}")
            logger.error(traceback.format_exc())
            # Return empty list if error
            return []
    
    async def select_random_card(self, min_ovr, max_ovr):
        """Select a random card within the OVR range"""
        cards = await self.fetch_cards_from_cache(min_ovr, max_ovr)
        
        if not cards:
            logger.error(f"No cards available in range {min_ovr}-{max_ovr}")
            return None
            
        return random.choice(cards)
    
    @app_commands.command(name="daily", description="Claim your daily rewards. Maintain your streak for a special card!")
    @check_maintenance()
    async def daily(self, interaction: discord.Interaction):
        user_id = str(interaction.user.id)
        now = datetime.now(timezone.utc)
        
        try:
            # Check command throttling
            if not await check_rate_limit(user_id, "daily", 1, COMMAND_THROTTLE):
                await interaction.response.send_message(
                    "Please wait a moment before using this command again.",
                    ephemeral=True
                )
                logger.warning(f"Rate limit hit for user {user_id} on daily command")
                return
            
            # Defer response due to potential database operations
            await interaction.response.defer(thinking=True)
            
            # Get user data
            user_data = await DailyDatabaseService.get_user_data(user_id)
            
            if not user_data:
                await interaction.followup.send(
                    "You don't have an account. Please use the `/reset` command to create one.",
                    ephemeral=True
                )
                logger.info(f"User {user_id} attempted to claim daily without an account")
                return
            
            # Check if user can claim daily rewards
            next_daily_time = user_data.get("next_daily_time") if isinstance(user_data, dict) else None
            current_streak = user_data.get("daily_streak", 0) if isinstance(user_data, dict) else 0
            
            if next_daily_time:
                next_daily_dt = datetime.fromisoformat(next_daily_time)
                if next_daily_dt.tzinfo is None:
                    next_daily_dt = next_daily_dt.replace(tzinfo=timezone.utc)
                
                if now < next_daily_dt:
                    time_remaining = next_daily_dt - now
                    total_seconds = int(time_remaining.total_seconds())
                    hours, remainder = divmod(total_seconds, 3600)
                    minutes, seconds = divmod(remainder, 60)
                    
                    cooldown_embed = discord.Embed(
                        title="`Daily Cooldown`",
                        description=f"You can claim your next daily bonus in **{hours}h {minutes}m {seconds}s**.",
                        color=discord.Color.blue()
                    )
                    cooldown_embed.set_thumbnail(url="https://i.imgur.com/Pij3ldK.gif")
                    cooldown_embed.set_footer(text=f"Get an 82+ OVR card for every 7 day streak | Daily Streak: {current_streak}")
                    
                    await interaction.followup.send(embed=cooldown_embed)
                    logger.info(f"User {user_id} attempted to claim daily rewards during cooldown")
                    return
            
            # Calculate streak
            if next_daily_time:
                next_daily_dt = datetime.fromisoformat(next_daily_time)
                if next_daily_dt.tzinfo is None:
                    next_daily_dt = next_daily_dt.replace(tzinfo=timezone.utc)
                last_claim_time = next_daily_dt - timedelta(hours=DAILY_COOLDOWN_HOURS)
                streak_break_time = last_claim_time + timedelta(hours=STREAK_BREAK_HOURS)

                if now > streak_break_time:
                    restart_time = await get_restart_time()
                    # Check if cooldown ended during downtime
                    if restart_time and next_daily_dt < restart_time < now:
                        # Grace period applies. Grant the claim and increment the streak.
                        new_streak = current_streak + 1
                        streak_message = f"Daily Streak: **{new_streak}**"
                    else:
                        # No grace period, reset the streak.
                        new_streak = 1
                        streak_message = "Your daily streak has been reset to **1**."
                else:
                    # Claim is on time, increment streak.
                    new_streak = current_streak + 1
                    streak_message = f"Daily Streak: **{new_streak}**"
            else:
                # First daily claim
                new_streak = 1
                streak_message = "Daily Streak: **1**"
            
            # Set next daily time
            next_daily = now + timedelta(hours=DAILY_COOLDOWN_HOURS)
            
            # Update user data for regular rewards
            await DailyDatabaseService.update_user_rewards(user_id, DAILY_REWARD_XP, DAILY_REWARD_COINS)
            await DailyDatabaseService.update_daily_cooldown(user_id, next_daily.isoformat(), new_streak)

            # Log the daily reward claim
            await log_claim_action(user_id, f"Claimed daily reward ({DAILY_REWARD_COINS:,} coins)")
            
            # Get updated user data for display
            updated_user = await DailyDatabaseService.get_user_data(user_id)
            if not updated_user:
                logger.error(f"Could not retrieve updated user data for {user_id} after daily claim.")
                # Send a simplified success message if updated data is unavailable
                await interaction.followup.send(
                    "✅ Daily rewards claimed successfully! There was an issue fetching your updated balance.",
                    ephemeral=True
                )
                return
            
            # Check if user gets a special reward for 7-day streak
            if new_streak % 7 == 0:
                selected_card = await self.select_random_card(82, 84)
                
                if selected_card:
                    daily_embed = discord.Embed(
                        title="`✅ Daily Rewards Claimed!`",
                        description=f"You have successfully claimed your daily rewards.\n{streak_message}\n\nWant more rewards? Join the [Support Server]({SUPPORT_SERVER_LINK})!",
                        color=discord.Color.green()
                    )
                    daily_embed.add_field(
                        name="`🎁 Rewards Gained`",
                        value=f"**Coins**: +{DAILY_REWARD_COINS:,} <:wcoin:1345744175068352543>\n"
                              f"**XP**: +{DAILY_REWARD_XP} <:xpstar:1345629215088836669>",
                        inline=True
                    )
                    balance = updated_user.get('balance', 0) if isinstance(updated_user, dict) else 0
                    xp = updated_user.get('xp_star', 0) if isinstance(updated_user, dict) else 0
                    daily_embed.add_field(
                        name="`💰 New Totals`",
                        value=f"**Coins**: {balance:,}\n"
                              f"**XP**: {xp:,}",
                        inline=True
                    )
                    daily_embed.set_footer(text=f"Get an 82+ OVR card for every 7 day streak | Next daily in 24h")
                    await interaction.followup.send(embed=daily_embed)

                    # Then send the special card embed
                    card_embed = discord.Embed(
                        title=f"`{selected_card['player_name']}`",
                        description=f"**Level:** 100 <:levelup:1345742085944246322>",
                        color=discord.Color.gold()
                    )
                    
                    # Set card image
                    if 'card_image_url' in selected_card and selected_card['card_image_url']:
                        card_embed.set_image(url=selected_card['card_image_url'])
                    
                    # Get current user cards for inventory check
                    user_cards = updated_user.get("cards", []) if isinstance(updated_user, dict) else []
                    
                    # Create streak bonus view with user cards
                    streak_view = StreakBonusView(selected_card, interaction, user_cards)
                    
                    # Prepare card data and store it in the view for callbacks
                    streak_view.card_data = {
                        "_id": 0,  # Temporary, will be reassigned in sorting
                        "player_name": selected_card["player_name"],
                        "ovr": selected_card["ovr"],
                        "pow": selected_card["pow"],
                        "tgh": selected_card["tgh"],
                        "spd": selected_card["spd"],
                        "cha": selected_card["cha"],
                        "value": selected_card["value"],
                        "sale_value": selected_card["sale_value"],
                        "total_attribute": selected_card["total_attribute"],
                        "card_image_url": selected_card.get("card_image_url", ""),
                        "card_type": selected_card.get("card_type", ""),
                        "level": 100,
                        "style": selected_card.get("style", ""),
                        "moves": DEFAULT_CARD_MOVES
                    }
                    
                    streak_message = await interaction.followup.send(
                        content=f"`🎁 STREAK BONUS! 🎁`\n{interaction.user.mention}, you've received **{selected_card['player_name']}**! Choose an action below.",
                        embed=card_embed,
                        view=streak_view
                    )
                    streak_view.message = streak_message
                else:
                    # Fallback if card selection fails
                    daily_embed = discord.Embed(
                        title="`✅ Daily Rewards Claimed!`",
                        description=f"You have claimed your daily rewards. {streak_message}\n\n`🎁 STREAK BONUS! 🎁`\nYou've reached a 7-day streak, but there was an issue with your card reward. Please contact an administrator.\n\nWant more rewards? Join the [Support Server]({SUPPORT_SERVER_LINK})!",
                        color=discord.Color.green()
                    )
                    daily_embed.add_field(name="`🎁 Rewards Gained`", value=f"**Coins**: +{DAILY_REWARD_COINS:,}\n**XP**: +{DAILY_REWARD_XP}", inline=True)
                    balance = updated_user.get('balance', 0) if isinstance(updated_user, dict) else 0
                    xp = updated_user.get('xp_star', 0) if isinstance(updated_user, dict) else 0
                    daily_embed.add_field(name="`💰 New Totals`", value=f"**Coins**: {balance:,}\n**XP**: {xp:,}", inline=True)
                    daily_embed.set_footer(text=f"Get an 82+ OVR card for every 7 day streak | Next daily in 24h")
                    await interaction.followup.send(embed=daily_embed)
                    logger.error(f"Failed to select streak bonus card for user {user_id}")
            else:
                # Regular daily rewards without streak bonus
                daily_embed = discord.Embed(
                    title="`✅ Daily Rewards Claimed!`",
                    description=f"You have successfully claimed your daily rewards.\n{streak_message}\n\nWant more rewards? Join the [Support Server]({SUPPORT_SERVER_LINK})!",
                    color=discord.Color.green()
                )
                daily_embed.add_field(
                    name="`🎁 Rewards Gained`",
                    value=f"**Coins**: +{DAILY_REWARD_COINS:,} <:wcoin:1345744175068352543>\n"
                          f"**XP**: +{DAILY_REWARD_XP} <:xpstar:1345629215088836669>",
                    inline=True
                )
                balance = updated_user.get('balance', 0) if isinstance(updated_user, dict) else 0
                xp = updated_user.get('xp_star', 0) if isinstance(updated_user, dict) else 0
                daily_embed.add_field(
                    name="`💰 New Totals`",
                    value=f"**Coins**: {balance:,}\n"
                          f"**XP**: {xp:,}",
                    inline=True
                )
                daily_embed.set_footer(text=f"Get an 82+ OVR card for every 7 day streak | Next daily in 24h")
                await interaction.followup.send(embed=daily_embed)
            
            logger.info(f"User {user_id} claimed daily rewards, streak: {new_streak}")
            await check_and_show_vote_popup(interaction, user_id)
            
        except Exception as e:
            logger.error(f"Error in daily command: {e}")
            logger.error(traceback.format_exc())
            await interaction.followup.send(
                "An error occurred while processing your daily rewards. Please try again.",
                ephemeral=True
            )

    @app_commands.command(name="weekly", description="Claim your free weekly superstar card!")
    @check_maintenance()
    async def weekly(self, interaction: discord.Interaction):
        user_id = str(interaction.user.id)
        now = datetime.now(timezone.utc)

        try:
            if not await check_rate_limit(user_id, "weekly", 1, COMMAND_THROTTLE):
                await interaction.response.send_message("Please wait a moment before using this command again.", ephemeral=True)
                return

            await interaction.response.defer(thinking=True)

            user_data = await DailyDatabaseService.get_user_data(user_id)
            if not user_data:
                await interaction.followup.send("You don't have an account. Please use the `/reset` command to create one.", ephemeral=True)
                return

            next_weekly_time = user_data.get("next_weekly_time") if isinstance(user_data, dict) else None
            if next_weekly_time:
                if next_weekly_time.tzinfo is None:
                    next_weekly_time = next_weekly_time.replace(tzinfo=timezone.utc)
                
                if now < next_weekly_time:
                    remaining = next_weekly_time - now
                    days = remaining.days
                    hours, remainder = divmod(remaining.seconds, 3600)
                    minutes, _ = divmod(remainder, 60)
                    
                    cooldown_embed = discord.Embed(
                        title="`Weekly Cooldown`",
                        description=f"You can claim your next weekly card in **{days}d {hours}h {minutes}m**.",
                        color=discord.Color.blue()
                    )
                    cooldown_embed.set_thumbnail(url="https://i.imgur.com/Pij3ldK.gif")
                    await interaction.followup.send(embed=cooldown_embed)
                    return

            selected_card = await self.select_random_card(WEEKLY_REWARD_OVR, WEEKLY_REWARD_OVR)
            if not selected_card:
                await interaction.followup.send("Sorry, no weekly reward cards are available right now. Please try again later.", ephemeral=True)
                return

            next_claim = now + timedelta(days=WEEKLY_COOLDOWN_DAYS)
            await db.users.update_one({"user_id": user_id}, {"$set": {"next_weekly_time": next_claim}})

            card_embed = discord.Embed(
                title=f"`{selected_card['player_name']}`",
                description=f"**Level:** 100 <:levelup:1345742085944246322>",
                color=discord.Color.purple()
            )
            if 'card_image_url' in selected_card and selected_card['card_image_url']:
                card_embed.set_image(url=selected_card['card_image_url'])

            user_cards = user_data.get("cards", []) if isinstance(user_data, dict) else []
            view = StreakBonusView(selected_card, interaction, user_cards)
            view.card_data = create_card_dict(selected_card, 0, 100)

            message = await interaction.followup.send(
                content=f"`🎁 WEEKLY REWARD! 🎁`\n{interaction.user.mention}, you've received **{selected_card['player_name']}**! Choose an action below.",
                embed=card_embed,
                view=view
            )
            view.message = message
            
            await check_and_show_vote_popup(interaction, user_id)

        except Exception as e:
            logger.error(f"Error in weekly command: {e}", exc_info=True)
            await interaction.followup.send("An error occurred while processing your weekly reward.", ephemeral=True)

    @app_commands.command(name="monthly", description="Claim your free monthly superstar card!")
    @check_maintenance()
    async def monthly(self, interaction: discord.Interaction):
        user_id = str(interaction.user.id)
        now = datetime.now(timezone.utc)

        try:
            if not await check_rate_limit(user_id, "monthly", 1, COMMAND_THROTTLE):
                await interaction.response.send_message("Please wait a moment before using this command again.", ephemeral=True)
                return

            await interaction.response.defer(thinking=True)

            user_data = await DailyDatabaseService.get_user_data(user_id)
            if not user_data:
                await interaction.followup.send("You don't have an account. Please use the `/reset` command to create one.", ephemeral=True)
                return

            next_monthly_time = user_data.get("next_monthly_time") if isinstance(user_data, dict) else None
            if next_monthly_time:
                if next_monthly_time.tzinfo is None:
                    next_monthly_time = next_monthly_time.replace(tzinfo=timezone.utc)
                
                if now < next_monthly_time:
                    remaining = next_monthly_time - now
                    days = remaining.days
                    hours, remainder = divmod(remaining.seconds, 3600)
                    minutes, _ = divmod(remainder, 60)
                    
                    cooldown_embed = discord.Embed(
                        title="`Monthly Cooldown`",
                        description=f"You can claim your next monthly card in **{days}d {hours}h {minutes}m**.",
                        color=discord.Color.dark_gold()
                    )
                    cooldown_embed.set_thumbnail(url="https://i.imgur.com/Pij3ldK.gif")
                    await interaction.followup.send(embed=cooldown_embed)
                    return

            selected_card = await self.select_random_card(MONTHLY_REWARD_OVR, MONTHLY_REWARD_OVR)
            if not selected_card:
                await interaction.followup.send("Sorry, no monthly reward cards are available right now. Please try again later.", ephemeral=True)
                return

            next_claim = now + timedelta(days=MONTHLY_COOLDOWN_DAYS)
            await db.users.update_one({"user_id": user_id}, {"$set": {"next_monthly_time": next_claim}})

            card_embed = discord.Embed(
                title=f"`{selected_card['player_name']}`",
                description=f"**Level:** 100 <:levelup:1345742085944246322>",
                color=discord.Color.dark_gold()
            )
            if 'card_image_url' in selected_card and selected_card['card_image_url']:
                card_embed.set_image(url=selected_card['card_image_url'])

            user_cards = user_data.get("cards", []) if isinstance(user_data, dict) else []
            view = StreakBonusView(selected_card, interaction, user_cards)
            view.card_data = create_card_dict(selected_card, 0, 100)

            message = await interaction.followup.send(
                content=f"`💎 MONTHLY REWARD! 💎`\n{interaction.user.mention}, you've received **{selected_card['player_name']}**! Choose an action below.",
                embed=card_embed,
                view=view
            )
            view.message = message
            
            await check_and_show_vote_popup(interaction, user_id)

        except Exception as e:
            logger.error(f"Error in monthly command: {e}", exc_info=True)
            await interaction.followup.send("An error occurred while processing your monthly reward.", ephemeral=True)


async def setup(bot):
    await bot.add_cog(Daily(bot))
    logger.info("Daily cog loaded successfully")