import discord
from discord.ext import commands
from discord import app_commands
from discord.ui import Select, View, Button
from config import users_collection, check_rate_limit
import logging
import traceback
from datetime import datetime
from moves_database import WRESTLER_MOVES
import asyncio
from functools import wraps

# Set up logging with proper format
logger = logging.getLogger(__name__)

# Constants
MOVE_LEARNING_THRESHOLDS = [30, 45, 60, 80, 100]
MOVE_COST = 50000
COMMAND_COOLDOWN = 5  # seconds between train commands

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
    async def get_user_data(user_id):
        """Get user data with retry mechanism"""
        return await users_collection.find_one({"user_id": user_id})
    
    @staticmethod
    @with_database_retry()
    async def update_card_with_move(user_id, card_id, new_moves, update_selected=False, selected_card_index=-1):
        """Update card with the new move"""
        update_operations = {
            "$set": {f"cards.$.moves": new_moves},
            "$inc": {"balance": -MOVE_COST}
        }
        
        # If the card is in selected_cards, update it there too
        if update_selected and selected_card_index >= 0:
            update_operations["$set"][f"selected_cards.{selected_card_index}.moves"] = new_moves

        # Update card with the selected move and deduct coins
        result = await users_collection.update_one(
            {
                "user_id": user_id,
                "cards._id": card_id
            },
            update_operations
        )
        
        return result.modified_count > 0

