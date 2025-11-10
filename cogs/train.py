import discord
from discord.ext import commands
import random
from discord import app_commands
from discord.ui import Select, View, Button
from db import db
from config import check_rate_limit
import logging
import traceback
from utilss.checks import check_maintenance
from datetime import datetime
from moves_database import WRESTLER_MOVES
import asyncio
from typing import Optional
from functools import wraps
from pymongo.results import UpdateResult

# Set up logging with proper format
logger = logging.getLogger(__name__)

# Constants
MOVE_LEARNING_THRESHOLDS = [30, 45, 60, 80, 100]
COMMAND_COOLDOWN = 5 

# Function to determine move cost based on card OVR
def get_move_cost(ovr):
    if 50 <= ovr <= 59:
        return 100
    elif 60 <= ovr <= 69:
        return 400
    elif 70 <= ovr <= 79:
        return 2000
    elif 80 <= ovr <= 89:
        return 20000
    elif 90 <= ovr <= 99:
        return 50000
    else:
        
        return 50000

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
class TrainDatabaseService:
    @staticmethod
    @with_database_retry()
    async def get_user_data(user_id): # type: ignore
        """Get user data with retry mechanism"""
        return await db.users.find_one({"user_id": str(user_id)})
    
    @staticmethod
    @with_database_retry()
    async def update_card_with_move(user_id, card_id, new_moves, update_selected=False, selected_card_index=-1, move_cost=50000): # type: ignore
        """Update card with the new move"""
        update_operations = {
            "$set": {f"cards.$.moves": new_moves},
            "$inc": {"balance": -move_cost}
        }
        
        # If the card is in selected_cards, update it there too
        if update_selected and selected_card_index >= 0:
            update_operations["$set"][f"selected_cards.{selected_card_index}.moves"] = new_moves

        # Update card with the selected move and deduct coins
        result = await db.users.update_one(
            {
                "user_id": str(user_id),
                "cards._id": card_id
            },
            update_operations
        )
        
        return isinstance(result, UpdateResult) and result.modified_count > 0

class MoveSelect(Select):
    def __init__(self, moves, user_id, card_id, card_name, current_level, move_index, card_ovr):
        options = []
        for move in moves:
            options.append(discord.SelectOption(
                label=move["name"],
                description=move["description"][:100],
                value=move["name"],
                default=False
            ))
        
        super().__init__(
            placeholder="Choose a move to learn...",
            options=options,
            min_values=1,
            max_values=1
        )
        self.moves = moves
        self.user_id = user_id
        self.card_id = card_id
        self.card_name = card_name
        self.current_level = current_level
        self.move_index = move_index
        self.card_ovr = card_ovr

    async def callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != str(self.user_id):
            await interaction.response.send_message("This menu is not for you!", ephemeral=True)
            return

        try:
            selected_move = next(move for move in self.moves if move["name"] == self.values[0])
            
            # Get move cost based on card OVR
            move_cost = get_move_cost(self.card_ovr)
            
            # Check if user has enough coins
            user_data = await TrainDatabaseService.get_user_data(self.user_id)
            if not user_data:
                await interaction.response.send_message(
                    "Failed to retrieve your account information. Please try again.",
                    ephemeral=True
                )
                return
                
            current_balance = user_data.get('balance', 0) if isinstance(user_data, dict) else 0
            
            if current_balance < move_cost:
                await interaction.response.send_message(
                    f"You need {move_cost:,} coins to learn a move!",
                    ephemeral=True
                )
                return

            # First try to find the user document
            user_data = await db.users.find_one({"user_id": self.user_id})
            card = None

            if isinstance(user_data, dict) and "cards" in user_data:
                # Find the specific card by _id
                for card_doc in user_data["cards"]:
                    if str(card_doc.get("_id")) == str(self.card_id):
                        card = card_doc
                        break
            
            if not card:
                await interaction.response.send_message(
                    "Card not found. It may have been sold or removed.",
                    ephemeral=True
                )
                return
                

            # Check if the move is already learned
            if any(move and move.get('name') == selected_move['name'] for move in card.get('moves', [None] * 5)):
                await interaction.response.send_message(
                    f"**{self.card_name}** has already learned **{selected_move['name']}**!",
                    ephemeral=True
                )
                return
                
            # Create a confirmation view
            confirm_view = ConfirmTrainingView(self.user_id, card, self.card_id, self.move_index, selected_move, move_cost)
            
            embed = discord.Embed(
                title="Confirm Training",
                description=f"Are you sure you want to teach **{selected_move['name']}** to **{self.card_name}**?\nThis will cost {move_cost:,} coins.",
                color=discord.Color.gold()
            )
            embed.add_field(name="Move Description", value=selected_move["description"], inline=False)
            embed.add_field(name="Current Balance", value=f"{current_balance:,}", inline=True)
            
            await interaction.response.edit_message(embed=embed, view=confirm_view)
            confirm_view.message = await interaction.original_response()
            
        except Exception as e:
            logger.error(f"Error in MoveSelect callback: {e}")
            logger.error(traceback.format_exc())
            await interaction.response.send_message(
                "An error occurred while processing your selection. Please try again later.",
                ephemeral=True
            )

