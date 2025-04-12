import discord
from discord.ext import commands
from discord import app_commands
from discord.ui import Button, View, Select
from config import users_collection
import random
import asyncio
import logging
import traceback
from functools import wraps
from datetime import datetime

logger = logging.getLogger(__name__)

# Constants
COMMAND_COOLDOWN = 5
BATTLE_TIMEOUT = 60.0
MOVE_SELECT_TIMEOUT = 30.0
CARD_SELECT_TIMEOUT = 60.0

# Style advantages mapping
STYLE_ADVANTAGE = {
    "High Flyer": "Brawler",
    "Heavyweight": "High Flyer",
    "Technician": "Heavyweight",
    "Brawler": "Technician"
}

# Style emoji mapping
STYLE_EMOJIS = {
    "High Flyer": "🔼",
    "Brawler": "🔽",
    "Heavyweight": "▶️",
    "Technician": "◀️"
}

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
class GameplayDatabaseService:
    @staticmethod
    @with_database_retry()
    async def get_user_data(user_id):
        """Get user data with retry mechanism"""
        return await users_collection.find_one({"user_id": user_id})
    
    @staticmethod
    @with_database_retry()
    async def update_battle_stats(user_id, is_winner, coins_reward, streak_change):
        """Update user battle stats with retry mechanism"""
        if is_winner:
            return await users_collection.update_one(
                {"user_id": user_id},
                {"$inc": {"balance": coins_reward, "battles_won": 1, "battle_streak": streak_change}}
            )
        else:
            return await users_collection.update_one(
                {"user_id": user_id},
                {"$inc": {"balance": coins_reward, "battles_lost": 1},
                 "$set": {"battle_streak": 0}}
            )

class MoveSelectView(View):
    def __init__(self, moves, user_id, callback, used_moves=None, remaining_special_move=2):
        super().__init__(timeout=MOVE_SELECT_TIMEOUT)
        self.user_id = user_id
        self.callback = callback
        self.selected_move = None
        self.message = None
        self.moves = moves
        
        # Track used moves and special move limit
        self.used_moves = used_moves or []
        self.remaining_special_move = remaining_special_move
        
        try:
            # Create select dropdown for moves - only include actual moves
            move_options = []
            for i, move in enumerate(moves):
                if move:  # Only add non-empty moves
                    # Check if this move is on cooldown or if it's the 5th move and already used max times
                    # Convert move index to int for comparison
                    is_on_cooldown = i in [int(used_move) for used_move in self.used_moves]
                    is_special_limited = i == 4 and self.remaining_special_move <= 0
                    
                    # Debug for cooldown logic
                    logger.debug(f"Move {i}: {move.get('name', 'Unknown')} - On cooldown: {is_on_cooldown}, Used moves: {self.used_moves}")
                    
                    if not is_on_cooldown and not is_special_limited:
                        description = move.get("description", "A wrestling move")
                        
                        # Add cooldown warning for 5th move
                        if i == 4:
                            description += f" (Uses left: {remaining_special_move})"
                        
                        move_options.append(
                            discord.SelectOption(
                                label=move["name"],
                                description=description[:100],  # Limit description length
                                value=str(i)
                            )
                        )
            
            # Create and add the select menu if there are available moves
            if move_options:
                move_select = Select(
                    placeholder="Choose your move...",
                    options=move_options,
                    min_values=1,
                    max_values=1
                )
                move_select.callback = self.select_callback
                self.add_item(move_select)
            else:
                # If all moves are on cooldown, show a message
                cooldown_description = "All moves are on cooldown! Wait for next turn."
                move_select = Select(
                    placeholder=cooldown_description,
                    options=[discord.SelectOption(label="No available moves", value="none")],
                    min_values=1,
                    max_values=1,
                    disabled=True
                )
                self.add_item(move_select)
        except Exception as e:
            logger.error(f"Error creating move select view: {e}")
            logger.error(traceback.format_exc())
            # Add a disabled placeholder select to prevent errors
            move_select = Select(
                placeholder="Error loading moves",
                options=[discord.SelectOption(label="Error", value="error")],
                min_values=1,
                max_values=1,
                disabled=True
            )
            self.add_item(move_select)
    
    async def select_callback(self, interaction: discord.Interaction):
        try:
            if str(interaction.user.id) != self.user_id:
                await interaction.response.send_message("This isn't your battle!", ephemeral=True)
                logger.warning(f"User {interaction.user.id} attempted to select moves for user {self.user_id}")
                return
            
            self.selected_move = interaction.data["values"][0]
            move_index = int(self.selected_move)
            move_name = self.moves[move_index]["name"]
            
            # Create a nicer confirmation message with an embed
            embed = discord.Embed(
                title="Move Selected!",
                description=f"You selected **{move_name}**. Waiting for your opponent...",
                color=discord.Color.green()
            )
            
            # Add move details
            if "description" in self.moves[move_index]:
                embed.add_field(name="Description", value=self.moves[move_index]["description"], inline=False)
                
            # Update the DM message
            await interaction.response.edit_message(content=None, embed=embed, view=None)
            self.stop()
            logger.info(f"User {self.user_id} selected move: {move_name} (index: {move_index})")
            await self.callback(self.selected_move)
        except Exception as e:
            logger.error(f"Error in move select callback: {e}")
            logger.error(traceback.format_exc())
            try:
                await interaction.response.send_message(
                    "An error occurred while selecting your move. Please try again.",
                    ephemeral=True
                )
            except:
                pass

    async def on_timeout(self):
        try:
            if self.message:
                embed = discord.Embed(
                    title="Time's Up!",
                    description="You took too long to select a move!",
                    color=discord.Color.red()
                )
                await self.message.edit(content=None, embed=embed, view=None)
                logger.info(f"Move selection timed out for user {self.user_id}")
        except Exception as e:
            logger.error(f"Error in move select timeout: {e}")
            logger.error(traceback.format_exc())

