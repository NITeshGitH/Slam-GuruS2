import discord
from discord.ext import commands
from discord import app_commands
from db import db
from config import check_rate_limit
import logging
import traceback
from utilss.checks import check_maintenance
import asyncio
from functools import wraps
from typing import Optional, cast
from motor.motor_asyncio import AsyncIOMotorCursor
# Set up logging with proper format
logger = logging.getLogger(__name__)

# Constants
COMMAND_COOLDOWN = 15
SELECTION_TIMEOUT = 60
MAX_SELECTED_CARDS = 3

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
class SelectDatabaseService:
    @staticmethod
    @with_database_retry()
    async def get_user_data(user_id): # type: ignore
        """Get user data with retry mechanism"""
        return await db.users.find_one({"user_id": user_id})
    
    @staticmethod
    @with_database_retry()
    async def update_selected_cards(user_id, selected_cards): # type: ignore
        """Update user's selected cards with retry mechanism"""
        return await db.users.update_one(
            {"user_id": user_id},
            {"$set": {"selected_cards": selected_cards}}
        )
    
    @staticmethod
    @with_database_retry()
    async def fetch_all_cards(): # type: ignore
        """Fetch all cards with retry mechanism"""
        try:
            cursor = cast(AsyncIOMotorCursor, await db.cards.find())
            cards = await cursor.to_list(length=None)
            return cards
        except Exception as e:
            logger.error(f"Error fetching cards from MongoDB: {e}")
            logger.error(traceback.format_exc())
            return []

class CardSelectView(discord.ui.View):
    def __init__(self, user_id, user_cards, available_cards, selected_cards, selection_number, select_instance):
        super().__init__(timeout=SELECTION_TIMEOUT)
        self.user_id = user_id
        self.user_cards = user_cards
        self.available_cards = available_cards
        self.selected_cards = selected_cards
        self.selection_number = selection_number
        self.select_instance = select_instance
        
        # Create options for the dropdown
        options = [
            discord.SelectOption(
                label=card.get('player_name', 'Unknown'),
                description=f"Level: {card.get('level', 0)} | OVR: {card.get('ovr', 0)} | Type: {card.get('card_type', 'Unknown')}",
                value=f"{index}"
            )
            for index, card in enumerate(available_cards)
        ]
        
        # Create a dropdown for card selection
        self.select_dropdown = discord.ui.Select(
            placeholder=f"Select Card {selection_number}/{MAX_SELECTED_CARDS}",
            options=options,
            min_values=1,
            max_values=1
        )
        self.select_dropdown.callback = self.select_callback
        self.add_item(self.select_dropdown)

        self.message: Optional[discord.Message] = None
    
    async def select_callback(self, interaction: discord.Interaction):
        try:
            # Check if correct user
            if str(interaction.user.id) != self.user_id:
                await interaction.response.send_message(
                    "You cannot make selections on someone else's card selection!",
                    ephemeral=True
                )
                logger.warning(f"User {interaction.user.id} attempted to use card select belonging to {self.user_id}")
                return
            
            # First acknowledge the interaction to keep it alive
            await interaction.response.defer()
            
            selected_index = int(self.select_dropdown.values[0])
            selected_card = self.available_cards[selected_index]
            self.selected_cards.append(selected_card)
            
            logger.info(f"User {self.user_id} selected card {selected_card.get('player_name', 'Unknown')} as card {self.selection_number}/{MAX_SELECTED_CARDS}")
            
            # If this is the last selection, update database and show confirmation
            if self.selection_number == MAX_SELECTED_CARDS:
                try:
                    # Update database
                    await SelectDatabaseService.update_selected_cards(self.user_id, self.selected_cards)
                    logger.info(f"Updated selected cards for user {self.user_id}")
                    
                    # Create confirmation embed
                    embed = self.create_confirmation_embed()
                    
                    # Show confirmation
                    await interaction.edit_original_response(content="", embed=embed, view=None)
                    logger.info(f"User {self.user_id} completed card selection")
                except Exception as e:
                    logger.error(f"Error updating selected cards: {e}")
                    logger.error(traceback.format_exc())
                    await interaction.edit_original_response(
                        content="An error occurred while saving your card selection. Please try again.",
                        embed=None,
                        view=None
                    )
            else:
                # Continue to the next card selection
                try:
                    # Filter out already selected cards
                    next_available_cards = [
                        card for card in self.user_cards
                        if card.get('_id') not in {c.get('_id') for c in self.selected_cards}
                    ]
                    
                    # Create new view for next selection
                    next_view = CardSelectView(
                        self.user_id,
                        self.user_cards,
                        next_available_cards,
                        self.selected_cards,
                        self.selection_number + 1,
                        self.select_instance
                    )
                    
                    # Update the view
                    await interaction.edit_original_response(
                        content=f"Select card {self.selection_number + 1}/{MAX_SELECTED_CARDS}",
                        view=next_view
                    )
                except Exception as e:
                    logger.error(f"Error continuing to next card selection: {e}")
                    logger.error(traceback.format_exc())
                    await interaction.edit_original_response(
                        content="An error occurred while processing your selection. Please try again.",
                        view=None
                    )
        except Exception as e:
            logger.error(f"Error in card select callback: {e}")
            logger.error(traceback.format_exc())
            try:
                await interaction.edit_original_response(
                    content="An error occurred while processing your selection. Please try again.",
                    view=None
                )
            except:
                pass
    
    def create_confirmation_embed(self):
        """Create an embed confirming the card selection"""
        try:
            embed = discord.Embed(
                title="Cards Selected",
                description="You have successfully selected the following cards:",
                color=discord.Color.green()
            )
            
            for i, card in enumerate(self.selected_cards, 1):
                embed.add_field(
                    name=f"{i}. {card.get('player_name', 'Unknown')}",
                    value=f"Level: {card.get('level', 0)} | OVR: {card.get('ovr', 0)} | Type: {card.get('card_type', 'Unknown')}",
                    inline=False
                )
            
            return embed
        except Exception as e:
            logger.error(f"Error creating confirmation embed: {e}")
            logger.error(traceback.format_exc())
            # Return a basic embed if there's an error
            error_embed = discord.Embed(
                title="Cards Selected",
                description="Your cards have been selected, but there was an error displaying details.",
                color=discord.Color.yellow()
            )
            return error_embed
            
    async def on_timeout(self):
        """Handle view timeout"""
        try:
            if self.message and not getattr(self, 'selected_cards', None):  # Use getattr with default to avoid attribute error
                embed = discord.Embed(
                    title="Selection Timed Out",
                    description="You took too long to select a card. Please try again.",
                    color=discord.Color.red()
                )
                await self.message.edit(embed=embed, view=None)
                logger.info(f"Card selection timed out for user {self.user_id}")
        except Exception as e:
            logger.error(f"Error in card select timeout: {e}")
            logger.error(traceback.format_exc())