class MoveSelect(Select):
    def __init__(self, moves, user_id, card_id, card_name, current_level, move_index):
        options = []
        for move in moves:
            options.append(discord.SelectOption(
                label=move["name"],
                description=move["description"][:100],  # Limit description length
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

    async def callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("You cannot use this selection!", ephemeral=True)
            return

        try:
            selected_move = next(move for move in self.moves if move["name"] == self.values[0])
            
            # Check if user has enough coins
            user_data = await TrainDatabaseService.get_user_data(self.user_id)
            if not user_data:
                await interaction.response.send_message(
                    "Failed to retrieve your account information. Please try again.",
                    ephemeral=True
                )
                return
                
            current_balance = user_data.get('balance', 0)
            
            if current_balance < MOVE_COST:
                await interaction.response.send_message(
                    f"You need {MOVE_COST:,} coins to learn a move!",
                    ephemeral=True
                )
                return

            # Get the card's current moves array
            card = next((card for card in user_data.get("cards", []) if str(card['_id']) == str(self.card_id)), None)
            if not card:
                await interaction.response.send_message(
                    "Card not found. It may have been sold or removed.",
                    ephemeral=True
                )
                return
                
            current_moves = card.get('moves', [None] * 5)  # Initialize with None if not exists

            # Check if the move is already learned
            if any(move and move.get('name') == selected_move['name'] for move in current_moves):
                await interaction.response.send_message(
                    f"**{self.card_name}** has already learned **{selected_move['name']}**!",
                    ephemeral=True
                )
                return
                
            # Create a confirmation view
            confirm_view = ConfirmTrainingView(self.user_id, self.card_id, self.card_name, selected_move, current_moves, self.move_index, current_balance)
            
            embed = discord.Embed(
                title="Confirm Training",
                description=f"Are you sure you want to teach **{selected_move['name']}** to **{self.card_name}**?\nThis will cost {MOVE_COST:,} coins.",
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

class ConfirmTrainingView(View):
    def __init__(self, user_id, card_id, card_name, selected_move, current_moves, move_index, current_balance):
        super().__init__(timeout=60.0)
        self.user_id = user_id
        self.card_id = card_id
        self.card_name = card_name
        self.selected_move = selected_move
        self.current_moves = current_moves
        self.move_index = move_index
        self.current_balance = current_balance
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
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("You cannot use this button!", ephemeral=True)
            return
            
        try:
            # Update the move at the specific index
            self.current_moves[self.move_index] = self.selected_move

            # Get the user's data to check if the card is in selected_cards
            user_data = await TrainDatabaseService.get_user_data(self.user_id)
            if not user_data:
                await interaction.response.send_message(
                    "Failed to retrieve your account information. Please try again.",
                    ephemeral=True
                )
                return
                
            selected_cards = user_data.get("selected_cards", [])
            
            # Check if the card is in the selected_cards array
            is_selected = False
            selected_card_index = -1
            for i, card in enumerate(selected_cards):
                if str(card.get('_id', '')) == str(self.card_id):
                    is_selected = True
                    selected_card_index = i
                    break
            
            # Update the database
            success = await TrainDatabaseService.update_card_with_move(
                self.user_id, 
                self.card_id,
                self.current_moves,
                is_selected,
                selected_card_index
            )

            if success:
                embed = discord.Embed(
                    title=f"{self.card_name} has learned {self.selected_move['name']}",
                    description=self.selected_move["description"],
                    color=discord.Color.green()
                )
                
                # Show all current moves
                moves_text = ""
                for i, move in enumerate(self.current_moves):
                    if move:
                        moves_text += f"Move {i+1}: **{move['name']}**\n"
                    else:
                        moves_text += f"Move {i+1}: Empty\n"
                embed.add_field(name="Current Moves", value=moves_text, inline=False)
                embed.add_field(name="Current Balance", value=f"{self.current_balance - MOVE_COST:,}", inline=True)
                
                # Add a note if the card is in selected team
                if is_selected:
                    embed.add_field(name="Team Status", value="✅ This card is in your team and has been updated.", inline=False)
                
                logger.info(f"User {self.user_id} learned move {self.selected_move['name']} for card {self.card_id}")
                await interaction.response.edit_message(embed=embed, view=None)
            else:
                await interaction.response.send_message(
                    "Failed to learn the move. Please try again.",
                    ephemeral=True
                )
                logger.warning(f"Database update failed for user {self.user_id}, card {self.card_id}")
        except Exception as e:
            logger.error(f"Error in confirm_callback: {e}")
            logger.error(traceback.format_exc())
            await interaction.response.send_message(
                "An error occurred while processing your request. Please try again later.",
                ephemeral=True
            )
    
    async def cancel_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("You cannot use this button!", ephemeral=True)
            return
            
        embed = discord.Embed(
            title="Training Cancelled",
            description="You decided not to learn this move.",
            color=discord.Color.red()
        )
        await interaction.response.edit_message(embed=embed, view=None)
        logger.info(f"User {self.user_id} cancelled training for card {self.card_id}")

    async def on_timeout(self):
        if self.message:
            embed = discord.Embed(
                title="Training Confirmation Timed Out",
                description="You took too long to confirm. Training cancelled.",
                color=discord.Color.red()
            )
            await self.message.edit(embed=embed, view=None)
            logger.info(f"Training confirmation timed out for user {self.user_id}")

class MoveSelectView(View):
    def __init__(self, moves, user_id, card_id, card_name, current_level, move_index):
        super().__init__(timeout=60.0)
        self.add_item(MoveSelect(moves, user_id, card_id, card_name, current_level, move_index))
        self.message = None
        self.user_id = user_id
        
    async def on_timeout(self):
        if self.message:
            embed = discord.Embed(
                title="Training Timed Out",
                description="You took too long to select a move. Please try again.",
                color=discord.Color.red()
            )
            await self.message.edit(embed=embed, view=None)
            logger.info(f"Move selection timed out for user {self.user_id}")

class CardSelect(Select):
    def __init__(self, cards_with_indices, user_id, train_cog):
        options = []
        for card, move_index in cards_with_indices:
            current_level = card.get('level', 0)
            options.append(discord.SelectOption(
                label=f"Level {current_level}",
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

            embed = discord.Embed(
                title=f"Train {player_name}",
                description=f"Select a move to learn",
                color=discord.Color.blue()
            )
            embed.add_field(name="Current Level", value=str(current_level), inline=True)
            
            # Show current moves
            current_moves = selected_card.get('moves', [None] * 5)
            moves_text = ""
            for i, move in enumerate(current_moves):
                if move:
                    moves_text += f"Move {i+1}: **{move['name']}**\n"
                else:
                    moves_text += f"Move {i+1}: Empty\n"
            embed.add_field(name="Current Moves", value=moves_text, inline=False)
            
            # Add a note if these are signature moves
            if player_name in WRESTLER_MOVES and str(level_threshold) in WRESTLER_MOVES[player_name]:
                embed.add_field(
                    name="Signature Moves",
                    value=f"Training **authentic {player_name} moves** for this level!",
                    inline=False
                )
            
            view = MoveSelectView(available_moves, self.user_id, selected_card['_id'], player_name, current_level, move_index)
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
        self.message = None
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

    # Helper method to get moves based on wrestler name and level
    def get_moves_for_wrestler(self, wrestler_name, level_threshold):
        try:
            # Convert level threshold to string for WRESTLER_MOVES dictionary
            level_str = str(level_threshold)
            
            # Check if wrestler exists in the database
            if wrestler_name in WRESTLER_MOVES and level_str in WRESTLER_MOVES[wrestler_name]:
                # Return the wrestler's specific moves for this level
                return WRESTLER_MOVES[wrestler_name][level_str]
            else:
                # Log if no specific moves found
                logger.info(f"No specific moves found for {wrestler_name} at level {level_threshold}")
                return None
        except Exception as e:
            logger.error(f"Error getting moves for wrestler {wrestler_name}: {e}")
            return None

    @app_commands.command(name="train", description="Train a card to learn a new move")
    async def train(self, interaction: discord.Interaction, card_name: str):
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

            # Get all cards matching the name (case insensitive)
            cards = [
                card for card in user_data.get("cards", [])
                if card["player_name"].lower() == card_name.lower()
            ]

            if not cards:
                await interaction.response.send_message(
                    f"You don't have any cards named '{card_name}'!",
                    ephemeral=True
                )
                return

            # Filter cards that can learn moves
            available_cards = []
            for card in cards:
                current_level = card.get('level', 0)
                player_name = card.get('player_name', '')
                
                # Check if card has reached any of the move learning thresholds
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
                    f"None of your '{card_name}' cards are eligible to learn moves!",
                    ephemeral=True
                )
                return

            if len(available_cards) == 1:
                # If only one card, proceed directly to move selection
                card, move_index = available_cards[0]
                current_level = card.get('level', 0)
                player_name = card.get('player_name', '')
                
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

                embed = discord.Embed(
                    title=f"Train {player_name}",
                    description=f"Select a move to learn",
                    color=discord.Color.blue()
                )
                embed.add_field(name="Current Level", value=str(current_level), inline=True)
                
                # Show current moves
                current_moves = card.get('moves', [None] * 5)
                moves_text = ""
                for i, move in enumerate(current_moves):
                    if move:
                        moves_text += f"Move {i+1}: **{move['name']}**\n"
                    else:
                        moves_text += f"Move {i+1}: Empty\n"
                embed.add_field(name="Current Moves", value=moves_text, inline=False)
                
                # Add a note if these are signature moves
                if player_name in WRESTLER_MOVES and str(level_threshold) in WRESTLER_MOVES[player_name]:
                    embed.add_field(
                        name="Signature Moves",
                        value=f"Training **authentic {player_name} moves** for this level!",
                        inline=False
                    )
                
                view = MoveSelectView(available_moves, user_id, card['_id'], player_name, current_level, move_index)
                await interaction.response.send_message(embed=embed, view=view)
                view.message = await interaction.original_response()
                logger.info(f"User {user_id} viewing move selection for {player_name}")
            else:
                # If multiple cards, show selection menu
                embed = discord.Embed(
                    title=f"Multiple {card_name} Cards Found",
                    description="Please select which card you want to train.",
                    color=discord.Color.blue()
                )
                
                for card, move_index in available_cards:
                    current_level = card.get('level', 0)
                    level_threshold = MOVE_LEARNING_THRESHOLDS[move_index]
                    
                    embed.add_field(
                        name=f"Level {current_level}",
                        value=f"Can learn move in slot {move_index + 1}",
                        inline=True
                    )

                view = CardSelectView(available_cards, user_id, self)
                await interaction.response.send_message(embed=embed, view=view)
                view.message = await interaction.original_response()
                logger.info(f"User {user_id} viewing card selection for {card_name}")
                
        except Exception as e:
            logger.error(f"Error in train command: {e}")
            logger.error(traceback.format_exc())
            await interaction.response.send_message(
                "An error occurred while processing your request. Please try again later.",
                ephemeral=True
            )

async def setup(bot):
    await bot.add_cog(Train(bot))
    logger.info("Train cog loaded successfully") 