import logging
import random
import traceback
from datetime import datetime, timedelta, timezone
from functools import wraps
import discord
from typing import Any, Dict, List, Optional, cast
from motor.motor_asyncio import AsyncIOMotorCursor
from pymongo.results import UpdateResult
import asyncio
from db import db
from config import CARD_INVENTORY_LIMIT, MAX_DROPDOWN_OPTIONS, check_rate_limit
from discord import app_commands
from discord.ext import commands
from discord.ui import Button, Select, View
from utils import synchronize_selected_cards
from utilss.history import log_claim_action
from utilss.checks import check_maintenance

logger = logging.getLogger(__name__)

# Constants
CLAIM_COOLDOWN_HOURS = 1
COMMAND_THROTTLE = 5
DEFAULT_CARD_MOVES = []

def create_card_dict(base_card, card_id, level):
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
        "moves": DEFAULT_CARD_MOVES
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

# Database service class
class ClaimDatabaseService:
    @staticmethod
    @with_database_retry()
    async def get_user_data(user_id): # type: ignore
        """Get user data with retry mechanism"""
        return await db.users.find_one({"user_id": user_id})
    
    @staticmethod
    @with_database_retry()
    async def fetch_all_cards(): # type: ignore
        """Fetch all cards from the database"""
        cursor = cast(AsyncIOMotorCursor, await db.cards.find())
        return await cursor.to_list(length=None)
    
    @staticmethod
    @with_database_retry()
    async def add_card_to_user(user_id, card_data): # type: ignore
        """Add a card to user's collection and sort all cards by OVR and name"""
        try:
            # First get the current cards
            user_data = await db.users.find_one({"user_id": user_id})
            existing_cards = user_data.get("cards", []) if isinstance(user_data, dict) else []
            
            # Add new card
            existing_cards.append(card_data)
            
            sorted_cards = sorted(
                existing_cards,
                key=lambda x: (-x.get('ovr', 0), x.get('player_name', '').lower())
            )
            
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
    async def update_claim_cooldown(user_id, next_claim_time): # type: ignore
        """Update user's next claim time"""
        return await db.users.update_one(
            {"user_id": user_id},
            {"$set": {"next_claim_time": next_claim_time}}
        ) # This one returns the result directly, so the check will be at the call site.