class ConfirmBattleView(View):
    def __init__(self, challenger_id, opponent_id):
        super().__init__(timeout=BATTLE_TIMEOUT)
        self.challenger_id = challenger_id
        self.opponent_id = opponent_id
        self.accepted = False
        self.message = None
        
        # Add confirm button
        confirm_button = Button(style=discord.ButtonStyle.gray, label="Accept", emoji="<:claim:1345629396215791616>", custom_id="confirm")
        confirm_button.callback = self.confirm_callback
        self.add_item(confirm_button)
        
        # Add cancel button
        cancel_button = Button(style=discord.ButtonStyle.gray, label="Decline", emoji="<:sell:1345627441351360574>", custom_id="cancel")
        cancel_button.callback = self.cancel_callback
        self.add_item(cancel_button)
    
    async def confirm_callback(self, interaction: discord.Interaction):
        try:
            if str(interaction.user.id) != self.opponent_id:
                await interaction.response.send_message("This challenge isn't for you!", ephemeral=True)
                logger.warning(f"User {interaction.user.id} attempted to accept a battle meant for {self.opponent_id}")
                return
            
            self.accepted = True
            
            # Update with an embed instead of plain text
            accepted_embed = discord.Embed(
                title="Challenge Accepted!",
                description="Get ready for battle...",
                color=discord.Color.green()
            )
            await interaction.response.edit_message(embed=accepted_embed, view=None)
            
            logger.info(f"Battle accepted: Challenger {self.challenger_id}, Opponent {self.opponent_id}")
            self.stop()
        except Exception as e:
            logger.error(f"Error in battle confirmation: {e}")
            logger.error(traceback.format_exc())
            try:
                await interaction.response.send_message(
                    "An error occurred while accepting the battle. Please try again.",
                    ephemeral=True
                )
            except:
                pass
    
    async def cancel_callback(self, interaction: discord.Interaction):
        try:
            if str(interaction.user.id) != self.opponent_id:
                await interaction.response.send_message("This challenge isn't for you!", ephemeral=True)
                logger.warning(f"User {interaction.user.id} attempted to decline a battle meant for {self.opponent_id}")
                return
            
            # Update with an embed instead of plain text
            declined_embed = discord.Embed(
                title="Challenge Declined",
                description="Maybe next time...",
                color=discord.Color.red()
            )
            await interaction.response.edit_message(embed=declined_embed, view=None)
            
            logger.info(f"Battle declined: Challenger {self.challenger_id}, Opponent {self.opponent_id}")
            self.stop()
        except Exception as e:
            logger.error(f"Error in battle declination: {e}")
            logger.error(traceback.format_exc())
            try:
                await interaction.response.send_message(
                    "An error occurred while declining the battle. Please try again.",
                    ephemeral=True
                )
            except:
                pass

    async def on_timeout(self):
        try:
            if self.message:
                timeout_embed = discord.Embed(
                    title="Challenge Timed Out",
                    description="The opponent didn't respond in time.",
                    color=discord.Color.dark_gray()
                )
                await self.message.edit(embed=timeout_embed, view=None)
                logger.info(f"Battle request timed out: Challenger {self.challenger_id}, Opponent {self.opponent_id}")
        except Exception as e:
            logger.error(f"Error in battle confirmation timeout: {e}")
            logger.error(traceback.format_exc())

class CardSelectView(View):
    def __init__(self, cards, user_id):
        super().__init__(timeout=CARD_SELECT_TIMEOUT)
        self.cards = cards
        self.user_id = user_id
        self.selected_card = None
        self.message = None
        
        try:
            # Create select dropdown for cards
            options = []
            for i, card in enumerate(cards):
                # Add card info to option
                moves_count = sum(1 for move in card.get('moves', []) if move)
                options.append(discord.SelectOption(
                    label=f"{card['player_name']} (Level {card.get('level', 0)})",
                    description=f"Rating: {card.get('ovr', 0)} | Style: {card.get('style', 'Unknown')} | Moves: {moves_count}/5",
                    value=str(i)
                ))
            
            card_select = Select(
                placeholder="Choose your wrestler for battle...",
                options=options,
                min_values=1,
                max_values=1
            )
            
            card_select.callback = self.select_callback
            self.add_item(card_select)
            logger.debug(f"Created card selection view for user {user_id} with {len(cards)} cards")
        except Exception as e:
            logger.error(f"Error creating card select view: {e}")
            logger.error(traceback.format_exc())
            # Add a disabled placeholder select to prevent errors
            card_select = Select(
                placeholder="Error loading cards",
                options=[discord.SelectOption(label="Error", value="error")],
                min_values=1,
                max_values=1,
                disabled=True
            )
            self.add_item(card_select)
    
    async def select_callback(self, interaction: discord.Interaction):
        try:
            if str(interaction.user.id) != self.user_id:
                await interaction.response.send_message("You can't select a wrestler for someone else!", ephemeral=True)
                logger.warning(f"User {interaction.user.id} attempted to select a card for user {self.user_id}")
                return
            
            selected_index = int(interaction.data["values"][0])
            self.selected_card = self.cards[selected_index]
            
            # Show the selected card
            embed = discord.Embed(
                title=f"Selected: {self.selected_card['player_name']}",
                description=f"Ready for battle!",
                color=discord.Color.green()
            )
            embed.add_field(name="Level <:levelup:1345742085944246322> ", value=str(self.selected_card.get('level', 0)), inline=True)
            embed.add_field(name="Rating", value=str(self.selected_card.get('ovr', 0)), inline=True)
            embed.add_field(name="Style", value=f"{self.selected_card.get('style', 'Unknown')} {STYLE_EMOJIS.get(self.selected_card.get('style', ''), '')}", inline=True)
            
            # Show moves
            moves_text = ""
            for i, move in enumerate(self.selected_card.get('moves', [None] * 5)):
                if move:
                    moves_text += f"Move {i+1}: **{move['name']}**\n"
                else:
                    moves_text += f"Move {i+1}: Empty\n"
            
            if moves_text:
                embed.add_field(name="Moves", value=moves_text, inline=False)
                
            if self.selected_card.get("card_image_url"):
                embed.set_image(url=self.selected_card["card_image_url"])
                
            await interaction.response.edit_message(embed=embed, view=None)
            logger.info(f"User {self.user_id} selected card: {self.selected_card['player_name']}")
            self.stop()
        except Exception as e:
            logger.error(f"Error in card select callback: {e}")
            logger.error(traceback.format_exc())
            try:
                await interaction.response.send_message(
                    "An error occurred while selecting your wrestler. Please try again.",
                    ephemeral=True
                )
            except:
                pass

    async def on_timeout(self):
        try:
            if self.message:
                embed = discord.Embed(
                    title="Selection Timed Out",
                    description="You took too long to select a wrestler. Battle cancelled.",
                    color=discord.Color.red()
                )
                await self.message.edit(embed=embed, view=None)
                logger.info(f"Card selection timed out for user {self.user_id}")
        except Exception as e:
            logger.error(f"Error in card select timeout: {e}")
            logger.error(traceback.format_exc())

