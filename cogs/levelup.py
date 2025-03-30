import discord
from discord.ext import commands
from discord import app_commands
from discord.ui import Select, View, Button
from config import users_collection, check_rate_limit
import logging
import traceback
import asyncio
from functools import wraps

# Set up logging with proper format
logger = logging.getLogger(__name__)

# Constants
COMMAND_COOLDOWN = 5  # seconds between levelup command uses
MAX_LEVEL = 100
XP_STAR_EMOJI = "<:xpstar:1345629381519577108>"  # XP star emoji constant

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
class LevelUpDatabaseService:
    @staticmethod
    @with_database_retry()
    async def get_user_data(user_id):
        """Get user data with retry mechanism"""
        return await users_collection.find_one({"user_id": user_id})
    
    @staticmethod
    @with_database_retry()
    async def update_card_level(user_id, card_id, level_increase, xp_cost, selected_card_index=-1):
        """Update card level and deduct XP stars with retry mechanism"""
        # Prepare update operations
        update_operations = {
            "$inc": {
                "cards.$.level": level_increase,
                "xp_star": -xp_cost
            }
        }
        
        # If the card is in selected_cards, update it there too
        if selected_card_index >= 0:
            update_operations["$inc"][f"selected_cards.{selected_card_index}.level"] = level_increase
            
        # Update card level and deduct XP Stars
        return await users_collection.update_one(
            {
                "user_id": user_id,
                "cards._id": card_id
            },
            update_operations
        )

class CardSelect(Select):
    def __init__(self, cards, user_id):
        options = []
        for card in cards:
            # Only show cards that aren't max level
            if card.get('level', 0) < MAX_LEVEL:
                options.append(discord.SelectOption(
                    label=f"{card['player_name']} (Level {card.get('level', 0)})",
                    description=f"Next level requires {card.get('level', 0) + 1} XP Stars",
                    value=str(card['_id']),
                    default=False
                ))
        
        super().__init__(
            placeholder="Choose a card to level up...",
            options=options,
            min_values=1,
            max_values=1
        )
        self.cards = cards
        self.user_id = user_id

    async def callback(self, interaction: discord.Interaction):
        try:
            if str(interaction.user.id) != self.user_id:
                await interaction.response.send_message("You cannot use this selection!", ephemeral=True)
                logger.warning(f"User {interaction.user.id} attempted to use selection belonging to {self.user_id}")
                return

            selected_card = next(card for card in self.cards if str(card['_id']) == self.values[0])
            current_level = selected_card.get('level', 0)
            next_level = current_level + 1
            xp_stars_needed = next_level

            logger.info(f"User {self.user_id} selected {selected_card['player_name']} for level up from level {current_level} to {next_level}")

            # Get user's current XP Stars
            try:
                user_data = await LevelUpDatabaseService.get_user_data(self.user_id)
                current_xp_stars = user_data.get('xp_star', 0)
            except Exception as e:
                logger.error(f"Error fetching user data for XP stars check: {e}")
                logger.error(traceback.format_exc())
                await interaction.response.send_message(
                    "An error occurred while checking your XP Stars. Please try again.",
                    ephemeral=True
                )
                return

            if current_xp_stars < xp_stars_needed:
                await interaction.response.send_message(
                    f"You need {xp_stars_needed} {XP_STAR_EMOJI} to level up this card, but you only have {current_xp_stars} {XP_STAR_EMOJI}!",
                    ephemeral=True
                )
                logger.info(f"User {self.user_id} lacks XP stars for level up: has {current_xp_stars}, needs {xp_stars_needed}")
                return
                
            # Show confirmation
            confirm_view = ConfirmLevelUpView(self.user_id, selected_card, current_level, next_level, xp_stars_needed, current_xp_stars)
            
            embed = discord.Embed(
                title="Confirm Level Up",
                description=f"Are you sure you want to level up **{selected_card['player_name']}** from level {current_level} to level {next_level}?\nThis will cost {xp_stars_needed} {XP_STAR_EMOJI}.",
                color=discord.Color.gold()
            )
            embed.add_field(name=f"Current {XP_STAR_EMOJI}", value=str(current_xp_stars), inline=True)
            embed.add_field(name=f"Remaining After Level Up", value=str(current_xp_stars - xp_stars_needed), inline=True)
            
            if selected_card.get("card_image_url"):
                embed.set_image(url=selected_card["card_image_url"])
            
            await interaction.response.edit_message(embed=embed, view=confirm_view)
            confirm_view.message = await interaction.original_response()
        except Exception as e:
            logger.error(f"Error in CardSelect callback: {e}")
            logger.error(traceback.format_exc())
            try:
                await interaction.response.send_message(
                    "An error occurred while processing your card selection. Please try again.",
                    ephemeral=True
                )
            except:
                pass