class ClaimView(View):
    def __init__(self, card: Dict[str, Any], interaction: discord.Interaction, embed: discord.Embed):
        super().__init__(timeout=60)
        self.card = card
        self.original_interaction = interaction
        self.embed = embed
        self.claimed = False
        self.sold = False
        self.message: Optional[discord.Message] = None
        
        # Add buttons
        self.claim_button = Button(label="Claim", style=discord.ButtonStyle.gray, emoji="<:claim:1345629396215791616>")
        self.sell_button = Button(label="Sell", style=discord.ButtonStyle.gray, emoji="<:sell:1345627441351360574>")
        
        self.claim_button.callback = self.claim_callback
        self.sell_button.callback = self.sell_callback
        
        self.add_item(self.claim_button)
        self.add_item(self.sell_button)
    
    async def claim_callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.original_interaction.user.id:
            await interaction.response.send_message("You cannot claim someone else's card!", ephemeral=True)
            return
            
        # Disable buttons to prevent multiple clicks
        self.claim_button.disabled = True
        self.sell_button.disabled = True
        await interaction.response.edit_message(view=self)

        try:
            user_id = str(interaction.user.id)

            # Fetch user's existing cards to determine the highest _id
            user_data = await ClaimDatabaseService.get_user_data(user_id)
            if not user_data:
                await interaction.response.send_message(
                    "Failed to retrieve your account information. Please try again.",
                    ephemeral=True
                )
                return
                
            existing_cards = user_data.get("cards", []) if isinstance(user_data, dict) else []
            
            # Determine the next _id
            next_id = 0
            if existing_cards:
                next_id = max(int(card.get("_id", 0)) for card in existing_cards) + 1

            # Create a new card data dictionary with the unique _id
            new_card_data = create_card_dict(self.card, next_id, 100)

            success = await ClaimDatabaseService.add_card_to_user(user_id, new_card_data)
            
            if success:
                self.claimed = True
                await interaction.edit_original_response(
                    content=f"{interaction.user.mention} has claimed **{self.card['player_name']}**", 
                    view=None
                )
                logger.info(f"User {user_id} claimed card {self.card['player_name']} (ID: {next_id})")
                # Log the claim action
                log_coro = log_claim_action(user_id, f"Claimed card: {self.card['player_name']}")
                if asyncio.iscoroutine(log_coro):
                    await log_coro
            else:
                await interaction.followup.send(
                    "Failed to claim the card. Please try again.",
                    ephemeral=True
                )
                logger.warning(f"Failed to claim card for user {user_id}")
                
        except Exception as e:
            logger.error(f"Error in claim_callback: {e}")
            logger.error(traceback.format_exc())
            await interaction.followup.send(
                "An error occurred while processing your request. Please try again later.",
                ephemeral=True
            )
    
    async def sell_callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.original_interaction.user.id:
            await interaction.response.send_message("You cannot sell someone else's card!", ephemeral=True)
            return
            
        # Disable buttons to prevent multiple clicks
        self.claim_button.disabled = True
        self.sell_button.disabled = True
        await interaction.response.edit_message(view=self)

        try:
            user_id = str(interaction.user.id)
            selling_price = self.card['sale_value']
            
            success = await ClaimDatabaseService.update_user_balance(user_id, selling_price)
            
            if success:
                self.sold = True
                await interaction.edit_original_response(
                    content=f"{interaction.user.mention} has decided to sell **{self.card['player_name']}**", 
                    view=None
                )
                logger.info(f"User {user_id} sold card {self.card['player_name']} for {selling_price:,} coins")
                # Log the sell action
                log_coro = log_claim_action(user_id, f"Sold card drop '{self.card['player_name']}' for {selling_price:,} coins")
                if asyncio.iscoroutine(log_coro):
                    await log_coro
            else:
                await interaction.followup.send(
                    "Failed to sell the card. Please try again.",
                    ephemeral=True
                )
                logger.warning(f"Failed to sell card for user {user_id}")
                
        except Exception as e:
            logger.error(f"Error in sell_callback: {e}")
            logger.error(traceback.format_exc())
            await interaction.followup.send(
                "An error occurred while processing your request. Please try again later.",
                ephemeral=True
            )
    
    async def on_timeout(self):
        if not self.claimed and not self.sold and self.message:
            try:
                user_id = str(self.original_interaction.user.id)

                # Fetch user's existing cards to determine the highest _id
                user_data = await ClaimDatabaseService.get_user_data(user_id)
                if not user_data:
                    logger.warning(f"Could not find user data for {user_id} during timeout auto-claim")
                    return
                    
                existing_cards = user_data.get("cards", []) if isinstance(user_data, dict) else []
                
                # Determine the next _id
                next_id = 0
                if existing_cards:
                    next_id = max(int(card.get("_id", 0)) for card in existing_cards) + 1

                # Create a new card data dictionary with the unique ID
                new_card_data = create_card_dict(self.card, next_id, 100)

                success = await ClaimDatabaseService.add_card_to_user(user_id, new_card_data)

                if success:
                    # Check if the message exists before trying to edit it
                    if self.message:
                        await self.message.edit(content=f"{self.original_interaction.user.mention} has claimed **{self.card['player_name']}**", view=None)
                    else:
                        logger.warning(f"Could not edit message for auto-claim for user {user_id} as message object was None.")
                    logger.info(f"User {user_id} auto-claimed card {self.card['player_name']} (ID: {next_id}) due to timeout")
                    log_coro = log_claim_action(user_id, f"Auto-claimed card: {self.card['player_name']}")
                    if asyncio.iscoroutine(log_coro):
                        await log_coro
                else:
                    logger.warning(f"Failed to auto-claim card for user {user_id} during timeout")
                    
            except Exception as e:
                logger.error(f"Error in claim timeout: {e}")
                logger.error(traceback.format_exc())