class OpenChallengeView(View):
    def __init__(self, bot, challenger_id, interaction):
        super().__init__(timeout=60)
        self.bot = bot
        self.challenger_id = challenger_id
        self.interaction = interaction
        self.accepted_by = None
        self.accepted_by_user = None
        self.opponent_data = None
        self.message = None
        
        # Add accept button
        accept_button = Button(style=discord.ButtonStyle.gray, label="Accept", emoji="<:claim:1345629396215791616>", custom_id="confirm")
        accept_button.callback = self.confirm_callback
        self.add_item(accept_button)
    
    async def confirm_callback(self, interaction: discord.Interaction):
        try:
            # Prevent challenger from accepting their own challenge
            if str(interaction.user.id) == self.challenger_id:
                await interaction.response.send_message("You can't accept your own challenge!", ephemeral=True)
                logger.warning(f"User {interaction.user.id} attempted to accept their own challenge")
                return
                
            # Check if opponent is a bot
            if interaction.user.bot:
                await interaction.response.send_message("Bots can't accept challenges!", ephemeral=True)
                logger.warning(f"Bot {interaction.user.id} attempted to accept a challenge")
                return
            
            # Check if already accepted
            if self.accepted_by:
                await interaction.response.send_message("This challenge has already been accepted by someone else!", ephemeral=True)
                return
            
            await interaction.response.defer(ephemeral=True)
            
            # Check if user has account and team
            opponent_data = await GameplayDatabaseService.get_user_data(str(interaction.user.id))
            
            if not opponent_data:
                await interaction.followup.send("You don't have an account yet!", ephemeral=True)
                return
                
            opponent_team = opponent_data.get("selected_cards", [])
            
            if not opponent_team:
                await interaction.followup.send("You need to set up your team first! Use the `/select` command to select your wrestlers.", ephemeral=True)
                return
            
            # Store the acceptance
            self.accepted_by = str(interaction.user.id)
            self.accepted_by_user = interaction.user
            self.opponent_data = opponent_data
            
            # Update the challenge message
            challenge_embed = discord.Embed(
                title="🔥 CHALLENGE ACCEPTED 🔥",
                description=f"{interaction.user.mention} has accepted {self.interaction.user.mention}'s challenge!\nThe battle will begin shortly.",
                color=discord.Color.green()
            )
            
            await self.message.edit(embed=challenge_embed, view=None)
            await interaction.followup.send("You've accepted the challenge! Get ready for battle.", ephemeral=True)
            
            self.stop()
            logger.info(f"Open battle challenge accepted: Challenger {self.challenger_id}, Opponent {interaction.user.id}")
        except Exception as e:
            logger.error(f"Error in challenge acceptance: {e}")
            logger.error(traceback.format_exc())
            await interaction.followup.send("An error occurred while accepting the challenge. Please try again.", ephemeral=True)

    async def on_timeout(self):
        try:
            if self.message:
                expired_embed = discord.Embed(
                    title="⏱️ CHALLENGE EXPIRED ⏱️",
                    description="This open challenge has expired with no takers.",
                    color=discord.Color.dark_gray()
                )
                await self.message.edit(embed=expired_embed, view=None)
                logger.info(f"Open battle challenge by {self.challenger_id} timed out without acceptance")
        except Exception as e:
            logger.error(f"Error in open challenge timeout: {e}")
            logger.error(traceback.format_exc())