class ConfirmLevelUpView(View):
    def __init__(self, user_id, card, current_level, next_level, xp_stars_needed, current_xp_stars):
        super().__init__(timeout=60.0)
        self.user_id = user_id
        self.card = card
        self.current_level = current_level
        self.next_level = next_level
        self.xp_stars_needed = xp_stars_needed
        self.current_xp_stars = current_xp_stars
        self.message = None
        
        # Add confirm button
        confirm_button = Button(style=discord.ButtonStyle.gray, label="Confirm", emoji="<:claim:1345629396215791616>", custom_id="confirm")
        confirm_button.callback = self.confirm_callback
        self.add_item(confirm_button)
        
        # Add cancel button
        cancel_button = Button(style=discord.ButtonStyle.gray, label="Cancel", emoji="<:sell:1345627441351360574>", custom_id="cancel")
        cancel_button.callback = self.cancel_callback
        self.add_item(cancel_button)
    
    async def confirm_callback(self, interaction: discord.Interaction):
        try:
            if str(interaction.user.id) != self.user_id:
                await interaction.response.send_message("You cannot use this button!", ephemeral=True)
                logger.warning(f"User {interaction.user.id} attempted to use button belonging to {self.user_id}")
                return
                
            # Get the user's data to check if the card is in selected_cards
            try:
                user_data = await LevelUpDatabaseService.get_user_data(self.user_id)
                
                # Verify user still has enough XP stars (could have changed since first check)
                current_xp_stars = user_data.get('xp_star', 0)
                if current_xp_stars < self.xp_stars_needed:
                    await interaction.response.send_message(
                        f"You need {self.xp_stars_needed} {XP_STAR_EMOJI} to level up this card, but you only have {current_xp_stars} {XP_STAR_EMOJI}!",
                        ephemeral=True
                    )
                    logger.info(f"User {self.user_id} no longer has enough XP stars for level up")
                    return
                    
                selected_cards = user_data.get("selected_cards", [])
            except Exception as e:
                logger.error(f"Error fetching user data for confirm: {e}")
                logger.error(traceback.format_exc())
                await interaction.response.send_message(
                    "An error occurred while checking your cards. Please try again.",
                    ephemeral=True
                )
                return
            
            # Check if the card is in the selected_cards array
            is_selected = False
            selected_card_index = -1
            for i, card in enumerate(selected_cards):
                if str(card.get('_id', '')) == str(self.card['_id']):
                    is_selected = True
                    selected_card_index = i
                    break
                    
            logger.info(f"Leveling up card {self.card['player_name']} for user {self.user_id}, card is{'' if is_selected else ' not'} in selected cards")
            
            try:
                # Update card level and deduct XP Stars
                result = await LevelUpDatabaseService.update_card_level(
                    self.user_id,
                    self.card['_id'],
                    1,  # level increase
                    self.xp_stars_needed,
                    selected_card_index
                )
            except Exception as e:
                logger.error(f"Error updating card level: {e}")
                logger.error(traceback.format_exc())
                await interaction.response.send_message(
                    "An error occurred while leveling up your card. Please try again.",
                    ephemeral=True
                )
                return

            if result.modified_count > 0:
                embed = discord.Embed(
                    title="Card Leveled Up!",
                    description=f"**{self.card['player_name']}** has reached level {self.next_level}!",
                    color=discord.Color.green()
                )
                embed.add_field(name=f"{XP_STAR_EMOJI} Used", value=f"{self.xp_stars_needed}", inline=True)
                embed.add_field(name=f"Remaining {XP_STAR_EMOJI}", value=f"{self.current_xp_stars - self.xp_stars_needed}", inline=True)
                
                # Add a note if the card is in selected team
                if is_selected:
                    embed.add_field(name="Team Status", value="✅ This card is in your team and has been updated.", inline=False)
                
                if self.card.get("card_image_url"):
                    embed.set_image(url=self.card["card_image_url"])
                
                await interaction.response.edit_message(embed=embed, view=None)
                logger.info(f"Successfully leveled up card {self.card['player_name']} to level {self.next_level} for user {self.user_id}")
            else:
                await interaction.response.send_message(
                    "Failed to level up the card. Please try again.",
                    ephemeral=True
                )
                logger.error(f"Database update for card level up returned no modified documents")
        except Exception as e:
            logger.error(f"Error in confirm callback: {e}")
            logger.error(traceback.format_exc())
            try:
                await interaction.response.send_message(
                    "An error occurred while processing your level up. Please try again.",
                    ephemeral=True
                )
            except:
                pass
    
    async def cancel_callback(self, interaction: discord.Interaction):
        try:
            if str(interaction.user.id) != self.user_id:
                await interaction.response.send_message("You cannot use this button!", ephemeral=True)
                logger.warning(f"User {interaction.user.id} attempted to use button belonging to {self.user_id}")
                return
                
            embed = discord.Embed(
                title="Level Up Cancelled",
                description="You decided not to level up this card.",
                color=discord.Color.red()
            )
            await interaction.response.edit_message(embed=embed, view=None)
            logger.info(f"User {self.user_id} cancelled level up for card {self.card['player_name']}")
        except Exception as e:
            logger.error(f"Error in cancel callback: {e}")
            logger.error(traceback.format_exc())
            try:
                await interaction.response.send_message(
                    "An error occurred while canceling. Please try again.",
                    ephemeral=True
                )
            except:
                pass

    async def on_timeout(self):
        try:
            if self.message:
                embed = discord.Embed(
                    title="Level Up Timed Out",
                    description="You took too long to confirm. Level up cancelled.",
                    color=discord.Color.red()
                )
                await self.message.edit(embed=embed, view=None)
                logger.info(f"Level up confirmation timed out for user {self.user_id}")
        except Exception as e:
            logger.error(f"Error in on_timeout: {e}")
            logger.error(traceback.format_exc())

