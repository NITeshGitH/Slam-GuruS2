import discord
from discord.ui import Button, View, Select
from db import db
import logging
import traceback
import asyncio, random
from typing import Optional
from functools import wraps
from pymongo.results import UpdateResult

logger = logging.getLogger(__name__)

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

class SelectCardView(View):
    def __init__(self, selected_card, user_id):
        super().__init__(timeout=60.0)
        self.card_data = selected_card
        self.selected = False
        self.user_id = user_id  # Store the user ID for validation
        self.message: Optional[discord.Message] = None
        logger.debug(f"SelectCardView initialized for user {user_id}")

    @discord.ui.button(label="Select", style=discord.ButtonStyle.green)
    async def select_button(self, interaction: discord.Interaction, button: Button):
        try:
            if str(interaction.user.id) != self.user_id:
                await interaction.response.send_message("You cannot use this button!", ephemeral=True)
                logger.warning(f"User {interaction.user.id} attempted to use select button for user {self.user_id}")
                return
            
            # Defer the response to avoid timeouts during DB operations
            await interaction.response.defer(thinking=True)
            
            try:
                # Check if a card is already selected
                current_selection = await db.users.find_one({"user_id": str(interaction.user.id)}, {"selected_card": 1})

                if isinstance(current_selection, dict) and current_selection.get("selected_card"):
                    # Remove the previously selected card
                    await db.users.update_one(
                        {"user_id": str(interaction.user.id)},
                        {"$set": {"selected_card": None}}  # Clear the previous selection
                    )
                    logger.debug(f"Cleared previous card selection for user {self.user_id}")

                # Update the user's selected card in the database
                result = await db.users.update_one(
                    {"user_id": str(interaction.user.id)},
                    {"$set": {"selected_card": self.card_data}}
                )
                
                if isinstance(result, UpdateResult) and result.matched_count == 0:
                    logger.warning(f"No user found for ID {self.user_id} when selecting card")
                    await interaction.followup.send("Error: Your account was not found. Please use the reset command.")
                    return
                    
                logger.info(f"User {self.user_id} selected card: {self.card_data.get('player_name', 'Unknown')}")
            except Exception as e:
                logger.error(f"Database error in select button: {e}")
                logger.error(traceback.format_exc())
                await interaction.followup.send("There was an error saving your card selection. Please try again.")
                return

            embed = discord.Embed(
                title="Card Selected!",
                description=f"You selected {self.card_data['player_name']} as your battle card!",
                color=discord.Color.green()
            )
            
            button.disabled = True
            self.selected = True
            await interaction.followup.send(embed=embed)
        except Exception as e:
            logger.error(f"Error in select button callback: {e}")
            logger.error(traceback.format_exc())
            try:
                await interaction.followup.send("An error occurred. Please try again.")
            except:
                pass

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.red)
    async def cancel_button(self, interaction: discord.Interaction, button: Button):
        try:
            if str(interaction.user.id) != self.user_id:
                await interaction.response.send_message("You cannot use this button!", ephemeral=True)
                logger.warning(f"User {interaction.user.id} attempted to use cancel button for user {self.user_id}")
                return
            
            embed = discord.Embed(
                title="Selection Cancelled",
                description="You have cancelled the card selection.",
                color=discord.Color.red()
            )
            
            self.selected = True  # Mark as selected to prevent further actions
            await interaction.response.edit_message(embed=embed, view=None)
            logger.info(f"User {self.user_id} cancelled card selection")
        except Exception as e:
            logger.error(f"Error in cancel button callback: {e}")
            logger.error(traceback.format_exc())
            try:
                await interaction.response.send_message("An error occurred. Please try again.")
            except:
                pass

    async def on_timeout(self):
        try:
            if not self.selected:
                embed = discord.Embed(
                    title="Selection Timed Out!",
                    description="You took too long to make a selection. Please try again.",
                    color=discord.Color.red()
                )
                if self.message:
                    await self.message.edit(embed=embed, view=None)
                logger.info(f"Card selection timed out for user {self.user_id}")
        except Exception as e:
            logger.error(f"Error in selection timeout: {e}")
            logger.error(traceback.format_exc())