class FullInventoryClaimView(View):
    def __init__(self, card: Dict[str, Any], interaction: discord.Interaction, embed: discord.Embed, user_cards: List[Dict[str, Any]]):
        super().__init__(timeout=60)
        self.card = card
        self.original_interaction = interaction
        self.embed = embed
        valid_user_cards = [c for c in user_cards if c is not None]
        self.user_cards = sorted(valid_user_cards, key=lambda x: x.get('ovr', 0))
        self.claimed = False
        self.sold = False
        self.message: Optional[discord.Message] = None
        
        # Add release button
        self.release_button = Button(label="Sell", style=discord.ButtonStyle.gray, emoji="<:sell:1345627441351360574>")
        self.release_button.callback = self.release_callback
        self.add_item(self.release_button)
        
        # Create dropdown for card replacement
        options = []
        for card in self.user_cards:
            options.append(discord.SelectOption(
                label=f"{card['player_name']} (OVR: {card['ovr']})",
                description=f"Level: {card.get('level', 0)}",
                value=str(card['_id'])
            ))
        
        self.replace_select = Select(
            placeholder="Replace an existing card...",
            options=options,
            min_values=1,
            max_values=1
        )
        self.replace_select.callback = self.replace_callback
        self.add_item(self.replace_select)
    
    async def release_callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.original_interaction.user.id:
            await interaction.response.send_message("You cannot sell someone else's card!", ephemeral=True)
            return
        
        # Disable buttons to prevent multiple clicks
        self.release_button.disabled = True
        self.replace_select.disabled = True
        await interaction.response.edit_message(view=self)

        try:
            user_id = str(interaction.user.id)
            selling_price = self.card['sale_value']
            
            success = await ClaimDatabaseService.update_user_balance(user_id, selling_price)
            
            if success:
                self.sold = True
                await interaction.edit_original_response(
                    content=f"{interaction.user.mention} has decided to sell **{self.card['player_name']}**", 
                    view=None
                )
                logger.info(f"User {user_id} released card {self.card['player_name']} for {selling_price:,} coins")
                # Log the release action
                await log_claim_action(user_id, f"Sold card drop '{self.card['player_name']}' for {selling_price:,} coins")
            else:
                await interaction.followup.send(
                    "Failed to release the card. Please try again.",
                    ephemeral=True
                )
                logger.warning(f"Failed to release card for user {user_id}")
                
        except Exception as e:
            logger.error(f"Error in release_callback: {e}")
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
        self.release_button.disabled = True
        self.replace_select.disabled = True
        await interaction.response.edit_message(view=self)

        try:
            user_id = str(interaction.user.id)
            card_id_to_replace = int(self.replace_select.values[0])
            
            # Find the card being replaced to get its name
            replaced_card = next((card for card in self.user_cards if int(card.get("_id", -1)) == card_id_to_replace), None)
            if not replaced_card:
                await interaction.response.send_message(
                    "Could not find the card you selected. Please try again.",
                    ephemeral=True
                )
                return
            
            replaced_player_name = replaced_card["player_name"]
            
            # Get all current cards
            user_data = await ClaimDatabaseService.get_user_data(user_id)
            if not user_data:
                await interaction.response.send_message(
                    "Could not find your user data. Please try again.",
                    ephemeral=True
                )
                logger.error(f"Could not find user data for {user_id} in replace_callback.")
                return
            existing_cards = user_data.get("cards", []) if isinstance(user_data, dict) else []
            
            # Create new card data with the same ID as the replaced card
            new_card_data = create_card_dict(self.card, card_id_to_replace, 100)
            
            # Replace the card in the list
            existing_cards = [new_card_data if card["_id"] == card_id_to_replace else card for card in existing_cards]
            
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
                await interaction.edit_original_response(
                    content=f"{interaction.user.mention} has replaced **{replaced_player_name}** with **{self.card['player_name']}**",
                    view=None
                )
                logger.info(f"User {user_id} replaced {replaced_player_name} (ID: {card_id_to_replace}) with {self.card['player_name']}")
                log_coro = log_claim_action(user_id, f"Replaced '{replaced_player_name}' with '{self.card['player_name']}'")
                if asyncio.iscoroutine(log_coro):
                    await log_coro
            else:
                await interaction.followup.send(
                    "Failed to add the new card. Please try again.",
                    ephemeral=True
                )
                logger.warning(f"Failed to add replacement card for user {user_id}")
                
            # Synchronize selected_cards with the updated card IDs
            await synchronize_selected_cards(user_id, sorted_cards)
            
        except Exception as e:
            logger.error(f"Error in replace_callback: {e}")
            logger.error(traceback.format_exc())
            await interaction.followup.send(
                "An error occurred while processing your request. Please try again later.",
                ephemeral=True
            )
    
    async def on_timeout(self):
        if not self.claimed and not self.sold and self.message:
            try:
                user_id = str(self.original_interaction.user.id)
                selling_price = self.card['sale_value']
                
                success = await ClaimDatabaseService.update_user_balance(user_id, selling_price)
                
                if success:
                    # Check if the message exists before trying to edit it
                    if self.message:
                        await self.message.edit(content=f"{self.original_interaction.user.mention} has decided to sell **{self.card['player_name']}**", view=None)
                    else:
                        logger.warning(f"Could not edit message for auto-release for user {user_id} as message object was None.")
                    logger.info(f"User {user_id}'s card {self.card['player_name']} was auto-released for {selling_price:,} coins due to timeout")
                    log_coro = log_claim_action(user_id, f"Auto-sold card drop '{self.card['player_name']}' for {selling_price:,} coins")
                    if asyncio.iscoroutine(log_coro):
                        await log_coro
                else:
                    logger.warning(f"Failed to auto-release card for user {user_id} during timeout")
                    
            except Exception as e:
                logger.error(f"Error in claim timeout: {e}")
                logger.error(traceback.format_exc())

