import discord
from discord.ext import commands, tasks
from discord import app_commands
import asyncio
import random
import logging
from typing import Dict, List, Optional, Union
from db import db
from utilss.checks import check_maintenance

# --- Configuration ---
logger = logging.getLogger(__name__)
ATLAS_TIMEOUT_SECONDS = 20
ATLAS_LOBBY_TIMEOUT_SECONDS = 600
MAX_PLAYERS = 10
GAME_START_DELAY = 5
REWARD_COINS = 250

# --- Wrestler List ---
# In a real bot, you would load this from a file or database.
WRESTLER_NAMES = [
    "Adam Cole", "AJ Styles", "Akira Tozawa", "Aleister Black", "Alexa Bliss", "Andrade", "Andre the Giant",
    "Angelo Dawkins", "Apollo Crews", "Asuka", "Austin Theory", "Baron Corbin", "Batista", "Bayley",
    "Becky Lynch", "Bianca Belair", "Big E", "Big Show", "Bob Backlund", "Bobby Lashley", "Booker T",
    "Braun Strowman", "Bret Hart", "Bron Breakker", "Bronson Reed", "Brutus Creed", "Bubba Ray Dudley",
    "Buddy Murphy", "Carmella", "Carmelo Hayes", "Cedric Alexander", "Chad Gable", "Charlotte Flair",
    "Chelsea Green", "Chris Jericho", "Christian", "Chyna", "CM Punk", "Cody Rhodes", "Cora Jade",
    "D-Von Dudley", "Damian Priest", "Dexter Lumis", "Dolph Ziggler", "Dominik Mysterio", "Dragon Lee",
    "Drew McIntyre", "Dusty Rhodes", "Eddie Guerrero", "Edge", "Elias", "Erik", "Finn Balor",
    "Gable Steveson", "Gigi Dolin", "Giovanni Vinci", "Goldberg", "Grayson Waller", "Gunther",
    "Hulk Hogan", "Ilja Dragunov", "Ivar", "Iyo Sky", "Jacy Jayne", "Jade Cargill", "JD McDonagh",
    "Jeff Hardy", "Jey Uso", "Jimmy Uso", "Jinder Mahal", "John Cena", "Johnny Gargano", "Kane",
    "Karrion Kross", "Kevin Owens", "Kofi Kingston", "Kurt Angle", "LA Knight", "Lita", "Liv Morgan",
    "Logan Paul", "Ludwig Kaiser", "Mace", "Macho Man Randy Savage", "Mansoor", "Matt Hardy",
    "Mick Foley", "Montez Ford", "MVP", "Natalya", "Oba Femi", "Omos", "Otis", "Pete Dunne",
    "R-Truth", "Randy Orton", "Raquel Rodriguez", "Raven", "Rey Mysterio", "Ric Flair", "Ricochet",
    "Riddle", "Rikishi", "Rob Van Dam", "Roddy Piper", "Roman Reigns", "Ronda Rousey", "Roxanne Perez",
    "Rusev", "Sabu", "Sami Zayn", "Santos Escobar", "Sasha Banks", "Seth Rollins", "Shawn Michaels",
    "Shayna Baszler", "Sheamus", "Shelton Benjamin", "Shinsuke Nakamura", "Solo Sikoa", "Sonya Deville",
    "Stephanie Vaquer", "Sting", "Stone Cold Steve Austin", "Tamina", "Tazz", "The Great Khali",
    "The Miz", "The Rock", "Tiffany Stratton", "Tommaso Ciampa", "Trick Williams", "Triple H",
    "Trish Stratus", "Tyler Bate", "Ultimate Warrior", "Undertaker", "Veer Mahaan", "Wes Lee",
    "Xavier Woods", "Xia Li", "Zoey Stark"
]
# We need a clean, lowercased set for quick lookups
WRESTLER_NAMES_LOWER = {name.lower() for name in WRESTLER_NAMES}

# --- Database Service ---
class AtlasDatabaseService:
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