class MultipleCardSelect(Select):
    def __init__(self, cards, user_id):
        try:
            options = []
            for i, card in enumerate(cards):
                options.append(discord.SelectOption(
                    label=f"{card['player_name']} (Power: {card['pow']})",
                    description=f"Type: {card['card_type']} | Total: {card['total_attribute']}",
                    value=str(i)
                ))
            
            super().__init__(
                placeholder="Choose a card...",
                options=options,
                min_values=1,
                max_values=1
            )
            self.cards = cards
            self.user_id = user_id  # Store the user ID for validation
            logger.debug(f"MultipleCardSelect initialized for user {user_id} with {len(cards)} cards")
        except Exception as e:
            logger.error(f"Error initializing MultipleCardSelect: {e}")
            logger.error(traceback.format_exc())
            # Create a minimal select to avoid errors
            super().__init__(
                placeholder="Error loading cards",
                options=[discord.SelectOption(label="Error", value="error")],
                min_values=1,
                max_values=1,
                disabled=True
            )
            self.cards = []
            self.user_id = user_id

    @with_database_retry()
    async def _update_selected_card(self, user_id, selected_card):
        # Check if a card is already selected
        current_selection = await db.users.find_one({"user_id": user_id}, {"selected_card": 1})

        if isinstance(current_selection, dict) and current_selection.get("selected_card"):
            # Remove the previously selected card
            await db.users.update_one(
                {"user_id": user_id},
                {"$set": {"selected_card": None}}  # Clear the previous selection
            )

        # Update the user's selected card in the database
        return await db.users.update_one(
            {"user_id": user_id},
            {"$set": {"selected_card": selected_card}}
        )

    async def callback(self, interaction: discord.Interaction):
        try:
            if str(interaction.user.id) != self.user_id:
                await interaction.response.send_message("You cannot use this selection!", ephemeral=True)
                logger.warning(f"User {interaction.user.id} attempted to use card selection for user {self.user_id}")
                return
            
            # Defer the response to avoid timeouts during DB operations
            await interaction.response.defer(thinking=True)
            
            try:
                selected_index = int(self.values[0])
                selected_card = self.cards[selected_index]
                
                # Update the database with retry mechanism
                result = await self._update_selected_card(str(interaction.user.id), selected_card)
                
                if isinstance(result, UpdateResult) and result.matched_count == 0:
                    logger.warning(f"No user found for ID {self.user_id} when selecting card")
                    await interaction.followup.send("Error: Your account was not found. Please use the reset command.")
                    return
                    
                logger.info(f"User {self.user_id} selected card: {selected_card.get('player_name', 'Unknown')}")
            except Exception as e:
                logger.error(f"Database error in card selection callback: {e}")
                logger.error(traceback.format_exc())
                await interaction.followup.send("There was an error saving your card selection. Please try again.")
                return

            embed = discord.Embed(
                title="Card Selected!",
                description=f"You selected {selected_card['player_name']} as your battle card!",
                color=discord.Color.green()
            )
            
            if self.view:
                self.view.selected = True
            self.disabled = True
            await interaction.followup.send(embed=embed)
        except Exception as e:
            logger.error(f"Error in card selection callback: {e}")
            logger.error(traceback.format_exc())
            try:
                await interaction.followup.send("An error occurred. Please try again.")
            except:
                pass

class MultipleCardView(View):
    def __init__(self, cards, user_id):
        super().__init__(timeout=60.0)
        self.selected = False
        self.user_id = user_id
        self.message: Optional[discord.Message] = None
        try:
            self.add_item(MultipleCardSelect(cards, user_id))
            logger.debug(f"MultipleCardView initialized for user {user_id} with {len(cards)} cards")
        except Exception as e:
            logger.error(f"Error initializing MultipleCardView: {e}")
            logger.error(traceback.format_exc())

    async def on_timeout(self):
        try:
            if not self.selected:
                embed = discord.Embed(
                    title="Selection Timed Out!",
                    description="You took too long to make a selection. Please try again.",
                    color=discord.Color.red()
                )
                if self.message:
                    await self.message.edit(embed=embed, view=None)
                logger.info(f"Card selection timed out for user {self.user_id}")
        except Exception as e:
            logger.error(f"Error in view timeout: {e}")
            logger.error(traceback.format_exc())