class MoveSelectView(View):
    """A view that contains the MoveSelect dropdown."""
    def __init__(self, moves, user_id, card_id, card_name, current_level, move_index, card_ovr):
        super().__init__(timeout=60.0)
        self.message: Optional[discord.Message] = None
        self.user_id = user_id
        self.add_item(MoveSelect(moves, user_id, card_id, card_name, current_level, move_index, card_ovr))

    async def on_timeout(self):
        if self.message:
            try:
                for item in self.children:
                    item.disabled = True # type: ignore
                embed = discord.Embed(
                    title="Training Timed Out",
                    description="You took too long to select a move. The training session has ended.",
                    color=discord.Color.red()
                )
                await self.message.edit(embed=embed, view=self)
                logger.info(f"Move selection timed out for user {self.user_id}")
            except discord.NotFound:
                pass # Message was likely deleted

class ConfirmTrainingView(View):
    def __init__(self, user_id, card, card_id, move_index, selected_move, move_cost):
        super().__init__(timeout=30.0)
        self.user_id = user_id
        self.card = card
        self.card_id = card_id
        self.move_index = move_index
        self.selected_move = selected_move
        self.move_cost = move_cost
        self.confirmed = False
        self.message: Optional[discord.Message] = None
        
        # Add confirm button
        confirm_button = Button(style=discord.ButtonStyle.gray, label="Confirm", emoji="<:claim:1345629396215791616>", custom_id="confirm")
        confirm_button.callback = self.confirm_callback
        self.add_item(confirm_button)
        
        # Add cancel button
        cancel_button = Button(style=discord.ButtonStyle.gray, label="Cancel", emoji="<:sell:1345627441351360574>", custom_id="cancel")
        cancel_button.callback = self.cancel_callback
        self.add_item(cancel_button)
    
    async def confirm_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != str(self.user_id):
            await interaction.response.send_message("This confirmation is not for you!", ephemeral=True)
            return

        try: # sourcery skip: extract-method
            # Get user data with consistent string ID
            user_data = await db.users.find_one({"user_id": str(self.user_id)})
            if not user_data:
                await interaction.response.send_message("Could not find your data. Please try again.", ephemeral=True)
                return
            
            await interaction.response.defer()

            # Find the user document
            user_data = await db.users.find_one({"user_id": self.user_id})
            if not user_data:
                await interaction.followup.send("User not found. Please try again.")
                return
            
            # Re-check balance right before transaction
            current_balance = user_data.get('balance', 0) if isinstance(user_data, dict) else 0
            if current_balance < self.move_cost:
                await interaction.followup.send(f"You need {self.move_cost:,} coins to learn a move!")
                return
            
            # Find the card in the user's cards
            card_index = None
            current_cards = user_data.get("cards", []) if isinstance(user_data, dict) else []
            for i, c in enumerate(current_cards):
                if str(c.get("_id")) == str(self.card_id):
                    card_index = i
                    break
            
            if card_index is None:
                await interaction.followup.send("Card not found. It may have been sold or removed.", ephemeral=True)
                return
            
            # Get the current card
            card = user_data.get("cards", [])[card_index] if isinstance(user_data, dict) else None

            if not isinstance(card, dict):
                await interaction.followup.send("An error occurred while retrieving card data.", ephemeral=True)
                return
            
            # Ensure the card has a moves array
            if "moves" not in card or card["moves"] is None:
                card["moves"] = [None] * 5
            elif len(card["moves"]) <= self.move_index:
                # Extend the array if needed
                card["moves"].extend([None] * (self.move_index + 1 - len(card["moves"])))
            
            # Update the move
            card["moves"][self.move_index] = self.selected_move
            
            # Update in database
            await db.users.update_one(
                {"user_id": self.user_id},
                {
                    "$set": {f"cards.{card_index}.moves": card["moves"]},
                    "$inc": {"balance": -self.move_cost}
                }
            )
            
            # Also update in selected_cards if this card is selected
            if isinstance(user_data, dict) and "selected_cards" in user_data:
                for i, selected_card in enumerate(user_data["selected_cards"]):
                    if str(selected_card.get("_id")) == str(self.card_id):
                        await db.users.update_one(
                            {"user_id": self.user_id},
                            {"$set": {f"selected_cards.{i}.moves": card["moves"]}}
                        )
                        break
            
            # Send confirmation message
            success_embed = discord.Embed(
                title="Move Trained Successfully!",
                description=f"**{self.card['player_name']}** has learned **{self.selected_move['name']}**!",
                color=discord.Color.green()
            )
            success_embed.add_field(name="Cost", value=f"{self.move_cost:,} coins", inline=True)
            new_balance = current_balance - self.move_cost
            success_embed.add_field(name="New Balance", value=f"{new_balance:,} coins", inline=True)
            
            await interaction.followup.send(embed=success_embed, ephemeral=True)
            
            # --- Continuous Training Logic ---
            # Fetch the latest card data after update
            updated_user_data = await db.users.find_one({"user_id": self.user_id})
            updated_card = next((c for c in updated_user_data.get("cards", []) if str(c.get("_id")) == str(self.card_id)), None) # type: ignore

            if not updated_card:
                await interaction.edit_original_response(content="Could not find the card for the next training step.", view=None)
                self.stop()
                return

            # Find the next trainable move slot
            next_move_index = -1
            current_moves = updated_card.get('moves', [None] * 5)
            for i, level_req in enumerate(MOVE_LEARNING_THRESHOLDS):
                if updated_card.get('level', 0) >= level_req and (i >= len(current_moves) or not current_moves[i]):
                    next_move_index = i
                    break

            if next_move_index != -1:
                # Get moves for the next slot
                train_cog = interaction.client.get_cog("Train") # type: ignore
                if not train_cog:
                     await interaction.edit_original_response(content="An internal error occurred (Train cog not found).", view=None)
                     return

                next_level_threshold = MOVE_LEARNING_THRESHOLDS[next_move_index]
                next_available_moves = train_cog.get_moves_for_wrestler(updated_card['player_name'], next_level_threshold)

                if next_available_moves:
                    # Create a new view for the next move selection
                    next_view = MoveSelectView(
                        next_available_moves, self.user_id, self.card_id, updated_card['player_name'],
                        updated_card.get('level', 0), next_move_index, updated_card.get('ovr', 0)
                    )
                    # Update the original message with the new view
                    next_embed = train_cog.create_move_selection_embed(updated_card, next_level_threshold)
                    await interaction.edit_original_response(embed=next_embed, view=next_view)
                    next_view.message = await interaction.original_response()
                else:
                    await interaction.edit_original_response(content="No more moves available to train for this card at its current level.", view=None)
            else:
                await interaction.edit_original_response(content="All available move slots for this card have been trained!", view=None)

            self.confirmed = True
            self.stop()
            logger.info(f"User {self.user_id} successfully trained {self.selected_move['name']} for {self.card['player_name']} and paid {self.move_cost} coins")
        
        except Exception as e:
            logger.error(f"Error in confirm_callback: {e}")
            logger.error(traceback.format_exc())
            await interaction.followup.send("An error occurred while training the move. Please try again.")

    async def cancel_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != str(self.user_id):
            await interaction.response.send_message("This isn't your training session!", ephemeral=True)
            return
        
        await interaction.response.edit_message(content="Training session canceled.", embed=None, view=None)
        self.stop()
        logger.info(f"User {self.user_id} canceled move training")

    async def on_timeout(self):
        if self.message:
            embed = discord.Embed(
                title="Training Confirmation Timed Out",
                description="You took too long to confirm. Training cancelled.",
                color=discord.Color.red()
            )
            await self.message.edit(embed=embed, view=None)
            logger.info(f"Training confirmation timed out for user {self.user_id}")

