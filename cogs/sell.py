import discord
from discord.ext import commands
from discord import app_commands
from config import users_collection, active_sell_transactions, cards_collection, check_rate_limit
from views.sell_view import SellCardView, MultipleCardSellView
import logging
import traceback
import asyncio
from functools import wraps
from datetime import datetime, timedelta

# Set up logging with proper format
logger = logging.getLogger(__name__)

# Constants
COMMAND_COOLDOWN = 5  # seconds between sell commands
CACHE_DURATION_HOURS = 1  # hours to cache card data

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
class SellDatabaseService:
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

class Sell(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.card_cache = []
        self.last_cache_update = None
        self.cache_duration = timedelta(hours=CACHE_DURATION_HOURS)

    async def fetch_cards_from_db(self):
        """Fetch all cards from the MongoDB collection with caching."""
        try:
            current_time = datetime.now()
            
            # If we have cached cards and the cache is still fresh, use the cache
            if self.card_cache and self.last_cache_update and (current_time - self.last_cache_update < self.cache_duration):
                logger.debug("Using cached cards")
                return self.card_cache
            
            # Otherwise fetch from the database and update the cache
            cards = await SellDatabaseService.fetch_all_cards()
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

    @app_commands.command(name="sell", description="Sell a WWE superstar card")
    async def sell(self, interaction: discord.Interaction, player_name: str):
        user_id = str(interaction.user.id)
        
        try:
            # Check rate limit
            if not await check_rate_limit(user_id, "sell", 1, COMMAND_COOLDOWN):
                await interaction.response.send_message(
                    f"Please wait before using this command again.",
                    ephemeral=True
                )
                logger.warning(f"Rate limit hit for user {user_id} on sell command")
                return
            
            # Defer the response to avoid timeout
            await interaction.response.defer(thinking=True)

            # Check if user has an active sell transaction
            if user_id in active_sell_transactions:
                await interaction.followup.send(
                    "You already have an active sell transaction! Please complete or cancel it before starting another.",
                    ephemeral=True
                )
                logger.info(f"User {user_id} attempted to start a new sell transaction while having an active one")
                return

            # Get user data from database
            user_data = await SellDatabaseService.get_user_data(user_id)

            if not user_data:
                await interaction.followup.send(
                    "You don't have an account. Please use the `/reset` command to create one.",
                    ephemeral=True
                )
                logger.info(f"User {user_id} attempted to sell without an account")
                return
                
            if "cards" not in user_data or not user_data["cards"]:
                await interaction.followup.send(
                    "You don't have any cards to sell!",
                    ephemeral=True
                )
                logger.info(f"User {user_id} attempted to sell but has no cards")
                return

            # Add user to active transactions
            active_sell_transactions.add(user_id)

            try:
                # Find all cards with matching player name (case insensitive)
                matching_cards = [
                    card for card in user_data["cards"]
                    if card["player_name"].lower() == player_name.lower()
                ]

                if not matching_cards:
                    active_sell_transactions.remove(user_id)  # Remove from active transactions
                    await interaction.followup.send(
                        f"You don't have a card with the name '{player_name}'!",
                        ephemeral=True
                    )
                    logger.info(f"User {user_id} attempted to sell nonexistent card '{player_name}'")
                    return

                if len(matching_cards) == 1:
                    # If only one card, use the single card sell view
                    card = matching_cards[0]
                    embed = discord.Embed(
                        title=f"Sell {card['player_name']}",
                        description=f"**Sale Value**: `{card['sale_value']:,}` <:wcoin:1345744175068352543>",
                        color=discord.Color.blue()
                    )

                    # Use card image URL instead of file attachment
                    if card.get("card_image_url"):
                        embed.set_image(url=card["card_image_url"])

                    view = SellCardView(card, user_id)  # Pass user_id to view
                    await interaction.followup.send(embed=embed, view=view)
                    view.message = await interaction.original_response()
                    logger.info(f"User {user_id} initiated sell for '{card['player_name']}' (ID: {card['_id']})")
                else:
                    # If multiple cards, use the dropdown selection
                    embed = discord.Embed(
                        title=f"Multiple {player_name} Cards Found",
                        description="Please select which card you want to sell. You have 60 seconds to make your selection.",
                        color=discord.Color.blue()
                    )
                    
                    # Add a summary of available cards
                    for i, card in enumerate(matching_cards[:5]):  # Show only first 5 if there are too many
                        embed.add_field(
                            name=f"Card {i+1}",
                            value=f"Level: {card['level']}, OVR: {card['ovr']}\nValue: {card['sale_value']:,} coins",
                            inline=True
                        )
                    
                    if len(matching_cards) > 5:
                        embed.add_field(
                            name="More cards",
                            value=f"And {len(matching_cards) - 5} more...",
                            inline=False
                        )

                    # We'll keep the dropdown options but simplify the display in embed
                    view = MultipleCardSellView(matching_cards, user_id)  # Pass user_id to view
                    await interaction.followup.send(embed=embed, view=view)
                    view.message = await interaction.original_response()
                    logger.info(f"User {user_id} initiated selection between {len(matching_cards)} '{player_name}' cards")

            except Exception as e:
                # Remove from active transactions if any error occurs
                if user_id in active_sell_transactions:
                    active_sell_transactions.remove(user_id)
                logger.error(f"Error in sell command: {e}")
                logger.error(traceback.format_exc())
                await interaction.followup.send(
                    "An error occurred while processing your sell request. Please try again.",
                    ephemeral=True
                )
                
        except Exception as e:
            # Make sure to handle any outer exceptions
            if user_id in active_sell_transactions:
                active_sell_transactions.remove(user_id)
            logger.error(f"Error in sell command: {e}")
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
    await bot.add_cog(Sell(bot))
    logger.info("Sell cog loaded successfully")