class AtlasGame:
    """Represents a single instance of the Atlas game."""
    def __init__(self, interaction: discord.Interaction):
        self.interaction = interaction
        self.channel = interaction.channel
        self.host = interaction.user
        self.players: List[Union[discord.User, discord.Member]] = [self.host]
        self.is_active = False
        self.is_lobby_open = True
        self.turn_index = 0
        self.current_letter = ''
        self.used_wrestlers = set()
        self.message: Optional[discord.Message] = None
        self.turn_task: Optional[asyncio.Task] = None
        self.game_id = random.randint(1000, 9999) # Unique ID for the game

    def get_current_player(self) -> Optional[Union[discord.User, discord.Member]]:
        if self.players:
            return self.players[self.turn_index]
        return None

    def next_turn(self):
        if not self.players: return
        self.turn_index = (self.turn_index + 1) % len(self.players)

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
                # If it was their turn, the index effectively stays the same for the next player
                if self.turn_index >= len(self.players) and self.players:
                    self.turn_index = 0
            elif player_index < self.turn_index:
                # If a player before the current one is removed, shift the index back
                self.turn_index -= 1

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
            await self.game.message.edit(embed=self.cog.create_lobby_embed(self.game))
        await interaction.response.send_message("You have joined the game!", ephemeral=True)

    @discord.ui.button(label="Start", style=discord.ButtonStyle.blurple, emoji="▶️")
    async def start_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user != self.game.host:
            await interaction.response.send_message("Only the host can start the game.", ephemeral=True)
            return
        if len(self.game.players) < 5:
            await interaction.response.send_message(f"You need at least **5 players** to start.", ephemeral=True)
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
        desc = (
            f"The game will begin shortly! Max *{MAX_PLAYERS}* players.\n\n"
            "*Objective:* Name a wrestler whose name starts with the last letter of the previous wrestler's name."
        )
        embed = discord.Embed(title="`⚔️ Slam Guru Atlas is Starting! ⚔️`", description=desc, color=discord.Color.gold())
        player_list = "\n".join([f"• {player.mention}" for player in game.players]) or "_No players yet._"
        embed.add_field(name=f"**Players Joined ({len(game.players)}/{MAX_PLAYERS})**", value=player_list, inline=False)
        embed.set_footer(text=f"Hosted by {game.host.display_name} | Game ID: {game.game_id}")
        return embed

    @atlas_group.command(name="start", description="Start a game of wrestler Atlas!")
    @check_maintenance()
    async def atlas_start(self, interaction: discord.Interaction):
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

        game = AtlasGame(interaction)
        self.active_games[interaction.channel_id] = game
        view = AtlasView(game, self)
        embed = self.create_lobby_embed(game)
        await interaction.response.send_message(embed=embed, view=view)
        game.message = await interaction.original_response()

    async def start_game(self, game: AtlasGame):
        game.is_active = True
        random.shuffle(game.players)
        start_embed = self.create_lobby_embed(game)
        start_embed.title = "`🔥 The Game is Starting! 🔥`"
        start_embed.description = f"**Get ready!** The game will begin in `{GAME_START_DELAY}` seconds. The turn order has been randomized."
        if game.message:
            await game.message.edit(embed=start_embed, view=None)
        await asyncio.sleep(GAME_START_DELAY)
        await self.handle_turn(game, is_first_turn=True)

    async def handle_turn(self, game: AtlasGame, is_first_turn=False):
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

        if is_first_turn:
            turn_description = f"Let's begin! {player.mention}, you're up first. _Name any wrestler to start!_"
            game.current_letter = ''
        else:
            turn_description = f"The letter is **{game.current_letter.upper()}**. {player.mention}, your turn!"

        embed = discord.Embed(title="`Slam Guru Atlas`", description=turn_description, color=discord.Color.blue())
        remaining_players = "\n".join([f"• {p.display_name}" for p in game.players])
        embed.add_field(name="**Remaining Wrestlers**", value=f"```\n{remaining_players}\n```")
        embed.set_footer(text=f"You have {ATLAS_TIMEOUT_SECONDS} seconds to answer.")
        if game.message:
            await game.message.edit(embed=embed, view=None)
        game.turn_task = asyncio.create_task(self.turn_timeout(game, player))

    async def turn_timeout(self, game: AtlasGame, player: Union[discord.User, discord.Member]):
        await asyncio.sleep(ATLAS_TIMEOUT_SECONDS)
        if game.is_active and game.get_current_player() == player:
            if isinstance(game.channel, discord.abc.Messageable):
                await game.channel.send(f"**Time's up!** {player.mention} has been **eliminated**.")
            else:
                logger.warning(f"Atlas game {game.game_id} in non-messageable channel. Cannot send timeout message.")
            game.eliminate_current_player()
            await self.handle_turn(game)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild: return
        game = self.active_games.get(message.channel.id)
        if not game or not game.is_active or message.author != game.get_current_player(): return

        if game.turn_task: game.turn_task.cancel()
        wrestler_name = message.content.strip()
        wrestler_lower = wrestler_name.lower()

        if wrestler_lower not in WRESTLER_NAMES_LOWER:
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
        if winner:
            embed = discord.Embed(
                title="`🏆 Game Over! 🏆`",
                description=f"**Congratulations {winner.mention}!** You are the **Slam Guru Atlas Champion!**",
                color=discord.Color.green())
            embed.set_footer(text=f"They have been awarded {REWARD_COINS} coins!")
            await AtlasDatabaseService.award_coins(winner.id, REWARD_COINS)
        else:
             embed = discord.Embed(title="`Game Over!`", description="The game has concluded.", color=discord.Color.dark_grey())
        
        if game.message:
            await game.message.edit(embed=embed, view=None)
        if game.channel:
            self.active_games.pop(game.channel.id, None)

    async def cancel_game(self, game: AtlasGame, reason: str):
        embed = discord.Embed(title="`❌ Game Canceled ❌`", description=reason, color=discord.Color.dark_red())
        if game.message: await game.message.edit(embed=embed, view=None)
        if game.channel:
            self.active_games.pop(game.channel.id, None)

    # --- New Commands ---

    @atlas_group.command(name="leave", description="Leave the current Atlas game.")
    async def leave(self, interaction: discord.Interaction):
        # Guild-only check - silently ignore DM usage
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
            await game.message.edit(embed=self.create_lobby_embed(game))

    @atlas_group.command(name="end", description="Force end the current game (Host Only).")
    async def end(self, interaction: discord.Interaction):
        # Guild-only check - silently ignore DM usage
        if not interaction.guild:
            return
        
        if not interaction.channel_id:
            return await interaction.response.send_message("This command cannot be used in this context.", ephemeral=True)

        game = self.active_games.get(interaction.channel_id)
        if not game:
            return await interaction.response.send_message("There is no active game in this channel.", ephemeral=True)
        if interaction.user != game.host:
            return await interaction.response.send_message("Only the **host** can end the game.", ephemeral=True)

        await self.cancel_game(game, f"Game forcefully ended by the host, **{interaction.user.mention}**.")
        await interaction.response.send_message("You have ended the game.", ephemeral=True)

    @atlas_group.command(name="status", description="Shows the status of the current game.")
    async def status(self, interaction: discord.Interaction):
        # Guild-only check - silently ignore DM usage
        if not interaction.guild:
            return
        
        if not interaction.channel_id:
            return await interaction.response.send_message("This command cannot be used in this context.", ephemeral=True)

        game = self.active_games.get(interaction.channel_id)
        if not game:
            return await interaction.response.send_message("There is no active game in this channel.", ephemeral=True)

        if not game.is_active:
            return await interaction.response.send_message("The game is currently in the lobby, waiting to start.", ephemeral=True)

        current_player = game.get_current_player()
        if not current_player:
            # This case is unlikely if the game is active, but it's a safe check.
            await interaction.response.send_message("Could not determine the current player.", ephemeral=True)
            return

        embed = discord.Embed(title="`📊 Atlas Game Status 📊`", color=discord.Color.blue())
        embed.add_field(name="**Current Letter**", value=f"**{game.current_letter.upper()}**" if game.current_letter else "N/A", inline=True)
        embed.add_field(name="**Current Turn**", value=current_player.mention, inline=True)
        
        players_list = "\n".join(f"• {p.display_name}" for p in game.players)
        embed.add_field(name=f"**Remaining Players ({len(game.players)})**", value=f"```\n{players_list}\n```", inline=False)
        embed.set_footer(text=f"Game ID: {game.game_id}")
        await interaction.response.send_message(embed=embed)

    @atlas_group.command(name="history", description="Shows the wrestlers used in the current game.")
    async def history(self, interaction: discord.Interaction):
        # Guild-only check - silently ignore DM usage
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
        
        # Check for atlas-related activity data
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
            name="__Rules__",
            value=(
                f"- You have **{ATLAS_TIMEOUT_SECONDS} seconds** to answer on your turn.\n"
                "- A wrestler's name can only be used **once** per game.\n"
                "- Your answer must be a valid wrestler from the bot's list."
            ),
            inline=False
        )
        embed.add_field(
            name="__Commands__",
            value=(
                "`/atlas` - Start a new game.\n"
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