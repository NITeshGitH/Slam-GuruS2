import discord
from discord.ext import commands, tasks
from discord import app_commands
import asyncio
import random
import logging
from datetime import datetime, UTC
from typing import Dict, List, Optional, Set, Union, cast
from motor.motor_asyncio import AsyncIOMotorCursor
from db import db
from utilss.checks import check_maintenance

# --- Configuration ---
logger = logging.getLogger(__name__)
ATLAS_LOBBY_TIMEOUT_SECONDS = 600
MAX_PLAYERS = 10
GAME_START_DELAY = 5
REWARD_COINS = 250
HARD_MODE_TIMER_FLOOR = 5

# --- Timer Settings by Difficulty ---
DIFFICULTY_TIMERS = {
    "easy": 30,
    "normal": 20,
    "hard": 10,
}

# --- Database Service ---
class AtlasDatabaseService:
    """Handles all database operations for Atlas game."""
    
    _wrestler_cache: Optional[Set[str]] = None
    _cache_time: Optional[datetime] = None
    _cache_duration_seconds = 3600  # 1 hour cache
    
    @classmethod
    async def get_wrestler_names(cls) -> Set[str]:
        """Fetch all unique wrestler names from db.cards collection with caching."""
        now = datetime.now(UTC)
        
        # Check if cache is valid
        if (cls._wrestler_cache is not None and 
            cls._cache_time is not None and 
            (now - cls._cache_time).total_seconds() < cls._cache_duration_seconds):
            return cls._wrestler_cache
        
        try:
            cursor = cast(AsyncIOMotorCursor, await db.cards.find({}, {"player_name": 1}))
            cards = await cursor.to_list(length=None)
            cls._wrestler_cache = {
                card["player_name"].lower() 
                for card in cards 
                if card.get("player_name")
            }
            cls._cache_time = now
            logger.info(f"Refreshed wrestler cache with {len(cls._wrestler_cache)} names.")
            return cls._wrestler_cache
        except Exception as e:
            logger.error(f"Failed to fetch wrestler names from db.cards: {e}")
            # Return empty set if fetch fails, or cached data if available
            return cls._wrestler_cache or set()
    
    @staticmethod
    async def award_coins(user_id: int, amount: int):
        """Awards coins to a user for winning."""
        try:
            await db.users.update_one(
                {"user_id": str(user_id)},
                {"$inc": {"balance": amount}},
                upsert=True
            )
            logger.info(f"Awarded {amount} coins to user {user_id} for winning Atlas.")
        except Exception as e:
            logger.error(f"Failed to award coins to user {user_id}: {e}")

    @staticmethod
    async def increment_games_played(user_ids: List[int]):
        """Increment atlas_games count for all participants."""
        try:
            for user_id in user_ids:
                await db.users.update_one(
                    {"user_id": str(user_id)},
                    {"$inc": {"activity.atlas_games": 1}},
                    upsert=True
                )
            logger.info(f"Incremented atlas_games for {len(user_ids)} users.")
        except Exception as e:
            logger.error(f"Failed to increment games played: {e}")

    @staticmethod
    async def increment_wins(user_id: int):
        """Increment atlas_wins count for the winner."""
        try:
            await db.users.update_one(
                {"user_id": str(user_id)},
                {"$inc": {"activity.atlas_wins": 1}},
                upsert=True
            )
            logger.info(f"Incremented atlas_wins for user {user_id}.")
        except Exception as e:
            logger.error(f"Failed to increment wins for user {user_id}: {e}")