class CardSelect(Select):
    def __init__(self, cards_with_indices, user_id, train_cog):
        options = []
        for card, move_index in cards_with_indices:
            options.append(discord.SelectOption(
                label=f"OVR: {card.get('ovr', 0)}, ID: {card['_id']}",
                description=f"Can learn move in slot {move_index + 1}",
                value=f"{card['_id']}_{move_index}",
                default=False
            ))
        
        super().__init__(
            placeholder="Choose a card to train...",
            options=options,
            min_values=1,
            max_values=1
        )
        self.cards_with_indices = cards_with_indices
        self.user_id = user_id
        self.train_cog = train_cog

    async def callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("You cannot use this selection!", ephemeral=True)
            return

        try:
            card_id, move_index = self.values[0].split('_')
            move_index = int(move_index)
            selected_card = next(card for card, idx in self.cards_with_indices if str(card['_id']) == card_id)
            current_level = selected_card.get('level', 0)
            player_name = selected_card.get('player_name', '')
            card_ovr = selected_card.get('ovr', 0)
            
            # Get level threshold for this move index
            level_threshold = MOVE_LEARNING_THRESHOLDS[move_index]
            
            # Get wrestler-specific moves
            available_moves = self.train_cog.get_moves_for_wrestler(player_name, level_threshold)

            if not available_moves:
                await interaction.response.send_message(
                    f"Error: No moves available for {player_name} at level {level_threshold}",
                    ephemeral=True
                )
                return

            # Create the embed and the view for move selection
            embed = self.train_cog.create_move_selection_embed(selected_card, level_threshold)
            view = MoveSelectView(
                available_moves,
                self.user_id,
                card_id,
                player_name,
                current_level,
                move_index,
                card_ovr
            )
            await interaction.response.edit_message(embed=embed, view=view)
            view.message = await interaction.original_response()
        except Exception as e:
            logger.error(f"Error in CardSelect callback: {e}")
            logger.error(traceback.format_exc())
            await interaction.response.send_message(
                "An error occurred while processing your selection. Please try again later.",
                ephemeral=True
            )

