import discord
from discord.ext import commands
from discord import app_commands
from utilss.checks import check_maintenance
import logging
import traceback
import asyncio
from typing import cast
from motor.motor_asyncio import AsyncIOMotorCursor
from functools import wraps
from db import db
from config import active_buy_transactions, check_rate_limit
from views.buy_view import BuyCardView, MultipleCardBuyView

# Set up logging with proper format
logger = logging.getLogger(__name__)

# Constants
COMMAND_COOLDOWN = 10
CARD_CACHE_DURATION = 600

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
class BuyDatabaseService:
    @staticmethod
    @with_database_retry()
    async def get_user_data(user_id): # type: ignore
        """Get user data with retry mechanism"""
        return await db.users.find_one({"user_id": user_id})
    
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

class Buy(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.cards_cache = None
        self.last_cache_time = 0
        self.cache_lock = asyncio.Lock()

    async def get_cached_cards(self):
        """Get cards with caching"""
        current_time = asyncio.get_event_loop().time()
        
        async with self.cache_lock:
            # If cache is valid, return it
            if self.cards_cache is not None and current_time - self.last_cache_time < CARD_CACHE_DURATION:
                logger.debug("Using cached cards data")
                return self.cards_cache
            
            # Otherwise, fetch and cache new cards
            try:
                logger.info("Refreshing cards cache")
                self.cards_cache = await BuyDatabaseService.fetch_all_cards()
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
            
    @app_commands.command(name="buy", description="Buy a superstar card from the market to add to your collection.")
    @check_maintenance()
    async def buy(self, interaction: discord.Interaction, player: str):
        user_id = str(interaction.user.id)
        
        try:
            # Check rate limit
            if not await check_rate_limit(user_id, "buy", 1, COMMAND_COOLDOWN):
                await interaction.response.send_message(
                    f"Please wait before using this command again.",
                    ephemeral=True
                )
                logger.warning(f"Rate limit hit for user {user_id} on buy command")
                return
                
            # Defer the response to handle longer operations
            await interaction.response.defer(thinking=True)
            
            # Check if the user exists in the database
            user_data = await BuyDatabaseService.get_user_data(user_id)

            if not user_data:
                await interaction.followup.send(
                    "You don't have an account. Please use the `/reset` command to create one.",
                    ephemeral=True
                )
                logger.info(f"User {user_id} attempted to buy without an account")
                return
            
            # Check if user has an active buy transaction
            if user_id in active_buy_transactions:
                await interaction.followup.send(
                    "You already have an active buy transaction! Please complete or cancel it before starting another.",
                    ephemeral=True
                )
                logger.warning(f"User {user_id} attempted to start multiple buy transactions")
                return
            
            # Add user to active transactions
            active_buy_transactions.add(user_id)
            logger.info(f"User {user_id} started buy transaction for player: {player}")

            try:
                # Fetch cards from cache or MongoDB
                cards = await self.get_cached_cards()
                if not cards:
                    active_buy_transactions.remove(user_id)
                    await interaction.followup.send(
                        "No cards available for purchase at the moment. Please try again later.",
                        ephemeral=True
                    )
                    logger.warning("Buy command returned empty cards list")
                    return
                    
                # Find all cards that partially match player name (case insensitive)
                matching_cards = [
                    selected_card for selected_card in cards 
                    if player.lower() in selected_card['player_name'].lower()
                ]
                
                if not matching_cards:
                    active_buy_transactions.remove(user_id)
                    await interaction.followup.send(
                        f"No cards found matching '{player}'!",
                        ephemeral=True
                    )
                    logger.info(f"User {user_id} searched for non-existent card: {player}")
                    return
                
                # Get user's current cards
                user_cards = user_data.get("cards", []) if isinstance(user_data, dict) else []
                
                if len(matching_cards) == 1:
                    await self.handle_single_card_purchase(interaction, matching_cards[0], user_cards, user_data, user_id)
                else:
                    await self.handle_multiple_card_purchase(interaction, matching_cards, user_cards, user_data, user_id, player)
                   
            except Exception as e:
                if user_id in active_buy_transactions:
                    active_buy_transactions.remove(user_id)
                logger.error(f"Error processing buy command for user {user_id}: {e}")
                logger.error(traceback.format_exc())
                await interaction.followup.send(
                    "An error occurred while processing your purchase. Please try again.",
                    ephemeral=True
                )
        except Exception as e:
            logger.error(f"Error in buy command for user {user_id}: {e}")
            logger.error(traceback.format_exc())
            
            # Handle errors differently based on whether we've already deferred
            try:
                await interaction.followup.send(
                    "An error occurred while processing your purchase. Please try again.",
                    ephemeral=True
                )
            except:
                try:
                    await interaction.response.send_message(
                        "An error occurred while processing your purchase. Please try again.",
                        ephemeral=True
                    )
                except:
                    pass
                    
            # Ensure user is removed from active transactions in case of error
            if user_id in active_buy_transactions:
                active_buy_transactions.remove(user_id)
                logger.info(f"Removed user {user_id} from active transactions due to error")

    async def handle_single_card_purchase(self, interaction, selected_card, user_cards, user_data, user_id):
        """Handle purchase flow for a single card"""
        try:
            # Check if user already has this card
            already_owns = False
            for card in user_cards:
                if (card["player_name"].lower() == selected_card["player_name"].lower() and 
                    card["card_type"] == selected_card["card_type"]):
                    already_owns = True
                    break
            user_balance = user_data.get("balance", 0) if isinstance(user_data, dict) else 0
            insufficient_balance = user_balance < selected_card["value"]
            
            embed = discord.Embed(
                description=f"**Price**: `{selected_card['value']:,}` <:wcoin:1345744175068352543>",
                color=discord.Color.blue()
            )
            
            # Create embed with image from card data
            if selected_card.get("card_image_url"):
                embed.set_image(url=selected_card["card_image_url"])
            
            if already_owns:
                embed.set_footer(text="⭐ Player is already exist in stars")
                # Create empty view instead of None
                view = discord.ui.View()
                # Already remove from active transactions
                if user_id in active_buy_transactions:
                    active_buy_transactions.remove(user_id)
                logger.info(f"User {user_id} already owns card: {selected_card['player_name']} ({selected_card['card_type']})")
            elif insufficient_balance:
                embed.set_footer(text=f"⚠️ Insufficient balance! You need {selected_card['value'] - user_balance:,} more coins.")
                # Create empty view instead of None
                view = discord.ui.View()
                # Already remove from active transactions
                if user_id in active_buy_transactions:
                    active_buy_transactions.remove(user_id)
                logger.info(f"User {user_id} has insufficient balance for card: {selected_card['player_name']} ({selected_card['card_type']})")
            else:
                view = BuyCardView(selected_card, user_balance, user_id)
                logger.info(f"Presenting buy option to user {user_id} for card: {selected_card['player_name']} ({selected_card['card_type']})")
            
            message = await interaction.followup.send(embed=embed, view=view)
            if isinstance(view, BuyCardView):
                view.message = message
        except Exception as e:
            if user_id in active_buy_transactions:
                active_buy_transactions.remove(user_id)
            logger.error(f"Error in handle_single_card_purchase for user {user_id}: {e}")
            logger.error(traceback.format_exc())
            await interaction.followup.send(
                "An error occurred while processing your purchase. Please try again.",
                ephemeral=True
            )

    async def handle_multiple_card_purchase(self, interaction, matching_cards, user_cards, user_data, user_id, player):
        """Handle multiple matching cards by showing a list of names"""
        try:
            # Create a list of unique player names from the matching cards
            unique_players = []
            for card in matching_cards:
                player_full_name = f"{card['player_name']} ({card['card_type']})"
                if player_full_name not in unique_players:
                    unique_players.append(player_full_name)
            
            # Create the embed with the list of names
            embed = discord.Embed(
                title="Multiple players found",
                description="Use command with full name:",
                color=discord.Color.blue()
            )
            
            # Add bullet points for each player
            players_list = "\n".join([f"- {player}" for player in unique_players])
            embed.description = f"```yaml\n{players_list}\n```"
            
            # Remove user from active transactions since we're not proceeding with purchase
            if user_id in active_buy_transactions:
                active_buy_transactions.remove(user_id)
            
            await interaction.followup.send(embed=embed)
            logger.info(f"User {user_id} was shown multiple card options for player: {player}")
            
        except Exception as e:
            if user_id in active_buy_transactions:
                active_buy_transactions.remove(user_id)
            logger.error(f"Error in handle_multiple_card_purchase for user {user_id}: {e}")
            logger.error(traceback.format_exc())
            await interaction.followup.send(
                "An error occurred while processing your purchase. Please try again.",
                ephemeral=True
            )

async def setup(bot):
    await bot.add_cog(Buy(bot))
    logger.info("Buy cog loaded successfully")
