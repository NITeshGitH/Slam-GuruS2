import discord
from discord.ext import commands
from discord import app_commands
from datetime import datetime, timedelta
from config import claim_cooldowns, users_collection, cards_collection, check_rate_limit
import json
import random
import logging
import traceback
import asyncio
from functools import wraps
from discord.ui import Button, View

# Set up logging with proper format
logger = logging.getLogger(__name__)

# Constants
CLAIM_COOLDOWN_HOURS = 1
COMMAND_THROTTLE = 5  # seconds between claim command attempts
DEFAULT_CARD_MOVES = []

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
    async def get_user_data(user_id):
        """Get user data with retry mechanism"""
        return await users_collection.find_one({"user_id": user_id})
    
    @staticmethod
    @with_database_retry()
    async def fetch_all_cards():
        """Fetch all cards from the database"""
        return await cards_collection.find().to_list(length=None)
    
    @staticmethod
    @with_database_retry()
    async def add_card_to_user(user_id, card_data):
        """Add a card to user's collection"""
        result = await users_collection.update_one(
            {"user_id": user_id},
            {
                "$push": {"cards": card_data},
                "$inc": {"total_cards": 1}
            },
            upsert=True
        )
        return result.modified_count > 0
    
    @staticmethod
    @with_database_retry()
    async def update_user_balance(user_id, amount):
        """Update user's balance"""
        result = await users_collection.update_one(
            {"user_id": user_id},
            {"$inc": {"balance": amount}},
            upsert=True
        )
        return result.modified_count > 0

