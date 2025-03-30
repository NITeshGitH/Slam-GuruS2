import discord
from discord.ext import commands
from discord import app_commands
import logging
import traceback
import asyncio
from functools import wraps
from config import users_collection, active_buy_transactions, cards_collection, check_rate_limit
from views.buy_view import BuyCardView, MultipleCardBuyView

# Set up logging with proper format
logger = logging.getLogger(__name__)

# Constants
COMMAND_COOLDOWN = 10  # seconds between buy command uses
CARD_CACHE_DURATION = 600  # cache cards for 10 minutes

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
    async def get_user_data(user_id):
        """Get user data with retry mechanism"""
        return await users_collection.find_one({"user_id": user_id})
    
    @staticmethod
    @with_database_retry()
    async def fetch_all_cards():
        """Fetch all cards with retry mechanism"""
        try:
            cards = await cards_collection.find().to_list(length=None)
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
            
    @app_commands.command(name="buy", description="Buy a WWE superstar card")
    async def buy(self, interaction: discord.Interaction, player_name: str):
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
            logger.info(f"User {user_id} started buy transaction for player: {player_name}")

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
                    
                # Find all cards with matching player name (case insensitive)
                matching_cards = [
                    selected_card for selected_card in cards 
                    if selected_card['player_name'].lower() == player_name.lower()
                ]
                
                if not matching_cards:
                    active_buy_transactions.remove(user_id)
                    await interaction.followup.send(
                        f"No cards found with the name '{player_name}'!",
                        ephemeral=True
                    )
                    logger.info(f"User {user_id} searched for non-existent card: {player_name}")
                    return
                
                # Get user's current cards
                user_cards = user_data.get("cards", [])
                
                if len(matching_cards) == 1:
                    await self.handle_single_card_purchase(interaction, matching_cards[0], user_cards, user_data, user_id)
                else:
                    await self.handle_multiple_card_purchase(interaction, matching_cards, user_cards, user_data, user_id, player_name)
                   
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
                    pass  # Last resort if all else fails
                    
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
            
            # Check if user has enough balance
            if user_data.get("balance", 0) < selected_card["value"]:
                active_buy_transactions.remove(user_id)
                await interaction.followup.send(
                    f"You don't have enough coins to buy this card! You need {selected_card['value']:,} <:wcoin:1345744175068352543>",
                    ephemeral=True
                )
                logger.info(f"User {user_id} has insufficient balance for card: {selected_card['player_name']} ({selected_card['card_type']})")
                return
            
            embed = discord.Embed(
                description=f"**Price**: `{selected_card['value']:,}` <:wcoin:1345744175068352543>",
                color=discord.Color.blue()
            )
            
            # Create embed with image from card data
            if selected_card.get("card_image_url"):
                embed.set_image(url=selected_card["card_image_url"])
            
            if already_owns:
                embed.set_footer(text="⭐ Player is already exist in stars")
                # Create disabled view
                view = discord.ui.View()
                buy_button = discord.ui.Button(style=discord.ButtonStyle.gray, label="Buy", emoji="<:claim:1345629396215791616>", disabled=True)
                cancel_button = discord.ui.Button(style=discord.ButtonStyle.gray, label="Cancel", emoji="<:sell:1345627441351360574>", disabled=True)
                view.add_item(buy_button)
                view.add_item(cancel_button)
                active_buy_transactions.remove(user_id)
                logger.info(f"User {user_id} already owns card: {selected_card['player_name']} ({selected_card['card_type']})")
            else:
                view = BuyCardView(selected_card, user_data.get("balance", 0), user_id)
                logger.info(f"Presenting buy option to user {user_id} for card: {selected_card['player_name']} ({selected_card['card_type']})")
            
            message = await interaction.followup.send(embed=embed, view=view)
            if not already_owns:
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

    async def handle_multiple_card_purchase(self, interaction, matching_cards, user_cards, user_data, user_id, player_name):
        """Handle purchase flow for multiple matching cards"""
        try:
            # Check if user already owns any of the matching cards
            for card in matching_cards:
                card["already_owns"] = False
                for user_card in user_cards:
                    if (user_card["player_name"].lower() == card["player_name"].lower() and 
                        user_card["card_type"] == card["card_type"]):
                        card["already_owns"] = True
                        break
            
            embed = discord.Embed(
                title=f"Multiple {player_name} Cards Found",
                description="Please select which card you want to buy. You have 60 seconds to make your selection.",
                color=discord.Color.blue()
            )
            
            for i, selected_card in enumerate(matching_cards, 1):
                ownership_status = " (Already owned)" if selected_card.get("already_owns", False) else ""
                embed.add_field(
                    name=f"Card {i} ({selected_card['card_type']}){ownership_status}",
                    value=f"Buying Price: {selected_card['value']:,} <:wcoin:1345744175068352543>\n"
                            f"Ovr: {selected_card['ovr']}\n"
                            f"Total Attributes: {selected_card['total_attribute']}",
                    inline=True
                )
            
            view = MultipleCardBuyView(matching_cards, user_data.get("balance", 0), user_id, user_cards)
            message = await interaction.followup.send(embed=embed, view=view)
            view.message = message
            logger.info(f"Presenting multiple card options to user {user_id} for player: {player_name}")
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