class Select(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.cards_cache = None
        self.last_cache_time = 0
        self.cache_lock = asyncio.Lock()

    async def get_cached_cards(self):
        """Get cards with caching"""
        current_time = asyncio.get_event_loop().time()
        
        async with self.cache_lock:
            # If cache is valid (less than 1 hour old), return it
            if self.cards_cache is not None and current_time - self.last_cache_time < 3600:
                logger.debug("Using cached cards data")
                return self.cards_cache
            
            # Otherwise, fetch and cache new cards
            try:
                logger.info("Refreshing cards cache")
                self.cards_cache = await SelectDatabaseService.fetch_all_cards()
                self.last_cache_time = current_time
                return self.cards_cache
            except Exception as e:
                logger.error(f"Error refreshing cards cache: {e}")
                logger.error(traceback.format_exc())
                # If we have an existing cache, return it even if expired
                if self.cards_cache is not None:
                    logger.warning("Returning expired cards cache due to error")
                    return self.cards_cache
                return []

    @app_commands.command(name="select", description=f"Choose up to {MAX_SELECTED_CARDS} of your cards to form your active battle team.")
    @check_maintenance()
    async def select(self, interaction: discord.Interaction):
        user_id = str(interaction.user.id)
        
        try:
            # Check rate limit
            if not await check_rate_limit(user_id, "select", 1, COMMAND_COOLDOWN):
                await interaction.response.send_message(
                    f"Please wait before using this command again.",
                    ephemeral=True
                )
                logger.warning(f"Rate limit hit for user {user_id} on select command")
                return
                
            # Defer the response to avoid timeout
            await interaction.response.defer(thinking=True)
            
            try:
                # Check if the user exists in the database
                user_data = await SelectDatabaseService.get_user_data(user_id)
            except Exception as e:
                logger.error(f"Error fetching user data: {e}")
                logger.error(traceback.format_exc())
                await interaction.followup.send(
                    "An error occurred while checking your account. Please try again.",
                    ephemeral=True
                )
                return

            if not user_data:
                await interaction.followup.send(
                    "You don't have an account. Please use the `/reset` command to create one.",
                    ephemeral=True
                )
                logger.info(f"User {user_id} attempted to select cards without an account")
                return

            # Get the user's cards
            user_cards = user_data.get("cards", []) if isinstance(user_data, dict) else []
            
            if not user_cards:
                await interaction.followup.send(
                    "You don't have any cards to select!",
                    ephemeral=True
                )
                logger.info(f"User {user_id} attempted to select cards with no cards")
                return

            # Check how many unique player names are available
            unique_player_names = {card.get('player_name') for card in user_cards if 'player_name' in card}
            if len(unique_player_names) < MAX_SELECTED_CARDS:
                await interaction.followup.send(
                    f"You don't have enough unique cards for selection. You need at least {MAX_SELECTED_CARDS} unique cards.",
                    ephemeral=True
                )
                logger.info(f"User {user_id} attempted to select cards with insufficient unique cards: {len(unique_player_names)}")
                return

            # Start the selection process - create initial view
            selected_cards = []
            available_cards = user_cards.copy()  # Start with all cards available
            
            view = CardSelectView(
                user_id,
                user_cards,
                available_cards,
                selected_cards,
                1,  # First selection
                self
            )
            
            # Send the initial selection message
            message = await interaction.followup.send(
                content=f"Select card 1/{MAX_SELECTED_CARDS}",
                view=view
            )
            view.message = message
            logger.info(f"Started card selection process for user {user_id}")
            
        except Exception as e:
            logger.error(f"Error in select command: {e}")
            logger.error(traceback.format_exc())
            try:
                await interaction.followup.send(
                    "An error occurred while processing your request. Please try again.",
                    ephemeral=True
                )
            except:
                try:
                    await interaction.response.send_message(
                        "An error occurred while processing your request. Please try again.",
                        ephemeral=True
                    )
                except:
                    pass

async def setup(bot):
    await bot.add_cog(Select(bot))
    logger.info("Select cog loaded successfully")