class CardSelectView(View):
    def __init__(self, cards_with_indices, user_id, train_cog):
        super().__init__(timeout=60.0)
        self.add_item(CardSelect(cards_with_indices, user_id, train_cog))
        self.message: Optional[discord.Message] = None
        self.user_id = user_id
        
    async def on_timeout(self):
        if self.message:
            embed = discord.Embed(
                title="Selection Timed Out",
                description="You took too long to select a card. Please try again.",
                color=discord.Color.red()
            )
            await self.message.edit(embed=embed, view=None)
            logger.info(f"Card selection timed out for user {self.user_id}")

class Train(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.command_usage = {}  # Track command usage for rate limiting

    def create_move_selection_embed(self, card: dict, level_threshold: int) -> discord.Embed:
        """Helper function to create the standard move selection embed."""
        embed = discord.Embed(
            title=f"Train {card['player_name']}",
            description=f"Select a move to learn for the Level {level_threshold} slot.",
            color=discord.Color.blue()
        )
        
        current_moves = card.get('moves', [None] * 5)
        moves_text = ""
        for i, move in enumerate(current_moves):
            moves_text += f"Slot {i+1} (Lvl {MOVE_LEARNING_THRESHOLDS[i]}): **{move['name'] if move else 'Empty'}**\n"
        embed.add_field(name="Current Moves", value=moves_text, inline=False)
        
        if card['player_name'] in WRESTLER_MOVES and str(level_threshold) in WRESTLER_MOVES[card['player_name']]:
            embed.add_field(
                name="Signature Moves Available!",
                value=f"You can train authentic moves for **{card['player_name']}**!",
                inline=False
            )
        return embed
    # Helper method to get moves based on wrestler name and level
    def get_moves_for_wrestler(self, wrestler_name, level_threshold):
        try:
            # Convert level threshold to string for WRESTLER_MOVES dictionary
            level_str = str(level_threshold)
            
            # Check if wrestler exists in the moves database
            if wrestler_name in WRESTLER_MOVES and level_str in WRESTLER_MOVES[wrestler_name]:
                # Return the wrestler's specific moves for this level
                return WRESTLER_MOVES[wrestler_name][level_str]
            
            # If no specific moves are found, provide a list of high-quality generic moves.
            # This ensures every wrestler has access to both Strike and Grapple options.
            logger.info(f"No specific moves for {wrestler_name} at level {level_threshold}. Offering generic moves.")
            generic_moves = [
                {"name": f"Power Strike {level_threshold}", "description": "A powerful and direct striking attack.", "category": "Strike"},
                {"name": f"Technical Strike {level_threshold}", "description": "A precise strike targeting a weak point.", "category": "Strike"},
                {"name": f"Power Grapple {level_threshold}", "description": "A brute force grappling hold.", "category": "Grapple"},
                {"name": f"Technical Grapple {level_threshold}", "description": "A complex and skillful grappling maneuver.", "category": "Grapple"}
            ]
            # Return a random selection of 2-3 generic moves to still provide choice
            return random.sample(generic_moves, k=random.randint(2, 3))

        except Exception as e:
            logger.error(f"Error getting moves for wrestler {wrestler_name}: {e}")
            return None

    @app_commands.command(name="train", description="Train a superstar card to learn new moves and unlock its potential.")
    @check_maintenance()
    async def train(self, interaction: discord.Interaction, player: str):
        user_id = str(interaction.user.id)
        
        try:
            # Check rate limit
            if not await check_rate_limit(user_id, "train", 1, COMMAND_COOLDOWN):
                await interaction.response.send_message(
                    f"Please wait before using this command again.",
                    ephemeral=True
                )
                logger.warning(f"Rate limit hit for user {user_id} on train command")
                return
            
            # Check if the user exists in the database
            user_data = await TrainDatabaseService.get_user_data(user_id)
            if not user_data:
                await interaction.response.send_message(
                    "You don't have an account. Please use the `/reset` command to create one.",
                    ephemeral=True
                )
                return

            cards = [card for card in (user_data.get("cards", []) if isinstance(user_data, dict) else []) if player.lower() == card.get("player_name", "").lower()]

            if not cards:
                await interaction.response.send_message(
                    f"You don't have any cards named '{player}'!",
                    ephemeral=True
                )
                return

            # Filter cards that can learn moves
            available_cards = []
            for card in cards:
                current_level = card.get('level', 0)
                player_name = card.get('player_name', '')
                
                for level_index, level in enumerate(MOVE_LEARNING_THRESHOLDS):
                    if current_level >= level:
                        # Get current moves array or initialize empty
                        current_moves = card.get('moves', [None] * 5)
                        # Check if the move slot is empty
                        if len(current_moves) <= level_index or not current_moves[level_index]:
                            available_cards.append((card, level_index))
                            break

            if not available_cards:
                await interaction.response.send_message(
                    f"None of your '{player}' cards are eligible to learn moves!",
                    ephemeral=True
                )
                return

            if len(available_cards) == 1:
                # If only one card, proceed directly to move selection
                card, move_index = available_cards[0]
                current_level = card.get('level', 0)
                player_name = card.get('player_name', '')
                card_ovr = card.get('ovr', 0)
                
                # Get level threshold for this move index
                level_threshold = MOVE_LEARNING_THRESHOLDS[move_index]
                
                # Get wrestler-specific moves
                available_moves = self.get_moves_for_wrestler(player_name, level_threshold)

                if not available_moves:
                    await interaction.response.send_message(
                        f"Error: No moves available for {player_name} at level {level_threshold}",
                        ephemeral=True
                    )
                    return

                embed = self.create_move_selection_embed(card, level_threshold)
                view = MoveSelectView(
                    available_moves,
                    user_id, str(card['_id']), card['player_name'],
                    current_level, move_index, card_ovr
                )
                await interaction.response.send_message(embed=embed, view=view)
                view.message = await interaction.original_response()
                logger.info(f"User {user_id} viewing move selection for {player_name}")
            else:
                # If multiple cards, show selection menu
                embed = discord.Embed(
                    title=f"Multiple {player} Cards Found",
                    description="Please select which card you want to train.",
                    color=discord.Color.blue()
                )
                
                for card, move_index in available_cards:
                    ovr = card.get('ovr', 0)
                    embed.add_field(
                        name=f"Card ID: {card['_id']} (OVR: {ovr})",
                        value=f"Can learn move in slot {move_index + 1}",
                        inline=True
                    )

                view = CardSelectView(available_cards, user_id, self)
                await interaction.response.send_message(embed=embed, view=view)
                view.message = await interaction.original_response()
                logger.info(f"User {user_id} viewing card selection for {player}")
                
        except Exception as e:
            logger.error(f"Error in train command: {e}")
            logger.error(traceback.format_exc())
            await interaction.response.send_message(
                "An error occurred while processing your request. Please try again later.",
                ephemeral=True
            )

    # Before updating a card's moves, make sure the moves array exists and has proper structure
    async def train_move(self, user_id, card_id, move_index, selected_move):
        try:
            # Find the user document first
            user_data = await db.users.find_one({"user_id": user_id}) # type: ignore
            if not isinstance(user_data, dict) or not user_data.get("cards"):
                logger.error(f"User {user_id} not found or has no cards")
                return False, "User not found or has no cards"
            # Find the card to update
            card_index = None
            for i, card in enumerate(user_data.get("cards", [])):
                if str(card.get("_id")) == str(card_id) or str(card.get("card_id")) == str(card_id):
                    card_index = i
                    break
                
            if card_index is None:
                logger.error(f"Card {card_id} not found for user {user_id}")
                return False, "Card not found"
            
            # Get the current card data
            card = user_data.get("cards", [])[card_index] if isinstance(user_data, dict) else None

            if not isinstance(card, dict): # type: ignore
                logger.error(f"Could not retrieve card data for card_id {card_id} for user {user_id}")
                return False, "An error occurred while retrieving card data."
            
            # Ensure the card has a moves array
            if "moves" not in card or card["moves"] is None:
                card["moves"] = [None] * 5
            elif isinstance(card["moves"], list) and len(card["moves"]) < 5:
                # Extend the array if it's too short
                card["moves"].extend([None] * (5 - len(card["moves"])))

            # Make sure the index is valid before assigning
            if move_index < 0 or move_index >= len(card["moves"]):
                logger.error(f"Invalid move index {move_index} for card {card_id}")
                return False, "Invalid move index"

            # Update the move
            card["moves"][move_index] = selected_move
            
            # Update the card in the database
            update_result = await db.users.update_one(
                {"user_id": user_id, "cards._id": card_id},
                {"$set": {f"cards.$.moves.{move_index}": selected_move}}
            )
            
            if not (isinstance(update_result, UpdateResult) and update_result.modified_count > 0):
                logger.error(f"Failed to update moves for card {card_id}")
                return False, "Failed to update the card"
            
            logger.info(f"Successfully trained move for card {card_id}, move index {move_index}")

            # After updating the card moves, also update selected_cards if this card is selected
            if isinstance(user_data, dict) and user_data.get("selected_cards"):
                for i, selected_card in enumerate(user_data["selected_cards"]):
                    if str(selected_card.get("_id")) == str(card_id):
                        # Update the move in the selected card too
                        await db.users.update_one(
                            {"user_id": user_id},
                            {"$set": {f"selected_cards.{i}.moves": card["moves"]}}
                        )
                        logger.info(f"Updated moves in selected_cards for card {card_id}")
                        break

            return True, "Move successfully trained!"
        except Exception as e:
            logger.error(f"Error training move: {e}")
            logger.error(traceback.format_exc())
            return False, f"Error: {str(e)}"

async def setup(bot):
    await bot.add_cog(Train(bot))
    logger.info("Train cog loaded successfully")