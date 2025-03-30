import discord
from discord.ext import commands
from discord import app_commands
from config import users_collection, active_sell_transactions, check_rate_limit
from views.multisell_view import ConfirmMultisellView, MultisellDatabaseService
import logging
import traceback
import asyncio
from functools import wraps
from datetime import datetime, timedelta

# Set up logging with proper format
logger = logging.getLogger(__name__)

# Constants
COMMAND_COOLDOWN = 300  # 5 minutes (300 seconds) between multisell commands

class Multisell(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.command_usage = {}  # Track command usage for rate limiting
        logger.info("Multisell cog initialized")

    @app_commands.command(name="multisell", description="Sell multiple cards based on their ID range")
    @app_commands.describe(
        start_id="Starting card ID (inclusive)",
        end_id="Ending card ID (inclusive)"
    )
    async def multisell(
        self, 
        interaction: discord.Interaction, 
        start_id: int, 
        end_id: int
    ):
        user_id = str(interaction.user.id)
        
        try:
            # Check rate limit (5 minute cooldown)
            if not await check_rate_limit(user_id, "multisell", 1, COMMAND_COOLDOWN):
                cooldown_remaining = self.command_usage.get(user_id, {}).get("multisell", 0) + COMMAND_COOLDOWN - int(datetime.now().timestamp())
                minutes, seconds = divmod(max(0, cooldown_remaining), 60)
                
                await interaction.response.send_message(
                    f"This command is on cooldown. Please wait {int(minutes)} minutes and {int(seconds)} seconds before trying again.",
                    ephemeral=True
                )
                logger.warning(f"Rate limit hit for user {user_id} on multisell command")
                return
            
            # Store command usage timestamp for our own tracking
            if user_id not in self.command_usage:
                self.command_usage[user_id] = {}
            self.command_usage[user_id]["multisell"] = int(datetime.now().timestamp())
            
            # Defer the response to avoid timeout
            await interaction.response.defer(thinking=True)

            # Check if user has an active sell transaction
            if user_id in active_sell_transactions:
                await interaction.followup.send(
                    "You already have an active sell transaction! Please complete or cancel it before starting another.",
                    ephemeral=True
                )
                logger.info(f"User {user_id} attempted to start a new multisell transaction while having an active one")
                return

            # Get user data from database
            user_data = await MultisellDatabaseService.get_user_data(user_id)

            if not user_data:
                await interaction.followup.send(
                    "You don't have an account. Please use the `/reset` command to create one.",
                    ephemeral=True
                )
                logger.info(f"User {user_id} attempted to multisell without an account")
                return
                
            if "cards" not in user_data or not user_data["cards"]:
                await interaction.followup.send(
                    "You don't have any cards to sell!",
                    ephemeral=True
                )
                logger.info(f"User {user_id} attempted to multisell but has no cards")
                return
                
            # Validate ID range inputs
            if start_id < 0 or end_id < 0:
                await interaction.followup.send(
                    "Card IDs must be positive numbers.",
                    ephemeral=True
                )
                logger.warning(f"User {user_id} provided negative card IDs: {start_id}, {end_id}")
                return
                
            # Get the maximum card ID
            max_card_id = max(card.get("_id", 0) for card in user_data["cards"] if isinstance(card.get("_id"), int))
            
            if start_id > max_card_id and end_id > max_card_id:
                await interaction.followup.send(
                    f"You don't have any cards with IDs in range {start_id}-{end_id}. Your highest card ID is {max_card_id}.",
                    ephemeral=True
                )
                logger.info(f"User {user_id} attempted to multisell with ID range {start_id}-{end_id} exceeding max ID {max_card_id}")
                return

            # Add user to active transactions
            active_sell_transactions.add(user_id)

            try:
                # Ensure start_id is less than or equal to end_id
                if start_id > end_id:
                    start_id, end_id = end_id, start_id
                
                # Find cards in the specified ID range
                cards_to_sell = []
                total_value = 0
                
                for card in user_data["cards"]:
                    card_id = card.get("_id")
                    if card_id is not None and start_id <= card_id <= end_id:
                        cards_to_sell.append(card)
                        total_value += card.get("sale_value", 0)
                
                if not cards_to_sell:
                    active_sell_transactions.remove(user_id)  # Remove from active transactions
                    await interaction.followup.send(
                        f"No cards found in the ID range {start_id}-{end_id}.",
                        ephemeral=True
                    )
                    logger.info(f"User {user_id} attempted to multisell but no cards found in range {start_id}-{end_id}")
                    return
                
                # Prepare confirmation message with card list
                card_count_by_type = {}
                card_total_by_rarities = {}
                
                for card in cards_to_sell:
                    player_name = card.get("player_name", "Unknown")
                    card_rarity = card.get("card_type", "Common")
                    
                    # Count by player name
                    if player_name in card_count_by_type:
                        card_count_by_type[player_name] += 1
                    else:
                        card_count_by_type[player_name] = 1
                        
                    # Track rarity distribution
                    if card_rarity in card_total_by_rarities:
                        card_total_by_rarities[card_rarity] += 1
                    else:
                        card_total_by_rarities[card_rarity] = 1
                
                # Create card list for display
                card_list = ""
                for player_name, count in card_count_by_type.items():
                    if count > 1:
                        card_list += f"• {player_name} (×{count})\n"
                    else:
                        card_list += f"• {player_name}\n"
                    
                # Create rarity distribution for display    
                rarity_distribution = ""
                for rarity, count in card_total_by_rarities.items():
                    rarity_distribution += f"{rarity}: {count} cards\n"
                
                # Create confirmation embed
                embed = discord.Embed(
                    title=f"Confirm Multisell: ID Range {start_id}-{end_id}",
                    description=f"Are you sure you want to sell **{len(cards_to_sell)} cards** for a total of **{total_value:,}** <:wcoin:1345744175068352543>?",
                    color=discord.Color.blue()
                )
                
                if card_list:
                    # If the card list is too long, summarize it
                    if len(card_list) > 1024:
                        unique_cards = len(card_count_by_type)
                        embed.add_field(
                            name=f"Cards to Sell ({unique_cards} unique wrestlers)",
                            value=f"*Too many cards to display individually. Selling {len(cards_to_sell)} cards total.*",
                            inline=False
                        )
                    else:
                        embed.add_field(name="Cards to Sell", value=card_list[:1024], inline=False)
                    
                # Add rarity distribution field
                if len(card_total_by_rarities) > 0:
                    embed.add_field(name="Rarity Distribution", value=rarity_distribution, inline=True)
                
                # Warning about selected cards
                selected_cards = user_data.get("selected_cards", [])
                selected_in_range = False
                for card in selected_cards:
                    card_id = card.get("_id")
                    if card_id is not None and start_id <= card_id <= end_id:
                        selected_in_range = True
                        break
                
                if selected_in_range:
                    embed.add_field(
                        name="⚠️ Warning",
                        value="Some cards in this range are in your currently selected team. They will be removed from your team if sold.",
                        inline=False
                    )
                
                # Create confirmation view
                view = ConfirmMultisellView(user_id, start_id, end_id, cards_to_sell, total_value)
                message = await interaction.followup.send(embed=embed, view=view)
                view.message = message
                logger.info(f"User {user_id} initiated multisell confirmation for {len(cards_to_sell)} cards in range {start_id}-{end_id}")
                
            except Exception as e:
                # Remove from active transactions if any error occurs
                if user_id in active_sell_transactions:
                    active_sell_transactions.remove(user_id)
                logger.error(f"Error in multisell command: {e}")
                logger.error(traceback.format_exc())
                await interaction.followup.send(
                    "An error occurred while processing your multisell request. Please try again.",
                    ephemeral=True
                )
                
        except Exception as e:
            # Make sure to handle any outer exceptions
            if user_id in active_sell_transactions:
                active_sell_transactions.remove(user_id)
            logger.error(f"Error in multisell command: {e}")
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
    await bot.add_cog(Multisell(bot))
    logger.info("Multisell cog loaded successfully") 