class CardSelectView(View):
    def __init__(self, cards, user_id):
        super().__init__(timeout=60.0)
        self.add_item(CardSelect(cards, user_id))
        self.message = None
        self.user_id = user_id
        
    async def on_timeout(self):
        try:
            if self.message:
                embed = discord.Embed(
                    title="Selection Timed Out",
                    description="You took too long to select a card. Please try again.",
                    color=discord.Color.red()
                )
                await self.message.edit(embed=embed, view=None)
                logger.info(f"Card selection timed out for user {self.user_id}")
        except Exception as e:
            logger.error(f"Error in CardSelectView on_timeout: {e}")
            logger.error(traceback.format_exc())

class LevelUp(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="levelup", description="Level up a card using XP Stars")
    async def levelup(self, interaction: discord.Interaction, card_name: str):
        user_id = str(interaction.user.id)
        
        try:
            # Check rate limit
            if not await check_rate_limit(user_id, "levelup", 1, COMMAND_COOLDOWN):
                await interaction.response.send_message(
                    f"Please wait before using this command again.",
                    ephemeral=True
                )
                logger.warning(f"Rate limit hit for user {user_id} on levelup command")
                return
                
            # Defer response due to potential database operations
            await interaction.response.defer(thinking=True)
            
            try:
                # Check if the user exists in the database
                user_data = await LevelUpDatabaseService.get_user_data(user_id)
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
                logger.info(f"User {user_id} attempted to level up without an account")
                return

            # Get all cards matching the name (case insensitive)
            cards = [
                card for card in user_data.get("cards", [])
                if card["player_name"].lower() == card_name.lower()
            ]

            if not cards:
                await interaction.followup.send(
                    f"You don't have any cards named '{card_name}'!",
                    ephemeral=True
                )
                logger.info(f"User {user_id} attempted to level up non-existent card: {card_name}")
                return

            # Filter out max level cards
            available_cards = [card for card in cards if card.get('level', 0) < MAX_LEVEL]
            
            if not available_cards:
                await interaction.followup.send(
                    f"All your '{card_name}' cards are already at max level ({MAX_LEVEL})!",
                    ephemeral=True
                )
                logger.info(f"User {user_id} attempted to level up maxed out card: {card_name}")
                return

            if len(available_cards) == 1:
                # If only one card, proceed directly to level up confirmation
                card = available_cards[0]
                current_level = card.get('level', 0)
                next_level = current_level + 1
                xp_stars_needed = next_level

                # Check if user has enough XP Stars
                current_xp_stars = user_data.get('xp_star', 0)
                if current_xp_stars < xp_stars_needed:
                    await interaction.followup.send(
                        f"You need {xp_stars_needed} {XP_STAR_EMOJI} to level up this card, but you only have {current_xp_stars} {XP_STAR_EMOJI}!",
                        ephemeral=True
                    )
                    logger.info(f"User {user_id} lacks XP stars for level up: has {current_xp_stars}, needs {xp_stars_needed}")
                    return
                    
                # Show confirmation
                confirm_view = ConfirmLevelUpView(user_id, card, current_level, next_level, xp_stars_needed, current_xp_stars)
                
                embed = discord.Embed(
                    title="Confirm Level Up",
                    description=f"Are you sure you want to level up **{card['player_name']}** from level {current_level} to level {next_level}?\nThis will cost {xp_stars_needed} {XP_STAR_EMOJI}.",
                    color=discord.Color.gold()
                )
                embed.add_field(name=f"Current {XP_STAR_EMOJI}", value=str(current_xp_stars), inline=True)
                embed.add_field(name=f"Remaining After Level Up", value=str(current_xp_stars - xp_stars_needed), inline=True)
                
                if card.get("card_image_url"):
                    embed.set_image(url=card["card_image_url"])
                
                message = await interaction.followup.send(embed=embed, view=confirm_view)
                confirm_view.message = message
                logger.info(f"Showing level up confirmation for single card to user {user_id}")
            else:
                # If multiple cards, show selection view
                view = CardSelectView(available_cards, user_id)
                
                embed = discord.Embed(
                    title="Select Card to Level Up",
                    description=f"You have multiple {card_name} cards. Please select the one you want to level up.",
                    color=discord.Color.blue()
                )
                
                message = await interaction.followup.send(embed=embed, view=view)
                view.message = message
                logger.info(f"Showing card selection for multiple cards to user {user_id}")
        except Exception as e:
            logger.error(f"Error in levelup command: {e}")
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
                    pass  # Last resort if all else fails

async def setup(bot):
    await bot.add_cog(LevelUp(bot))
    logger.info("LevelUp cog loaded successfully") 