class GamePlay(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.active_battles = {}
        logger.info("GamePlay cog initialized")
        
    # Helper function: Calculate damage
    def calculate_damage(self, attacker, defender, move_power_percentage, move_name=None, current_stamina=None):
        try:
            # Calculate base power using total_attributes
            total_attributes = attacker.get("total_attribute", 0)
            if total_attributes == 0:
                # If no total_attribute, calculate from individual attributes
                total_attributes = sum([
                    attacker.get("pow", 0), 
                    attacker.get("tgh", 0), 
                    attacker.get("spd", 0), 
                    attacker.get("cha", 0)
                ])
            
            # Calculate move power as a percentage of total attributes
            move_power = int(total_attributes * (move_power_percentage / 100))
            
            # Apply stamina effects if current_stamina is provided
            stamina_mod = 1.0
            if current_stamina is not None:
                if current_stamina <= 20:
                    stamina_mod = 0.5  # 50% damage when very low stamina
                elif current_stamina <= 40:
                    stamina_mod = 0.75  # 75% damage when low stamina
                elif current_stamina <= 60:
                    stamina_mod = 0.9  # 90% damage when medium stamina
                else:
                    stamina_mod = 1.0  # Full damage when high stamina
            
            # Apply bonus/penalties based on rating difference
            ovr_diff = attacker.get("ovr", 0) - defender.get("ovr", 0)
            level_bonus = attacker.get("level", 0) * 0.5
            ovr_bonus = move_power * (ovr_diff * 0.01)
            
            # Style advantage calculation
            style_mod = 0
            style_message = None
            attacker_style = attacker.get("style", "Unknown")
            defender_style = defender.get("style", "Unknown")
            
            if attacker_style in STYLE_ADVANTAGE and defender_style in STYLE_ADVANTAGE:
                if STYLE_ADVANTAGE[attacker_style] == defender_style:
                    style_mod = 0.2 * move_power
                    style_message = f"Style advantage! {attacker_style} is strong against {defender_style}."
                elif STYLE_ADVANTAGE[defender_style] == attacker_style:
                    style_mod = -0.15 * move_power
                    # Chance to bypass disadvantage
                    if random.random() <= 0.1:
                        style_mod = 0  # Bypassed disadvantage
                        style_message = f"{attacker.get('player_name', 'Wrestler')} overcame the style disadvantage!"
                    elif random.random() <= 0.02:
                        style_mod = 0.2 * move_power  # Rare reversal
                        style_message = f"Amazing reversal! {attacker.get('player_name', 'Wrestler')} turned the tables!"
                    else:
                        style_message = f"Style disadvantage! {attacker_style} is weak against {defender_style}."
            
            # Move bonus for special moves
            move_bonus = 0
            if move_name:
                move_bonus = level_bonus
                
            total_damage = (move_power + ovr_bonus + style_mod + move_bonus) * stamina_mod
            
            # Small chance of critical hit
            critical = False
            if random.random() <= 0.1:
                total_damage *= 1.3
                critical = True
                
            return int(max(5, total_damage)), style_message, critical
        except Exception as e:
            logger.error(f"Error calculating damage: {e}")
            logger.error(traceback.format_exc())
            return 50, None, False
        
    @app_commands.command(name="battle", description="Challenge another player or create an open challenge")
    async def battle(self, interaction: discord.Interaction, opponent: discord.User = None):
        user_id = str(interaction.user.id)
        
        try:
            # Check if there's already a battle in this channel
            if interaction.channel_id in self.active_battles:
                await interaction.response.send_message("There's already a battle in progress in this channel!", ephemeral=True)
                logger.warning(f"Battle attempted in channel {interaction.channel_id} where battle is already active")
                return
                
            # If opponent is specified, check if it's a valid opponent
            if opponent:
                # Prevent self-battles
                if opponent.id == interaction.user.id:
                    await interaction.response.send_message("You can't battle yourself!", ephemeral=True)
                    logger.warning(f"User {user_id} attempted to battle themselves")
                    return
                    
                # Check if opponent is a bot
                if opponent.bot:
                    await interaction.response.send_message("You can't battle a bot!", ephemeral=True)
                    logger.warning(f"User {user_id} attempted to battle a bot")
                    return
                    
            await interaction.response.defer(thinking=True)
            
            # Fetch challenger data from DB with retry mechanism
            challenger_data = await GameplayDatabaseService.get_user_data(user_id)
            
            # Check if user has data
            if not challenger_data:
                await interaction.followup.send("You don't have an account yet!")
                logger.info(f"User {user_id} attempted to battle without an account")
                return
            
            # Check if challenger has selected their team
            challenger_team = challenger_data.get("selected_cards", [])
            
            if not challenger_team:
                await interaction.followup.send("You need to set up your team first! Use the `/select` command to select your wrestlers.")
                logger.info(f"User {user_id} attempted to battle without a team setup")
                return
            
            # Handle direct challenge if opponent is specified
            if opponent:
                try:
                    # Fetch opponent data from DB
                    opponent_data = await GameplayDatabaseService.get_user_data(str(opponent.id))
                    
                    if not opponent_data:
                        await interaction.followup.send(f"{opponent.display_name} doesn't have an account yet!")
                        logger.info(f"User {user_id} attempted to battle opponent {opponent.id} who has no account")
                        return
                    
                    # Check if opponent has selected their team
                    opponent_team = opponent_data.get("selected_cards", [])
                    
                    if not opponent_team:
                        await interaction.followup.send(f"{opponent.display_name} hasn't set up their team yet! They need to use the `/select` command first.")
                        logger.info(f"User {user_id} attempted to battle opponent {opponent.id} who has no team setup")
                        return
                    
                    # Direct challenge flow
                    confirm_view = ConfirmBattleView(user_id, str(opponent.id))
                    
                    # Create a nice-looking challenge embed
                    challenge_embed = discord.Embed(
                        title="💥 BATTLE TIME 💥",
                        description=f"{interaction.user.display_name} challenges {opponent.display_name} to a wrestling match!",
                        color=discord.Color.gold()
                    )
                    
                    challenge_embed.set_footer(text="Challenge expires in 60 seconds")
                    
                    # Send with a mention line above to ensure notification
                    challenge_msg = await interaction.followup.send(
                        f"{opponent.mention}, you've been challenged to a wrestling match!",
                        embed=challenge_embed,
                        view=confirm_view
                    )
                    confirm_view.message = challenge_msg
                    logger.info(f"Battle challenge sent: Challenger {user_id}, Opponent {opponent.id}")
                    
                    # Wait for opponent's response
                    await confirm_view.wait()
                    
                    if not confirm_view.accepted:
                        logger.info(f"Battle challenge not accepted: Challenger {user_id}, Opponent {opponent.id}")
                        return
                except Exception as e:
                    logger.error(f"Error in direct battle challenge: {e}")
                    logger.error(traceback.format_exc())
                    await interaction.followup.send("An error occurred while setting up the direct challenge. Please try again later.")
                    return
                
            # Handle open challenge if no opponent specified
            else:
                try:
                    # Create an open challenge view
                    open_challenge_view = OpenChallengeView(self.bot, user_id, interaction)
                    
                    challenge_embed = discord.Embed(
                        title="🔥 OPEN CHALLENGE 🔥",
                        description=f"{interaction.user.mention} has issued an open challenge!",
                        color=discord.Color.red()
                    )
                    challenge_embed.set_footer(text="Challenge expires in 60 seconds")
                    
                    # Send open challenge message
                    challenge_msg = await interaction.followup.send(embed=challenge_embed, view=open_challenge_view)
                    open_challenge_view.message = challenge_msg
                    logger.info(f"Open battle challenge created by {user_id}")
                    
                    # Wait for someone to accept
                    await open_challenge_view.wait()
                    
                    if not open_challenge_view.accepted_by:
                        await interaction.followup.send("Challenge expired! No one accepted the open challenge.")
                        logger.info(f"Open battle challenge by {user_id} expired without acceptance")
                        return
                    
                    # Set opponent based on who accepted
                    opponent = open_challenge_view.accepted_by_user
                    opponent_data = open_challenge_view.opponent_data
                    opponent_team = opponent_data.get("selected_cards", [])
                    
                    logger.info(f"Open battle challenge by {user_id} accepted by {open_challenge_view.accepted_by}")
                except Exception as e:
                    logger.error(f"Error in open battle challenge: {e}")
                    logger.error(traceback.format_exc())
                    await interaction.followup.send("An error occurred while setting up the open challenge. Please try again later.")
                    return
            
            # Mark this channel as having an active battle
            self.active_battles[interaction.channel_id] = True
            logger.info(f"Starting battle in channel {interaction.channel_id}")
            
            try:
                # Let challenger select a card from their team
                challenger_select_view = CardSelectView(challenger_team, user_id)
                
                challenger_msg = await interaction.followup.send(
                    f"{interaction.user.mention}, select a wrestler from your team for the battle:",
                    view=challenger_select_view
                )
                challenger_select_view.message = challenger_msg
                
                await challenger_select_view.wait()
                challenger_card = challenger_select_view.selected_card
                
                if not challenger_card:
                    await interaction.followup.send("Challenge canceled - no wrestler selected.")
                    logger.info(f"Battle canceled - challenger {user_id} did not select a card")
                    del self.active_battles[interaction.channel_id]
                    return
                
                # Check if challenger's card has moves
                challenger_moves = challenger_card.get('moves', [])
                challenger_moves_count = sum(1 for move in challenger_moves if move)
                if not any(challenger_moves):
                    await interaction.followup.send(f"Challenge canceled - {challenger_card['player_name']} doesn't know any moves yet! Use `/train` to teach them moves first.")
                    logger.info(f"Battle canceled - challenger {user_id}'s card has no moves")
                    del self.active_battles[interaction.channel_id]
                    return
                elif challenger_moves_count < 3:
                    await interaction.followup.send(f"Challenge canceled - {challenger_card['player_name']} needs at least 3 moves trained to battle! Currently has {challenger_moves_count}/5 moves. Use `/train` to teach them more moves.")
                    logger.info(f"Battle canceled - challenger {user_id}'s card has insufficient moves: {challenger_moves_count}/5")
                    del self.active_battles[interaction.channel_id]
                    return
                    
                # Let opponent select a card from their team
                opponent_select_view = CardSelectView(opponent_team, str(opponent.id))
                
                opponent_msg = await interaction.followup.send(
                    f"{opponent.mention}, select a wrestler from your team for the battle:",
                    view=opponent_select_view
                )
                opponent_select_view.message = opponent_msg
                
                await opponent_select_view.wait()
                opponent_card = opponent_select_view.selected_card
                
                if not opponent_card:
                    await interaction.followup.send("Challenge canceled - no wrestler selected.")
                    logger.info(f"Battle canceled - opponent {opponent.id} did not select a card")
                    del self.active_battles[interaction.channel_id]
                    return
                
                # Check if opponent's card has moves
                opponent_moves = opponent_card.get('moves', [])
                opponent_moves_count = sum(1 for move in opponent_moves if move)
                if not any(opponent_moves):
                    await interaction.followup.send(f"Challenge canceled - {opponent_card['player_name']} doesn't know any moves yet! Use `/train` to teach them moves first.")
                    logger.info(f"Battle canceled - opponent {opponent.id}'s card has no moves")
                    del self.active_battles[interaction.channel_id]
                    return
                elif opponent_moves_count < 3:
                    await interaction.followup.send(f"Challenge canceled - {opponent_card['player_name']} needs at least 3 moves trained to battle! Currently has {opponent_moves_count}/5 moves. Use `/train` to teach them more moves.")
                    logger.info(f"Battle canceled - opponent {opponent.id}'s card has insufficient moves: {opponent_moves_count}/5")
                    del self.active_battles[interaction.channel_id]
                    return
                    
                # Begin the battle!
                try:
                    await interaction.followup.send(
                        f"### 🔥 **Battle Begin!** 🔥\n"
                        f"{interaction.user.mention}'s **{challenger_card['player_name']}** ({challenger_card.get('ovr', 0)} OVR, {challenger_card.get('style', 'Unknown')} {STYLE_EMOJIS.get(challenger_card.get('style', ''), '')})\n"
                        f"VS\n"
                        f"{opponent.mention}'s **{opponent_card['player_name']}** ({opponent_card.get('ovr', 0)} OVR, {opponent_card.get('style', 'Unknown')} {STYLE_EMOJIS.get(opponent_card.get('style', ''), '')})"
                    )
                    logger.info(f"Battle started between {user_id}'s {challenger_card['player_name']} and {opponent.id}'s {opponent_card['player_name']}")
                    
                    # Set initial HP and stamina
                    challenger_hp = 1000
                    opponent_hp = 1000
                    challenger_stamina = 100
                    opponent_stamina = 100
                    
                    round_num = 1
                    
                    # Initialize tracking variables for battle
                    challenger_used_moves = []
                    challenger_special_move_count = 2
                    opponent_used_moves = []
                    opponent_special_move_count = 2
                except Exception as e:
                    logger.error(f"Error setting up battle: {e}")
                    logger.error(traceback.format_exc())
                    await interaction.followup.send("An error occurred while setting up the battle. Please try again later.")
                    if interaction.channel_id in self.active_battles:
                        del self.active_battles[interaction.channel_id]
                    return
                
                # Battle loop
                while challenger_hp > 0 and opponent_hp > 0 and round_num <= 10:
                    # Create an embed for the round status
                    status_embed = discord.Embed(
                        title=f"Round {round_num}",
                        description="Select your move to attack!",
                        color=discord.Color.gold()
                    )
                    
                    # Add challenger status
                    status_embed.add_field(
                        name=f"{challenger_card['player_name']} ({interaction.user.display_name})",
                        value=f"❤️ HP: {challenger_hp}/1000\n⚡ Stamina: {challenger_stamina}/100",
                        inline=True
                    )
                    
                    # Add opponent status
                    status_embed.add_field(
                        name=f"{opponent_card['player_name']} ({opponent.display_name})",
                        value=f"❤️ HP: {opponent_hp}/1000\n⚡ Stamina: {opponent_stamina}/100",
                        inline=True
                    )
                    
                    # Send the status
                    await interaction.followup.send(embed=status_embed)
                    logger.debug(f"Battle round {round_num} status sent")
                    
                    # Both players select moves simultaneously
                    challenger_move_future = asyncio.Future()
                    opponent_move_future = asyncio.Future()
                    
                    # Define callback functions for move selection
                    async def challenger_move_selected(move_index):
                        nonlocal challenger_used_moves, challenger_special_move_count
                        try:
                            # Limit the 5th move usage (move index 4)
                            if move_index == '4':
                                if challenger_special_move_count <= 0:
                                    # This shouldn't happen due to interface restrictions, but just in case
                                    await interaction.followup.send(f"{interaction.user.mention}, you've already used your special move twice in this battle!")
                                    return
                                challenger_special_move_count -= 1
                            
                            # Add to used moves for cooldown
                            challenger_used_moves.append(move_index)
                            if len(challenger_used_moves) > 2:
                                challenger_used_moves.pop(0)
                                
                            challenger_move_future.set_result(move_index)
                            logger.debug(f"Challenger {user_id} selected move {move_index}")
                        except Exception as e:
                            logger.error(f"Error in challenger move selection: {e}")
                            logger.error(traceback.format_exc())
                            # Set a default move in case of error
                            if not challenger_move_future.done():
                                challenger_move_future.set_result('0')
                        
                    async def opponent_move_selected(move_index):
                        nonlocal opponent_used_moves, opponent_special_move_count
                        try:
                            # Limit the 5th move usage (move index 4)
                            if move_index == '4':
                                if opponent_special_move_count <= 0:
                                    # This shouldn't happen due to interface restrictions, but just in case
                                    await interaction.followup.send(f"{opponent.mention}, you've already used your special move twice in this battle!")
                                    return
                                opponent_special_move_count -= 1
                            
                            # Add to used moves for cooldown
                            opponent_used_moves.append(move_index)
                            if len(opponent_used_moves) > 2:
                                opponent_used_moves.pop(0)
                                
                            opponent_move_future.set_result(move_index)
                            logger.debug(f"Opponent {opponent.id} selected move {move_index}")
                        except Exception as e:
                            logger.error(f"Error in opponent move selection: {e}")
                            logger.error(traceback.format_exc())
                            # Set a default move in case of error
                            if not opponent_move_future.done():
                                opponent_move_future.set_result('0')
                    
                    # Create and send move selection views for both players
                    try:
                        challenger_view = MoveSelectView(
                            challenger_moves, 
                            user_id, 
                            challenger_move_selected,
                            challenger_used_moves,
                            challenger_special_move_count
                        )
                        
                        # Send move selection as DM to challenger instead of ephemeral message
                        try:
                            challenger_dm = await interaction.user.send(
                                f"**Battle Round {round_num}**: Select your move for {challenger_card['player_name']}:",
                                view=challenger_view
                            )
                            challenger_view.message = challenger_dm
                            # Only ping in channel for Round 1
                            if round_num == 1:
                                await interaction.followup.send(f"{interaction.user.mention}, check your DMs to select your move!")
                            logger.debug(f"Sent move selection DM to challenger {user_id}")
                        except discord.Forbidden:
                            # Fall back to channel message if DMs are disabled
                            logger.warning(f"Could not send DM to challenger {user_id} - DMs disabled")
                            await interaction.followup.send(
                                f"{interaction.user.mention}, I couldn't send you a DM. Please enable DMs from server members and try again.",
                                ephemeral=True
                            )
                            del self.active_battles[interaction.channel_id]
                            return
                        
                        opponent_view = MoveSelectView(
                            opponent_moves, 
                            str(opponent.id), 
                            opponent_move_selected,
                            opponent_used_moves,
                            opponent_special_move_count
                        )
                        
                        # Send move selection as DM to opponent instead of ephemeral message
                        try:
                            opponent_dm = await opponent.send(
                                f"**Battle Round {round_num}**: Select your move for {opponent_card['player_name']}:",
                                view=opponent_view
                            )
                            opponent_view.message = opponent_dm
                            # Only ping in channel for Round 1
                            if round_num == 1:
                                await interaction.followup.send(f"{opponent.mention}, check your DMs to select your move!")
                            logger.debug(f"Sent move selection DM to opponent {opponent.id}")
                        except discord.Forbidden:
                            # Fall back to channel message if DMs are disabled
                            logger.warning(f"Could not send DM to opponent {opponent.id} - DMs disabled")
                            await interaction.followup.send(
                                f"{opponent.mention}, I couldn't send you a DM. Please enable DMs from server members and try again.",
                                ephemeral=True
                            )
                            del self.active_battles[interaction.channel_id]
                            return
                        
                        # Wait for both players to select moves (with initial 30s timeout + warnings)
                        try:
                            # First attempt - 30 seconds
                            await asyncio.wait_for(
                                asyncio.gather(challenger_move_future, opponent_move_future, return_exceptions=True), 
                                timeout=30.0
                            )
                            
                            # Check if either player hasn't selected a move yet
                            if not challenger_move_future.done():
                                # Send first warning to challenger
                                await interaction.user.send(
                                    "⚠️ **WARNING 1**: Please select your move in the next 30 seconds or you will be penalized!"
                                )
                                await interaction.followup.send(f"⚠️ {interaction.user.mention} hasn't selected a move yet! First warning issued.")
                                
                            if not opponent_move_future.done():
                                # Send first warning to opponent
                                await opponent.send(
                                    "⚠️ **WARNING 1**: Please select your move in the next 30 seconds or you will be penalized!"
                                )
                                await interaction.followup.send(f"⚠️ {opponent.mention} hasn't selected a move yet! First warning issued.")
                            
                            # If either player still hasn't selected, wait another 30 seconds
                            if not challenger_move_future.done() or not opponent_move_future.done():
                                await asyncio.sleep(30.0)
                                
                                # Second warnings
                                if not challenger_move_future.done():
                                    await interaction.user.send(
                                        "⚠️ **WARNING 2**: Last chance! Select your move in the next 30 seconds or you will lose 10,000 coins and your streak!"
                                    )
                                    await interaction.followup.send(f"⚠️ {interaction.user.mention} still hasn't selected a move! Final warning issued.")
                                    
                                if not opponent_move_future.done():
                                    await opponent.send(
                                        "⚠️ **WARNING 2**: Last chance! Select your move in the next 30 seconds or you will lose 10,000 coins and your streak!"
                                    )
                                    await interaction.followup.send(f"⚠️ {opponent.mention} still hasn't selected a move! Final warning issued.")
                                
                                # Final waiting period
                                await asyncio.sleep(30.0)
                                
                                # Apply penalties for players who didn't select
                                penalty_applied = False
                                
                                if not challenger_move_future.done():
                                    # Apply penalty to challenger - deduct coins and reset streak
                                    await users_collection.update_one(
                                        {"user_id": user_id},
                                        {"$inc": {"balance": -10000}, "$set": {"battle_streak": 0}}
                                    )
                                    await interaction.followup.send(f"🚫 {interaction.user.mention} failed to select a move and has been penalized 10,000 coins. Battle streak reset to 0.")
                                    penalty_applied = True
                                    
                                if not opponent_move_future.done():
                                    # Apply penalty to opponent - deduct coins and reset streak
                                    await users_collection.update_one(
                                        {"user_id": str(opponent.id)},
                                        {"$inc": {"balance": -10000}, "$set": {"battle_streak": 0}}
                                    )
                                    await interaction.followup.send(f"🚫 {opponent.mention} failed to select a move and has been penalized 10,000 coins. Battle streak reset to 0.")
                                    penalty_applied = True
                                
                                if penalty_applied:
                                    # Cancel the battle
                                    await interaction.followup.send("❌ Battle canceled due to inactivity from one or both players.")
                                    del self.active_battles[interaction.channel_id]
                                    return
                                
                        except asyncio.TimeoutError:
                            # This will only be reached if neither player selects after all warnings
                            logger.warning(f"Move selection completely timed out in battle between {user_id} and {opponent.id}")
                            await interaction.followup.send("Battle canceled - players took too long to select moves.")
                            del self.active_battles[interaction.channel_id]
                            return
                    except Exception as e:
                        logger.error(f"Error in move selection process: {e}")
                        logger.error(traceback.format_exc())
                        await interaction.followup.send("An error occurred during the battle. Please try again.")
                        if interaction.channel_id in self.active_battles:
                            del self.active_battles[interaction.channel_id]
                        return
                    
                    # Get the selected moves
                    try:
                        challenger_move_index = challenger_move_future.result()
                        opponent_move_index = opponent_move_future.result()
                        
                        # Get move info from the selected indexes
                        challenger_move = challenger_moves[int(challenger_move_index)]
                        opponent_move = opponent_moves[int(opponent_move_index)]
                        
                        # Calculate move power based on move index
                        move_power_ranges = {
                            0: (30, 40),  # Move 1: 30-40% of total_attributes
                            1: (30, 40),  # Move 2: 30-40% of total_attributes
                            2: (40, 45),  # Move 3: 40-45% of total_attributes
                            3: (45, 50),  # Move 4: 45-50% of total_attributes
                            4: (50, 90)   # Move 5: 50-90% of total_attributes (limited uses)
                        }
                        
                        # Get random power percentage within the range for each move
                        challenger_move_idx = int(challenger_move_index)
                        opponent_move_idx = int(opponent_move_index)
                        
                        min_power, max_power = move_power_ranges.get(challenger_move_idx, (40, 50))
                        challenger_move_power_percentage = random.uniform(min_power, max_power)
                        
                        min_power, max_power = move_power_ranges.get(opponent_move_idx, (40, 50))
                        opponent_move_power_percentage = random.uniform(min_power, max_power)
                        
                        challenger_move_name = challenger_move["name"]
                        opponent_move_name = opponent_move["name"]
                        
                        # Calculate damages using the new percentage-based system
                        challenger_damage, challenger_style_msg, challenger_crit = self.calculate_damage(
                            challenger_card, opponent_card, challenger_move_power_percentage, challenger_move_name, challenger_stamina
                        )
                        
                        opponent_damage, opponent_style_msg, opponent_crit = self.calculate_damage(
                            opponent_card, challenger_card, opponent_move_power_percentage, opponent_move_name, opponent_stamina
                        )
                        
                        # Apply damage
                        opponent_hp -= challenger_damage
                        challenger_hp -= opponent_damage
                        
                        # Reduce stamina
                        challenger_stamina = max(0, challenger_stamina - random.randint(2, 20))
                        opponent_stamina = max(0, opponent_stamina - random.randint(2, 20))
                        
                        # Create result embed
                        result_embed = discord.Embed(title=f"Round {round_num} Results", color=discord.Color.blue())
                        
                        # Challenger attack description
                        challenger_attack = f"{interaction.user.mention}'s **{challenger_card['player_name']}** used "
                        challenger_attack += f"**{challenger_move_name}**"
                        challenger_attack += f" and dealt **{challenger_damage}** damage!"
                        if challenger_crit:
                            challenger_attack += " **CRITICAL HIT!** 💥"
                        if challenger_style_msg:
                            challenger_attack += f"\n*{challenger_style_msg}*"
                        # Add stamina effect message
                        if challenger_stamina <= 20:
                            challenger_attack += f"\n*{challenger_card['player_name']} is exhausted! Damage reduced by 50%!*"
                        elif challenger_stamina <= 40:
                            challenger_attack += f"\n*{challenger_card['player_name']} is tired! Damage reduced by 25%!*"
                        elif challenger_stamina <= 60:
                            challenger_attack += f"\n*{challenger_card['player_name']} is getting tired! Damage reduced by 10%!*"
                            
                        # Opponent attack description
                        opponent_attack = f"{opponent.mention}'s **{opponent_card['player_name']}** used "
                        opponent_attack += f"**{opponent_move_name}**"
                        opponent_attack += f" and dealt **{opponent_damage}** damage!"
                        if opponent_crit:
                            opponent_attack += " **CRITICAL HIT!** 💥"
                        if opponent_style_msg:
                            opponent_attack += f"\n*{opponent_style_msg}*"
                        # Add stamina effect message
                        if opponent_stamina <= 20:
                            opponent_attack += f"\n*{opponent_card['player_name']} is exhausted! Damage reduced by 50%!*"
                        elif opponent_stamina <= 40:
                            opponent_attack += f"\n*{opponent_card['player_name']} is tired! Damage reduced by 25%!*"
                        elif opponent_stamina <= 60:
                            opponent_attack += f"\n*{opponent_card['player_name']} is getting tired! Damage reduced by 10%!*"
                        
                        result_embed.add_field(name="First Attack", value=challenger_attack, inline=False)
                        result_embed.add_field(name="Counter Attack", value=opponent_attack, inline=False)
                        
                        # Current status
                        result_embed.add_field(
                            name="Current Status",
                            value=(
                                f"**{challenger_card['player_name']}**: ❤️ {max(0, challenger_hp)}/1000 | ⚡ {challenger_stamina}/100\n"
                                f"**{opponent_card['player_name']}**: ❤️ {max(0, opponent_hp)}/1000 | ⚡ {opponent_stamina}/100"
                            ),
                            inline=False
                        )
                        
                        await interaction.followup.send(embed=result_embed)
                        logger.debug(f"Round {round_num} results sent: Challenger damage {challenger_damage}, Opponent damage {opponent_damage}")
                        
                        # Brief delay between rounds
                        await asyncio.sleep(3)
                        
                        # Increment round number
                        round_num += 1
                    except Exception as e:
                        logger.error(f"Error processing battle round {round_num}: {e}")
                        logger.error(traceback.format_exc())
                        await interaction.followup.send("An error occurred during the battle round. Please try again.")
                        if interaction.channel_id in self.active_battles:
                            del self.active_battles[interaction.channel_id]
                        return
                
                # Determine winner
                try:
                    if challenger_hp <= 0 and opponent_hp <= 0:
                        # Decide winner by final-round damage dealt
                        if challenger_damage > opponent_damage:
                            winner = interaction.user
                            result = f"🏆 **{interaction.user.mention}'s {challenger_card['player_name']} WINS by last strike!**"
                            winner_card = challenger_card
                            win_reason = "Last strike advantage"
                            is_challenger_winner = True
                        elif opponent_damage > challenger_damage:
                            winner = opponent
                            result = f"🏆 **{opponent.mention}'s {opponent_card['player_name']} WINS by last strike!**"
                            winner_card = opponent_card
                            win_reason = "Last strike advantage"
                            is_challenger_winner = False
                        else:
                            # If damage equal, use OVR difference
                            if challenger_card['ovr'] > opponent_card['ovr']:
                                winner = interaction.user
                                result = f"🏆 **{interaction.user.mention}'s {challenger_card['player_name']} WINS by OVR advantage!**"
                                winner_card = challenger_card
                                win_reason = "OVR advantage"
                                is_challenger_winner = True
                            elif opponent_card['ovr'] > challenger_card['ovr']:
                                winner = opponent
                                result = f"🏆 **{opponent.mention}'s {opponent_card['player_name']} WINS by OVR advantage!**"
                                winner_card = opponent_card
                                win_reason = "OVR advantage"
                                is_challenger_winner = False
                            else:
                                # Final fallback: random winner
                                winner = random.choice([interaction.user, opponent])
                                winner_card = challenger_card if winner == interaction.user else opponent_card
                                result = f"🏆 **{winner.mention}'s {winner_card['player_name']} WINS by sudden death decision!**"
                                win_reason = "Sudden death decision (crowd chant breaks the tie!)"
                                is_challenger_winner = (winner == interaction.user)
                    elif challenger_hp <= 0:
                        result = f"🏆 **{opponent.mention}'s {opponent_card['player_name']} WINS!**"
                        winner = opponent
                        winner_card = opponent_card
                        win_reason = "Knockout victory"
                        is_challenger_winner = False
                    else:
                        result = f"🏆 **{interaction.user.mention}'s {challenger_card['player_name']} WINS!**"
                        winner = interaction.user
                        winner_card = challenger_card
                        win_reason = "Knockout victory"
                        is_challenger_winner = True
                    
                    # Create final result embed
                    final_embed = discord.Embed(
                        title="Match Results",
                        description=result,
                        color=discord.Color.green()
                    )
                    
                    # Add the win reason to the embed
                    final_embed.add_field(
                        name="Victory Condition",
                        value=win_reason,
                        inline=False
                    )
                    
                    # Award prizes to winner and loser
                    if winner:
                        # Fixed rewards
                        coins_reward_winner = 3000
                        coins_reward_loser = 500
                        
                        try:
                            # Update winner in database - track battle stats
                            if is_challenger_winner:
                                await GameplayDatabaseService.update_battle_stats(
                                    user_id, 
                                    True, 
                                    coins_reward_winner, 
                                    1
                                )
                                # Update opponent stats
                                await GameplayDatabaseService.update_battle_stats(
                                    str(opponent.id),
                                    False,
                                    coins_reward_loser,
                                    0
                                )
                                loser = opponent
                            else:
                                await GameplayDatabaseService.update_battle_stats(
                                    str(opponent.id),
                                    True,
                                    coins_reward_winner,
                                    1
                                )
                                # Update challenger stats
                                await GameplayDatabaseService.update_battle_stats(
                                    user_id,
                                    False,
                                    coins_reward_loser,
                                    0
                                )
                                loser = interaction.user
                            
                            # Get updated streak from database to show in results
                            winner_data = await GameplayDatabaseService.get_user_data(str(winner.id))
                            winner_streak = winner_data.get("battle_streak", 1)  # Default to 1 if not found
                            
                            final_embed.add_field(
                                name="Rewards",
                                value=f"{winner.mention} received:\n {coins_reward_winner} <:wcoin:1345744175068352543>\n\n{loser.mention} received:\n {coins_reward_loser} <:wcoin:1345744175068352543>",
                                inline=False
                            )
                            
                            # Add streak information
                            final_embed.add_field(
                                name="🔥 Win Streak",
                                value=f"{winner.mention} is on a **{winner_streak}** win streak!",
                                inline=False
                            )
                            
                            logger.info(f"Battle finished. Winner: {winner.id}, Loser: {loser.id}, Reason: {win_reason}")
                        except Exception as e:
                            logger.error(f"Error updating battle stats: {e}")
                            logger.error(traceback.format_exc())
                            # Add error info to embed
                            final_embed.add_field(
                                name="⚠️ Reward Error",
                                value="There was an error awarding prizes. Please contact an administrator.",
                                inline=False
                            )
                    
                    # Send DM notifications to both players about battle end
                    try:
                        await interaction.user.send(
                            f"🎮 **Battle End!**\n"
                            f"The battle between {challenger_card['player_name']} and {opponent_card['player_name']} has ended.\n"
                            f"Check the results in {interaction.channel.mention}!"
                        )
                    except discord.Forbidden:
                        logger.warning(f"Could not send DM to challenger {user_id}")
                        
                    try:
                        await opponent.send(
                            f"🎮 **Battle End!**\n"
                            f"The battle between {challenger_card['player_name']} and {opponent_card['player_name']} has ended.\n"
                            f"Check the results in {interaction.channel.mention}!"
                        )
                    except discord.Forbidden:
                        logger.warning(f"Could not send DM to opponent {opponent.id}")
                    
                    await interaction.followup.send(embed=final_embed)
                except Exception as e:
                    logger.error(f"Error determining battle winner and rewards: {e}")
                    logger.error(traceback.format_exc())
                    await interaction.followup.send("An error occurred while determining the battle results. Please contact an administrator.")
            
            except Exception as e:
                logger.error(f"Error in battle command: {e}")
                logger.error(traceback.format_exc())
                await interaction.followup.send("An error occurred during the battle. Please try again.")
            finally:
                # Clear the active battle flag
                if interaction.channel_id in self.active_battles:
                    del self.active_battles[interaction.channel_id]
                    logger.info(f"Cleared active battle flag for channel {interaction.channel_id}")
        except Exception as e:
            logger.error(f"Unhandled error in battle command: {e}")
            logger.error(traceback.format_exc())
            try:
                await interaction.followup.send("An unexpected error occurred. Please try again later.")
            except:
                try:
                    await interaction.response.send_message("An unexpected error occurred. Please try again later.", ephemeral=True)
                except:
                    pass  # Last resort if all else fails
        
async def setup(bot):
    await bot.add_cog(GamePlay(bot))