class ClaimView(View):
    def __init__(self, card, interaction, embed):
        super().__init__(timeout=60)
        self.card = card
        self.original_interaction = interaction
        self.embed = embed
        self.claimed = False
        self.sold = False
        self.message = None
        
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
                
            existing_cards = user_data.get("cards", [])
            
            # Determine the next _id
            next_id = 0
            if existing_cards:
                next_id = max(card.get("_id", 0) for card in existing_cards) + 1  # Increment from the highest existing _id

            # Create a new card data dictionary with the unique _id
            new_card_data = {
                "_id": next_id,  # Set the new _id
                "player_name": self.card["player_name"],
                "ovr": self.card["ovr"],
                "pow": self.card["pow"],
                "tgh": self.card["tgh"],
                "spd": self.card["spd"],
                "cha": self.card["cha"],
                "value": self.card["value"],
                "sale_value": self.card["sale_value"],
                "total_attribute": self.card["total_attribute"],
                "card_image_url": self.card["card_image_url"],
                "card_type": self.card["card_type"],
                "level": self.card.get("potential_level", self.get_weighted_random_level()),
                "style": self.card["style"],
                "moves": DEFAULT_CARD_MOVES  # Initialize empty moves array
            }

            success = await ClaimDatabaseService.add_card_to_user(user_id, new_card_data)
            
            if success:
                self.claimed = True
                await interaction.response.edit_message(
                    content=f"{interaction.user.mention} has claimed **{self.card['player_name']}**", 
                    view=None
                )
                logger.info(f"User {user_id} claimed card {self.card['player_name']} (ID: {next_id})")
            else:
                await interaction.response.send_message(
                    "Failed to claim the card. Please try again.",
                    ephemeral=True
                )
                logger.warning(f"Failed to claim card for user {user_id}")
                
        except Exception as e:
            logger.error(f"Error in claim_callback: {e}")
            logger.error(traceback.format_exc())
            await interaction.response.send_message(
                "An error occurred while processing your request. Please try again later.",
                ephemeral=True
            )
    
    async def sell_callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.original_interaction.user.id:
            await interaction.response.send_message("You cannot sell someone else's card!", ephemeral=True)
            return
            
        try:
            user_id = str(interaction.user.id)
            selling_price = self.card['sale_value']
            
            success = await ClaimDatabaseService.update_user_balance(user_id, selling_price)
            
            if success:
                self.sold = True
                await interaction.response.edit_message(
                    content=f"{interaction.user.mention} has decided to sell **{self.card['player_name']}**", 
                    view=None
                )
                logger.info(f"User {user_id} sold card {self.card['player_name']} for {selling_price:,} coins")
            else:
                await interaction.response.send_message(
                    "Failed to sell the card. Please try again.",
                    ephemeral=True
                )
                logger.warning(f"Failed to sell card for user {user_id}")
                
        except Exception as e:
            logger.error(f"Error in sell_callback: {e}")
            logger.error(traceback.format_exc())
            await interaction.response.send_message(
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
                    
                existing_cards = user_data.get("cards", [])
                
                # Determine the next _id
                next_id = 0
                if existing_cards:
                    next_id = max(card.get("_id", 0) for card in existing_cards) + 1

                # Create a new card data dictionary with the unique ID
                new_card_data = {
                    "_id": next_id,
                    "player_name": self.card["player_name"],
                    "ovr": self.card["ovr"],
                    "pow": self.card["pow"],
                    "tgh": self.card["tgh"],
                    "spd": self.card["spd"],
                    "cha": self.card["cha"],
                    "value": self.card["value"],
                    "sale_value": self.card["sale_value"],
                    "total_attribute": self.card["total_attribute"],
                    "card_image_url": self.card["card_image_url"],
                    "card_type": self.card["card_type"],
                    "level": self.card.get("potential_level", self.get_weighted_random_level()),
                    "style": self.card["style"],
                    "moves": DEFAULT_CARD_MOVES  # Initialize empty moves array
                }

                success = await ClaimDatabaseService.add_card_to_user(user_id, new_card_data)
                
                if success:
                    await self.message.edit(
                        content=f"{self.original_interaction.user.mention} has claimed **{self.card['player_name']}**", 
                        view=None
                    )
                    logger.info(f"User {user_id} auto-claimed card {self.card['player_name']} (ID: {next_id}) due to timeout")
                else:
                    logger.warning(f"Failed to auto-claim card for user {user_id} during timeout")
                    
            except Exception as e:
                logger.error(f"Error in claim timeout: {e}")
                logger.error(traceback.format_exc())
    
    @staticmethod
    def get_weighted_random_level():
        """Returns a random level with weighted probabilities:
        - Levels 0-10: 70% chance
        - Levels 11-20: 25% chance
        - Levels 21-25: 5% chance
        """
        # Create pools of levels
        low_levels = list(range(0, 11))      # 0-10
        mid_levels = list(range(11, 21))     # 11-20
        high_levels = list(range(21, 26))    # 21-25
        
        # Select which pool to draw from based on weighted probabilities
        pool = random.choices(
            [low_levels, mid_levels, high_levels],
            weights=[70, 25, 5],  # 70% for low, 25% for mid, 5% for high
            k=1
        )[0]
        
        # Select a random level from the chosen pool
        return random.choice(pool)

class Claim(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.card_cache = []
        self.last_cache_update = None
        self.cache_duration = timedelta(hours=1)

    def get_drop_rate(self, ovr):
        """Determine the drop rate based on OVR. Return 0 for cards above 83 OVR to prevent them from dropping."""
        if 50 <= ovr <= 75:
            return 0.9
        elif 76 <= ovr <= 80:
            return 0.09
        elif 81 <= ovr <= 83:
            return 0.01
        else:
            # Return 0 for any card outside our desired range (below 50 or above 83)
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
            
            # Filter out cards with OVR > 83 entirely
            eligible_cards = [card for card in cards if 50 <= card.get('ovr', 0) <= 83]
            
            if not eligible_cards:
                logger.error("No eligible cards available in the specified OVR range (50-83)")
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
                if 50 <= ovr <= 83:
                    logger.info(f"Selected card {selected_card['player_name']} with OVR {ovr}")
                    return selected_card
            
            # If we couldn't select a valid card after 50 attempts, select any eligible card
            logger.warning("Failed to select card with proper weights after 50 attempts, selecting randomly from filtered pool")
            return random.choice(eligible_cards)
        except Exception as e:
            logger.error(f"Error selecting random card: {e}")
            logger.error(traceback.format_exc())
            return None

    @app_commands.command(name="claim", description="Claim a card")
    async def claim(self, interaction: discord.Interaction):
        user_id = str(interaction.user.id)
        
        try:
            # Check command throttling
            if not await check_rate_limit(user_id, "claim_throttle", 1, COMMAND_THROTTLE):
                await interaction.response.send_message(
                    f"Please wait before using this command again.",
                    ephemeral=True
                )
                logger.warning(f"Rate limit hit for user {user_id} on claim command throttle")
                return
                
            # Defer the response to handle longer operations
            await interaction.response.defer(thinking=True)
            
            # Check if the user exists in the database
            user_data = await ClaimDatabaseService.get_user_data(user_id)

            if not user_data:
                await interaction.followup.send(
                    "You don't have an account. Please use the `/reset` command to create one.",
                    ephemeral=True
                )
                logger.info(f"User {user_id} attempted to claim without an account")
                return
            
            current_time = datetime.now()
            
            # Check cooldown
            if user_id in claim_cooldowns:
                time_diff = current_time - claim_cooldowns[user_id]
                if time_diff < timedelta(hours=CLAIM_COOLDOWN_HOURS):
                    remaining = timedelta(hours=CLAIM_COOLDOWN_HOURS) - time_diff
                    minutes = int(remaining.total_seconds() / 60)
                    seconds = int(remaining.total_seconds() % 60)
                    
                    await interaction.followup.send(
                        f"You need to wait **{minutes}m {seconds}s** before claiming again!",
                        ephemeral=True
                    )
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

            # Create an embed message
            embed = discord.Embed(
                title=f"{selected_card['player_name']}",
                color=discord.Color.blue()
            )
            
            # Generate and display the potential level
            potential_level = ClaimView.get_weighted_random_level()
            selected_card['potential_level'] = potential_level
            
            embed.description = f"**Level:** {potential_level} <:levelup:1345742085944246322>"
            
            # Add value info
            embed.add_field(name="Value", value=f"{selected_card['value']:,} <:wcoin:1345744175068352543>", inline=True)
            embed.add_field(name="Sale value", value=f"{selected_card['sale_value']:,} <:wcoin:1345744175068352543>", inline=True)
            
            
            try:
                # Set image in embed if available
                if selected_card.get("card_image_url"):
                    embed.set_image(url=selected_card["card_image_url"])
                
                # Create and setup view
                view = ClaimView(selected_card, interaction, embed)
                message = await interaction.followup.send(embed=embed, view=view)
                view.message = message
                
                # Update cooldown
                claim_cooldowns[user_id] = current_time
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
                    # Last resort if all else fails
                    pass

async def setup(bot):
    await bot.add_cog(Claim(bot))
    logger.info("Claim cog loaded successfully")