class AtlasGame:
    """Represents a single instance of the Atlas game."""
    def __init__(
        self, 
        interaction: discord.Interaction, 
        min_players: int = 2, 
        difficulty: str = "normal"
    ):
        self.interaction = interaction
        self.channel = interaction.channel
        self.host = interaction.user
        self.players: List[Union[discord.User, discord.Member]] = [self.host]
        self.is_active = False
        self.is_lobby_open = True
        self.turn_index = 0
        self.current_letter = ''
        self.used_wrestlers: Set[str] = set()
        self.message: Optional[discord.Message] = None
        self.turn_task: Optional[asyncio.Task] = None
        self.game_id = random.randint(1000, 9999)
        
        # Configurable settings
        self.min_players = min_players
        self.difficulty = difficulty
        self.lobby_start_time = datetime.now(UTC)
        self.rounds_played = 0
        self.all_participants: List[int] = []  # Track all who joined for stats

    def get_current_timer(self) -> int:
        """Calculate current timer based on difficulty and rounds played."""
        base_timer = DIFFICULTY_TIMERS.get(self.difficulty, 20)
        if self.difficulty == "hard":
            # Decrease by 1 second each round, with a floor
            decreased_timer = base_timer - (self.rounds_played - 1)
            return max(HARD_MODE_TIMER_FLOOR, decreased_timer)
        return base_timer

    def get_current_player(self) -> Optional[Union[discord.User, discord.Member]]:
        if self.players:
            return self.players[self.turn_index]
        return None

    def next_turn(self):
        if not self.players: return
        self.turn_index = (self.turn_index + 1) % len(self.players)
        # Increment round when we complete a full cycle
        if self.turn_index == 0:
            self.rounds_played += 1

    def eliminate_current_player(self):
        if not self.players: return None
        eliminated_player = self.players.pop(self.turn_index)
        if self.turn_index >= len(self.players) and self.players:
            self.turn_index = 0
        return eliminated_player
    
    def remove_player(self, user: Union[discord.User, discord.Member]):
        """Removes a player and adjusts the turn index correctly."""
        if user not in self.players:
            return

        is_current_turn = self.get_current_player() == user
        player_index = self.players.index(user)
        self.players.remove(user)

        if self.is_active:
            if is_current_turn:
                if self.turn_index >= len(self.players) and self.players:
                    self.turn_index = 0
            elif player_index < self.turn_index:
                self.turn_index -= 1

    def get_lobby_remaining_time(self) -> tuple[int, int]:
        """Returns (minutes, seconds) remaining in lobby timeout."""
        elapsed = (datetime.now(UTC) - self.lobby_start_time).total_seconds()
        remaining = max(0, ATLAS_LOBBY_TIMEOUT_SECONDS - elapsed)
        minutes = int(remaining // 60)
        seconds = int(remaining % 60)
        return minutes, seconds


class AtlasView(discord.ui.View):
    """View with Join and Start buttons for the Atlas lobby."""
    def __init__(self, game: AtlasGame, cog_instance):
        super().__init__(timeout=ATLAS_LOBBY_TIMEOUT_SECONDS)
        self.game = game
        self.cog = cog_instance

    @discord.ui.button(label="Join", style=discord.ButtonStyle.green, emoji="✅")
    async def join_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user in self.game.players:
            await interaction.response.send_message("You are already in the game!", ephemeral=True)
            return
        if len(self.game.players) >= MAX_PLAYERS:
            await interaction.response.send_message("The game lobby is full!", ephemeral=True)
            return

        self.game.players.append(interaction.user)
        if self.game.message:
            try:
                await self.game.message.edit(embed=self.cog.create_lobby_embed(self.game))
            except discord.HTTPException as e:
                logger.warning(f"Failed to edit lobby message: {e}")
        await interaction.response.send_message("You have joined the game!", ephemeral=True)

    @discord.ui.button(label="Start", style=discord.ButtonStyle.blurple, emoji="▶️")
    async def start_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user != self.game.host:
            await interaction.response.send_message("Only the host can start the game.", ephemeral=True)
            return
        if len(self.game.players) < self.game.min_players:
            await interaction.response.send_message(
                f"You need at least **{self.game.min_players} players** to start.", 
                ephemeral=True
            )
            return

        await interaction.response.defer()
        self.game.is_lobby_open = False
        self.stop()
        await self.cog.start_game(self.game)

    async def on_timeout(self):
        if self.game.is_lobby_open:
            await self.cog.cancel_game(self.game, "**Lobby timed out as the game was not started.**")


class Atlas(commands.Cog):
    # Define the command group as a class attribute
    atlas_group = app_commands.Group(name="atlas", description="Commands for the Atlas word game.")

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.active_games: Dict[int, AtlasGame] = {}

    def create_lobby_embed(self, game: AtlasGame) -> discord.Embed:
        """Create the lobby embed with game settings and remaining time."""
        difficulty_display = {
            "easy": "Easy (30s)",
            "normal": "Normal (20s)", 
            "hard": "Hard (10s, decreasing)"
        }
        
        desc = (
            f"The game will begin shortly! Max *{MAX_PLAYERS}* players.\n\n"
            "*Objective:* Name a wrestler whose name starts with the last letter of the previous wrestler's name.\n\n"
            f"**🎮 Game Settings**\n"
            f"• Minimum Players: **{game.min_players}**\n"
            f"• Difficulty: **{difficulty_display.get(game.difficulty, 'Normal')}**"
        )
        embed = discord.Embed(
            title="`⚔️ Slam Guru Atlas is Starting! ⚔️`", 
            description=desc, 
            color=discord.Color.gold()
        )
        player_list = "\n".join([f"• {player.mention}" for player in game.players]) or "_No players yet._"
        embed.add_field(
            name=f"**Players Joined ({len(game.players)}/{MAX_PLAYERS})**", 
            value=player_list, 
            inline=False
        )
        
        # Add remaining time to footer
        minutes, seconds = game.get_lobby_remaining_time()
        embed.set_footer(
            text=f"Lobby expires in {minutes}m {seconds}s | Hosted by {game.host.display_name} | Game ID: {game.game_id}"
        )
        return embed

    @atlas_group.command(name="start", description="Start a game of wrestler Atlas!")
    @app_commands.describe(
        min_players="Minimum players to start (2-10, default: 2)",
        difficulty="Timer difficulty level"
    )
    @app_commands.choices(difficulty=[
        app_commands.Choice(name="Easy (30 seconds)", value="easy"),
        app_commands.Choice(name="Normal (20 seconds)", value="normal"),
        app_commands.Choice(name="Hard (10 seconds, decreasing)", value="hard"),
    ])
    @check_maintenance()
    async def atlas_start(
        self, 
        interaction: discord.Interaction,
        min_players: app_commands.Range[int, 2, 10] = 2,
        difficulty: str = "normal"
    ):
        # Guild-only check - silently ignore DM usage
        if not interaction.guild:
            return
        
        if not interaction.channel_id:
            await interaction.response.send_message("This command can only be used in a channel.", ephemeral=True)
            logger.warning("Atlas command used in a context without a channel_id.")
            return

        if interaction.channel_id in self.active_games:
            await interaction.response.send_message("**A game of Atlas is already in progress in this channel.**", ephemeral=True)
            return

        # Create game with configurable settings
        game = AtlasGame(interaction, min_players=min_players, difficulty=difficulty)
        self.active_games[interaction.channel_id] = game
        view = AtlasView(game, self)
        embed = self.create_lobby_embed(game)
        
        # FIX: Send as channel message instead of interaction response
        # This avoids the "Invalid Webhook Token" error on timeout
        await interaction.response.send_message("🎮 Starting Atlas game...", ephemeral=True, delete_after=5)
        
        if isinstance(interaction.channel, discord.abc.Messageable):
            game.message = await interaction.channel.send(embed=embed, view=view)
        else:
            logger.error(f"Channel {interaction.channel_id} is not messageable.")
            self.active_games.pop(interaction.channel_id, None)

    async def start_game(self, game: AtlasGame):
        """Start the actual game after lobby phase."""
        game.is_active = True
        game.rounds_played = 1  # Start at round 1
        
        # Store all participants for stats tracking
        game.all_participants = [p.id for p in game.players]
        
        random.shuffle(game.players)
        
        # Disable lobby buttons but keep the lobby embed as history
        if game.message:
            try:
                await game.message.edit(view=None)
            except discord.HTTPException as e:
                logger.warning(f"Failed to remove lobby buttons: {e}")
        
        # Send game start as a new plain text message
        if isinstance(game.channel, discord.abc.Messageable):
            await game.channel.send(
                f"🔥 **The Game is Starting!** 🔥\n"
                f"Get ready — the game begins in `{GAME_START_DELAY}` seconds. Turn order has been randomized."
            )
        
        await asyncio.sleep(GAME_START_DELAY)
        await self.handle_turn(game, is_first_turn=True)

    async def handle_turn(self, game: AtlasGame, is_first_turn=False):
        """Handle the current player's turn."""
        if not game.is_active or len(game.players) <= 1:
            if game.is_active and game.players:
                await self.end_game(game, winner=game.players[0])
            elif game.is_active:
                await self.cancel_game(game, "**Not enough players to continue.**")
            return

        player = game.get_current_player()
        if not player:
            channel_id_for_log = game.channel.id if game.channel else "Unknown"
            logger.error(f"Atlas game {game.game_id} in channel {channel_id_for_log} failed: Could not determine current player when game is active.")
            await self.cancel_game(game, "**A critical error occurred: Could not determine the current player.**")
            return

        current_timer = game.get_current_timer()
        remaining_players = ", ".join([p.display_name for p in game.players])
        
        # Build timer info
        timer_info = f"⏱️ You have **{current_timer}** seconds to answer."
        if game.difficulty == "hard":
            timer_info += f" *(Round {game.rounds_played})*"
        
        if is_first_turn:
            turn_msg = (
                f"**⚔️ Slam Guru Atlas** — Let's begin! {player.mention}, you're up first. _Name any wrestler to start!_\n"
                f"👥 Remaining: {remaining_players}\n"
                f"{timer_info}"
            )
            game.current_letter = ''
        else:
            turn_msg = (
                f"**⚔️ Slam Guru Atlas** — The letter is **{game.current_letter.upper()}**. {player.mention}, your turn!\n"
                f"👥 Remaining: {remaining_players}\n"
                f"{timer_info}"
            )

        # Send as plain text so the mention actually pings the user
        if isinstance(game.channel, discord.abc.Messageable):
            await game.channel.send(turn_msg)
        
        game.turn_task = asyncio.create_task(self.turn_timeout(game, player, current_timer))

    async def turn_timeout(self, game: AtlasGame, player: Union[discord.User, discord.Member], timeout: int):
        """Handle turn timeout."""
        await asyncio.sleep(timeout)
        if game.is_active and game.get_current_player() == player:
            if isinstance(game.channel, discord.abc.Messageable):
                await game.channel.send(f"**Time's up!** {player.mention} has been **eliminated**.")
            else:
                logger.warning(f"Atlas game {game.game_id} in non-messageable channel. Cannot send timeout message.")
            game.eliminate_current_player()
            await self.handle_turn(game)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        """Listen for wrestler name answers during active games."""
        if message.author.bot or not message.guild: 
            return
        game = self.active_games.get(message.channel.id)
        if not game or not game.is_active or message.author != game.get_current_player(): 
            return

        if game.turn_task: 
            game.turn_task.cancel()
        
        wrestler_name = message.content.strip()
        wrestler_lower = wrestler_name.lower()

        # Fetch valid wrestler names from database
        valid_wrestlers = await AtlasDatabaseService.get_wrestler_names()

        if wrestler_lower not in valid_wrestlers:
            await message.reply(f"`{wrestler_name}` is not a recognized wrestler. You've been **eliminated**!")
            game.eliminate_current_player()
        elif wrestler_lower in game.used_wrestlers:
            await message.reply(f"`{wrestler_name}` has already been used! You've been **eliminated**.")
            game.eliminate_current_player()
        elif game.current_letter and not wrestler_lower.startswith(game.current_letter):
            await message.reply(f"That doesn't start with **'{game.current_letter.upper()}'**! You've been **eliminated**.")
            game.eliminate_current_player()
        else:
            await message.add_reaction("✅")
            game.used_wrestlers.add(wrestler_lower)
            last_letter = ''.join(filter(str.isalpha, wrestler_lower))[-1]
            game.current_letter = last_letter
            game.next_turn()
        
        await self.handle_turn(game)
    
    async def end_game(self, game: AtlasGame, winner: Optional[Union[discord.User, discord.Member]]):
        """Ends the game, announces the winner, and cleans up."""
        game.is_active = False
        
        # Track games played for ALL participants
        if game.all_participants:
            await AtlasDatabaseService.increment_games_played(game.all_participants)
        
        if winner:
            embed = discord.Embed(
                title="`🏆 Game Over! 🏆`",
                description=(
                    f"**Congratulations {winner.mention}!** You are the **Slam Guru Atlas Champion!** 🎉\n\n"
                    f"💰 You have been awarded **{REWARD_COINS} coins**!"
                ),
                color=discord.Color.green()
            )
            embed.set_footer(text=f"Game ID: {game.game_id} | Total wrestlers named: {len(game.used_wrestlers)}")
            await AtlasDatabaseService.award_coins(winner.id, REWARD_COINS)
            await AtlasDatabaseService.increment_wins(winner.id)
        else:
            embed = discord.Embed(title="`Game Over!`", description="The game has concluded.", color=discord.Color.dark_grey())
        
        # Send as a brand new message so the winner announcement is visible
        if isinstance(game.channel, discord.abc.Messageable):
            await game.channel.send(embed=embed)
        
        if game.channel:
            self.active_games.pop(game.channel.id, None)

    async def cancel_game(self, game: AtlasGame, reason: str):
        """Cancel the game and clean up."""
        game.is_active = False
        
        # Disable lobby buttons if still present
        if game.message:
            try:
                await game.message.edit(view=None)
            except discord.HTTPException:
                pass
        
        # Send cancellation as a new message
        embed = discord.Embed(title="`❌ Game Canceled ❌`", description=reason, color=discord.Color.dark_red())
        if isinstance(game.channel, discord.abc.Messageable):
            await game.channel.send(embed=embed)
        
        if game.channel:
            self.active_games.pop(game.channel.id, None)

    # --- Commands ---

    @atlas_group.command(name="time", description="Check remaining time before lobby abandonment.")
    async def time(self, interaction: discord.Interaction):
        """Check remaining time for lobby timeout (only works in lobby phase)."""
        if not interaction.guild:
            return
        
        if not interaction.channel_id:
            return await interaction.response.send_message("This command cannot be used in this context.", ephemeral=True)

        game = self.active_games.get(interaction.channel_id)
        if not game:
            return await interaction.response.send_message("There is no active game in this channel.", ephemeral=True)
        
        if game.is_active:
            # Game has already started, no abandonment timeout
            return await interaction.response.send_message(
                "⚔️ The game has already started! There is no abandonment timeout during active play.", 
                ephemeral=True
            )
        
        # Show lobby remaining time
        minutes, seconds = game.get_lobby_remaining_time()
        await interaction.response.send_message(
            f"⏳ **Lobby Time Remaining**: **{minutes}m {seconds}s**\n"
            f"The game will be canceled if not started before the timer runs out.",
            ephemeral=True
        )

    @atlas_group.command(name="leave", description="Leave the current Atlas game.")
    async def leave(self, interaction: discord.Interaction):
        if not interaction.guild:
            return
        
        if not interaction.channel_id:
            return await interaction.response.send_message("This command cannot be used in this context.", ephemeral=True)

        game = self.active_games.get(interaction.channel_id)
        if not game:
            return await interaction.response.send_message("There is no active game in this channel.", ephemeral=True)
        if interaction.user not in game.players:
            return await interaction.response.send_message("You are not in the current game.", ephemeral=True)

        if interaction.user == game.host:
            if game.is_active:
                return await interaction.response.send_message("As the host, you cannot leave an active game. Use `/atlas end` to stop it.", ephemeral=True)
            else:
                await self.cancel_game(game, f"Game canceled because the host, **{interaction.user.mention}**, left.")
                return await interaction.response.send_message("You have left and the game has been canceled.", ephemeral=True)

        was_their_turn = game.get_current_player() == interaction.user
        game.remove_player(interaction.user)

        await interaction.response.send_message(f"**{interaction.user.mention}** has left the game.")

        if game.is_active:
            if len(game.players) < 2:
                winner = game.players[0] if game.players else None
                await self.end_game(game, winner=winner)
            elif was_their_turn:
                await self.handle_turn(game)
        elif game.message:
            try:
                await game.message.edit(embed=self.create_lobby_embed(game))
            except discord.HTTPException as e:
                logger.warning(f"Failed to edit lobby message after leave: {e}")

    @atlas_group.command(name="end", description="Force end the current game (Host Only).")
    async def end(self, interaction: discord.Interaction):
        if not interaction.guild:
            return
        
        if not interaction.channel_id:
            return await interaction.response.send_message("This command cannot be used in this context.", ephemeral=True)

        game = self.active_games.get(interaction.channel_id)
        if not game:
            return await interaction.response.send_message("There is no active game in this channel.", ephemeral=True)
        if interaction.user != game.host:
            return await interaction.response.send_message("Only the **host** can end the game.", ephemeral=True)

        await interaction.response.send_message("You have ended the game.", ephemeral=True)
        await self.cancel_game(game, f"Game forcefully ended by the host, **{interaction.user.mention}**.")

    @atlas_group.command(name="status", description="Shows the status of the current game.")
    async def status(self, interaction: discord.Interaction):
        if not interaction.guild:
            return
        
        if not interaction.channel_id:
            return await interaction.response.send_message("This command cannot be used in this context.", ephemeral=True)

        game = self.active_games.get(interaction.channel_id)
        if not game:
            return await interaction.response.send_message("There is no active game in this channel.", ephemeral=True)

        if not game.is_active:
            minutes, seconds = game.get_lobby_remaining_time()
            return await interaction.response.send_message(
                f"The game is currently in the lobby, waiting to start.\n"
                f"⏳ Lobby expires in **{minutes}m {seconds}s**",
                ephemeral=True
            )

        current_player = game.get_current_player()
        if not current_player:
            await interaction.response.send_message("Could not determine the current player.", ephemeral=True)
            return

        embed = discord.Embed(title="`📊 Atlas Game Status 📊`", color=discord.Color.blue())
        embed.add_field(name="**Current Letter**", value=f"**{game.current_letter.upper()}**" if game.current_letter else "N/A", inline=True)
        embed.add_field(name="**Current Turn**", value=current_player.mention, inline=True)
        embed.add_field(name="**Round**", value=str(game.rounds_played), inline=True)
        embed.add_field(name="**Difficulty**", value=game.difficulty.capitalize(), inline=True)
        embed.add_field(name="**Current Timer**", value=f"{game.get_current_timer()}s", inline=True)
        
        players_list = "\n".join(f"• {p.display_name}" for p in game.players)
        embed.add_field(name=f"**Remaining Players ({len(game.players)})**", value=f"```\n{players_list}\n```", inline=False)
        embed.set_footer(text=f"Game ID: {game.game_id}")
        await interaction.response.send_message(embed=embed)

    @atlas_group.command(name="history", description="Shows the wrestlers used in the current game.")
    async def history(self, interaction: discord.Interaction):
        if not interaction.guild:
            return
        
        if not interaction.channel_id:
            return await interaction.response.send_message("This command cannot be used in this context.", ephemeral=True)

        game = self.active_games.get(interaction.channel_id)
        if not game or not game.used_wrestlers:
            return await interaction.response.send_message("No wrestlers have been named yet in the current game.", ephemeral=True)

        history_list = "\n".join(f"• {name.title()}" for name in sorted(list(game.used_wrestlers)))
        embed = discord.Embed(title="`📜 Used Wrestlers 📜`", description=history_list, color=discord.Color.teal())
        embed.set_footer(text=f"{len(game.used_wrestlers)} wrestlers named so far.")
        await interaction.response.send_message(embed=embed, ephemeral=False)

    @atlas_group.command(name="stats", description="Shows a user's Atlas game statistics.")
    @app_commands.describe(user="The user whose stats you want to see (defaults to yourself).")
    async def stats(self, interaction: discord.Interaction, user: Optional[discord.User] = None):
        target_user = user or interaction.user

        user_data = await db.users.find_one({"user_id": str(target_user.id)})
        if not user_data:
            message = f"{target_user.display_name} doesn't have an account yet." if user else "You don't have an account yet."
            await interaction.response.send_message(message, ephemeral=True)
            return
        
        activity = user_data.get("activity", {}) if isinstance(user_data, dict) else {}
        atlas_games_played = activity.get("atlas_games", 0)
        atlas_wins = activity.get("atlas_wins", 0)
        
        embed = discord.Embed(
            title=f"`📜 {target_user.display_name}'s Atlas Stats 📜`",
            color=discord.Color.teal()
        )
        
        if atlas_games_played > 0 or atlas_wins > 0:
            activity_text = f"Games Played: {atlas_games_played}\nWins: {atlas_wins}"
            if atlas_games_played > 0:
                win_rate = (atlas_wins / atlas_games_played) * 100
                activity_text += f"\nWin Rate: {win_rate:.1f}%"
            embed.description = f"```yaml\n{activity_text}\n```"
        else:
            message = f"{target_user.display_name} hasn't played any Atlas games yet." if user else "You haven't played any Atlas games yet."
            embed.description = message
        
        embed.set_thumbnail(url=target_user.display_avatar.url)
        await interaction.response.send_message(embed=embed, ephemeral=False)

    @atlas_group.command(name="help", description="Explains how to play Slam Guru Atlas.")
    async def help(self, interaction: discord.Interaction):
        embed = discord.Embed(title="`❓ How to Play Slam Guru Atlas ❓`", color=discord.Color.orange())
        embed.add_field(
            name="__Objective__",
            value="Be the last player standing by naming wrestlers based on a simple rule.",
            inline=False
        )
        embed.add_field(
            name="__Gameplay__",
            value=(
                "1. The first player names any wrestler.\n"
                "2. The next player must name a wrestler whose name begins with the **last letter** of the previous wrestler's name.\n"
                "3. _For example, if Player 1 says `Roman ReignS`, Player 2 must name a wrestler starting with `S`, like `Seth Rollins`._\n"
                "4. Play continues until only one player remains."
            ),
            inline=False
        )
        embed.add_field(
            name="__Difficulty Modes__",
            value=(
                "• **Easy**: 30 seconds per turn\n"
                "• **Normal**: 20 seconds per turn\n"
                "• **Hard**: 10 seconds, decreasing by 1s each round (min 5s)"
            ),
            inline=False
        )
        embed.add_field(
            name="__Rules__",
            value=(
                "- Time varies based on difficulty setting.\n"
                "- A wrestler's name can only be used **once** per game.\n"
                "- Your answer must be a valid wrestler from the bot's card database."
            ),
            inline=False
        )
        embed.add_field(
            name="__Commands__",
            value=(
                "`/atlas start [min_players] [difficulty]` - Start a new game.\n"
                "`/atlas time` - Check remaining lobby time.\n"
                "`/atlas leave` - Leave the current game lobby or match.\n"
                "`/atlas end` - (Host Only) Forcibly end the game.\n"
                "`/atlas status` - Check the current game's status.\n"
                "`/atlas history` - See wrestlers used in the current game.\n"
                "`/atlas stats [user]` - Check a user's atlas game statistics."
            ),
            inline=False
        )
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(Atlas(bot))
    logger.info("Atlas cog loaded successfully")