class Claim(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.card_cache = []
        self.last_cache_update = None
        self.cache_duration = timedelta(hours=1)

    def get_drop_rate(self, ovr):
        """Determine the drop rate based on OVR. Return 0 for cards above 85 OVR to prevent them from dropping."""
        if 50 <= ovr <= 60:
            return 0.1
        elif 61 <= ovr <= 69:
            return 0.1
        elif 70 <= ovr <= 75:
            return 0.3
        elif 76 <= ovr <= 79:
            return 0.4
        elif 80 <= ovr <= 82:
            return 0.09
        elif 83 <= ovr <= 85:
            return 0.01
        else:
            # Return 0 for any card outside our desired range (below 50 or above 85)
            return 0

    async def fetch_cards_from_db(self):
        """Fetch all cards from the MongoDB collection, with caching."""
        try:
            current_time = datetime.now()
            
            # If we have cached cards and the cache is still fresh, use the cache
            if self.card_cache and self.last_cache_update and (current_time - self.last_cache_update < self.cache_duration):
                logger.debug("Using cached cards")
                return self.card_cache
            
            # Otherwise fetch from the database and update the cache
            cards = await ClaimDatabaseService.fetch_all_cards()
            if cards:
                self.card_cache = cards
                self.last_cache_update = current_time
                logger.info(f"Cards cache updated with {len(cards)} cards")
            return cards
            
        except Exception as e:
            logger.error(f"Error fetching cards from MongoDB: {e}")
            logger.error(traceback.format_exc())
            # If we have a cache, return it as a fallback
            if self.card_cache:
                logger.warning("Falling back to cached cards due to database error")
                return self.card_cache
            return []

    async def select_random_card(self):
        """Select a random card from the available cards using weighted probabilities."""
        try:
            cards = await self.fetch_cards_from_db()
            if not cards:
                logger.error("No cards available in cache")
                return None
            
            # Filter out cards with OVR > 85 entirely
            eligible_cards = [card for card in cards if 50 <= card.get('ovr', 0) <= 85]
            
            if not eligible_cards:
                logger.error("No eligible cards available in the specified OVR range (50-85)")
                return None
            
            # Calculate weights for each card based on its OVR
            weights = [self.get_drop_rate(card.get('ovr', 0)) for card in eligible_cards]
            
            # Ensure we don't have any zero weights
            if all(w == 0 for w in weights):
                logger.warning("All weights are zero, using equal probability")
                weights = [1] * len(eligible_cards)
            
            # Use random.choices with weights for proper weighted selection
            for _ in range(50):  # Try up to 50 times to select a valid card
                selected_card = random.choices(eligible_cards, weights=weights, k=1)[0]
                ovr = selected_card.get('ovr', 0)
                
                # Double-check that the card meets our criteria
                if 50 <= ovr <= 85:
                    logger.info(f"Selected card {selected_card['player_name']} with OVR {ovr}")
                    return selected_card
            
            # If we couldn't select a valid card after 50 attempts, select any eligible card
            logger.warning("Failed to select card with proper weights after 50 attempts, selecting randomly from filtered pool")
            return random.choice(eligible_cards)
        except Exception as e:
            logger.error(f"Error selecting random card: {e}")
            logger.error(traceback.format_exc())
            return None

    @app_commands.command(name="claim", description="Claim a free, random superstar card every hour.")
    @check_maintenance()
    async def claim(self, interaction: discord.Interaction):
        user_id = str(interaction.user.id)
        
        try:
            # Defer the response immediately to prevent timeout
            await interaction.response.defer(thinking=True)
            
            # Check command throttling
            if not await check_rate_limit(user_id, "claim_throttle", 1, COMMAND_THROTTLE):
                await interaction.followup.send(
                    f"Please wait before using this command again.",
                    ephemeral=True
                )
                logger.warning(f"Rate limit hit for user {user_id} on claim command throttle")
                return
            
            # Check if the user exists in the database
            user_data = await ClaimDatabaseService.get_user_data(user_id)

            if not user_data:
                await interaction.followup.send(
                    "You don't have an account. Please use the `/reset` command to create one.",
                    ephemeral=True
                )
                logger.info(f"User {user_id} attempted to claim without an account")
                return
            
            current_time = datetime.now(timezone.utc)
            
            # Check cooldown
            next_claim_time = user_data.get("next_claim_time") if isinstance(user_data, dict) else None
            if next_claim_time:
                # Ensure next_claim_time is timezone-aware
                if next_claim_time.tzinfo is None:
                    next_claim_time = next_claim_time.replace(tzinfo=timezone.utc)

                if current_time < next_claim_time:
                    remaining = next_claim_time - current_time
                    minutes = int(remaining.total_seconds() / 60)
                    seconds = int(remaining.total_seconds() % 60)
                    
                    cooldown_embed = discord.Embed(
                        title="`Claim Cooldown`",
                        description=f"You need to wait **{minutes}m {seconds}s** before claiming again!",
                        color=discord.Color.red()
                    )
                    cooldown_embed.set_thumbnail(url="https://i.imgur.com/Pij3ldK.gif")
                    await interaction.followup.send(embed=cooldown_embed)
                    logger.info(f"User {user_id} attempted to claim on cooldown, {minutes}m {seconds}s remaining")
                    return

            # Fetch cards from MongoDB
            cards = await self.fetch_cards_from_db()
            if not cards:
                await interaction.followup.send(
                    "No cards available to claim at the moment. Please try again later.",
                    ephemeral=True
                )
                logger.warning("No cards available from database for claim")
                return

            # Select a random card based on drop rates
            selected_card = await self.select_random_card()

            if not selected_card:
                await interaction.followup.send(
                    "Could not claim a card at this time. This might be due to a server issue. Please try again later.",
                    ephemeral=True
                )
                logger.error("select_random_card() returned None in claim command.")
                return

            # Create an embed message
            embed = discord.Embed(
                title=f"{selected_card['player_name']}",
                color=discord.Color.blue()
            )
            
            embed.description = f"**Level:** 100 <:levelup:1345742085944246322>"

            # Add value info without yaml formatting
            value_info = (f"Value: {selected_card['value']:,} <:wcoin:1345744175068352543>\n"
                          f"Sale Value: {selected_card['sale_value']:,} <:wcoin:1345744175068352543>")
            embed.add_field(name="Card Value", value=value_info, inline=False)
            
            try:
                # Set image in embed if available
                if selected_card.get("card_image_url"):
                    embed.set_image(url=selected_card["card_image_url"])
                user_cards = user_data.get("cards", []) if isinstance(user_data, dict) else []
                
                if len(user_cards) < CARD_INVENTORY_LIMIT:
                    view = ClaimView(selected_card, interaction, embed)
                    message = await interaction.followup.send(embed=embed, view=view)
                    view.message = message
                elif len(user_cards) > MAX_DROPDOWN_OPTIONS:
                    # Auto-sell the card because we can't display a dropdown with >25 options
                    selling_price = selected_card['sale_value']
                    success = await ClaimDatabaseService.update_user_balance(user_id, selling_price)
                    
                    auto_sell_embed = discord.Embed(
                        title="`Inventory Full - Card Auto-Sold`",
                        description=f"Your inventory is over the display limit (25+ cards). The card you claimed, **{selected_card['player_name']}**, has been automatically sold.",
                        color=discord.Color.orange()
                    )
                    auto_sell_embed.add_field(name="Coins Received", value=f"{selling_price:,} <:wcoin:1345744175068352543>")
                    auto_sell_embed.set_footer(text="Sell some cards to make space for new claims!")
                    
                    if success:
                        await interaction.followup.send(embed=auto_sell_embed)
                        logger.info(f"User {user_id} had >25 cards, auto-sold claimed card {selected_card['player_name']} for {selling_price}")
                    else:
                        await interaction.followup.send("Your inventory is full, and we failed to auto-sell your card. Please contact support.", ephemeral=True)
                        logger.error(f"Failed to auto-sell card for user {user_id} with full inventory.")
                else:
                    # If inventory is full (20-25 cards), show the replacement view
                    view = FullInventoryClaimView(selected_card, interaction, embed, user_cards)
                    message = await interaction.followup.send(embed=embed, view=view)
                    view.message = message
                
                # Update cooldown
                next_claim = current_time + timedelta(hours=CLAIM_COOLDOWN_HOURS)
                await ClaimDatabaseService.update_claim_cooldown(user_id, next_claim)
                logger.info(f"User {user_id} initiated claim for {selected_card['player_name']}")
            except Exception as e:
                logger.error(f"Error displaying claim card: {e}")
                logger.error(traceback.format_exc())
                await interaction.followup.send(
                    "An error occurred while displaying the card. Please try again.",
                    ephemeral=True
                )
                
        except Exception as e:
            logger.error(f"Error in claim command: {e}")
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
                    pass

async def setup(bot):
    await bot.add_cog(Claim(bot))
    logger.info("Claim cog loaded successfully")