import discord
from discord.ext import commands
from discord import app_commands
from typing import Optional, List
from db import db
from config import check_rate_limit
import logging
import traceback
import asyncio
from functools import wraps
from utilss.checks import check_maintenance
from cogs.packs import PACK_COST_XP, CARDS_IN_PACK
from cogs.daily import WEEKLY_REWARD_OVR, MONTHLY_REWARD_OVR

logger = logging.getLogger(__name__)

# Constants
COMMAND_COOLDOWN = 3

COMMAND_DETAILS = {
    "atlas start": {
        "description": "Starts a game of wrestler Atlas with configurable settings.",
        "usage": "/atlas start [min_players] [difficulty]",
        "example": "/atlas start min_players:2 difficulty:hard",
        "notes": "• A word game where players name wrestlers based on the last letter.\n• min_players: 2-10 (default: 2)\n• difficulty: easy (30s), normal (20s), hard (10s decreasing)\n• See `/atlas help` for full rules."
    },
    "atlas time": {
        "description": "Check remaining lobby time before abandonment.",
        "usage": "/atlas time",
        "example": "/atlas time",
        "notes": "• Works only during the lobby phase.\n• Shows how much time until the game is canceled."
    },
    "atlas leave": {
        "description": "Leaves the current Atlas game.",
        "usage": "/atlas leave",
        "example": "/atlas leave",
        "notes": "• If you are the host and leave during the lobby, the game is canceled."
    },
    "atlas end": {
        "description": "Force end the current game (Host Only)",
        "usage": "/atlas end",
        "example": "/atlas end",
        "notes": "• Only the person who started the game can use this command."
    },
    "atlas status": {
        "description": "Shows the status of the current Atlas game.",
        "usage": "/atlas status",
        "example": "/atlas status",
        "notes": "• Shows the current letter and whose turn it is."
    },
    "atlas history": {
        "description": "Shows wrestlers used in the current Atlas game.",
        "usage": "/atlas history",
        "example": "/atlas history",
        "notes": "• Lists all wrestlers that have been correctly named so far in the active game."
    },
    "atlas stats": {
        "description": "Shows a user's Atlas game statistics",
        "usage": "/atlas stats [user]",
        "example": "/atlas stats user:@username",
        "notes": "• Shows a user's total games played, wins, and win rate for Atlas."
    },
    "atlas help": {
        "description": "Explains the rules of the Atlas game.",
        "usage": "/atlas help",
        "example": "/atlas help",
        "notes": "• Provides a full breakdown of rules and commands for the Atlas game."
    },
    "claim": {
        "description": "Claims a random WWE superstar card.",
        "usage": "/claim",
        "cooldown": "1 hour",
        "example": "/claim",
        "notes": "• Each card has random stats and prices\n• Cards can be collected and used in battles"
    },
    "daily": {
        "description": "Claims your daily rewards and maintains your streak.",
        "usage": "/daily",
        "cooldown": "24 hours",
        "example": "/daily",
        "notes": "• Rewards: 5,000 coins & 10 XP stars.\n• Maintains daily streak if claimed within 48 hours.\n• Get an 82-84 OVR card every 7-day streak!\n• Cards from streak bonus start at level 100."
    },
    "weekly": {
        "description": "Claims your free weekly superstar card.",
        "usage": "/weekly",
        "cooldown": "7 days",
        "example": "/weekly",
        "notes": f"• Rewards a guaranteed {WEEKLY_REWARD_OVR} OVR card."
    },
    "monthly": {
        "description": "Claims your free monthly superstar card.",
        "usage": "/monthly",
        "cooldown": "30 days",
        "example": "/monthly",
        "notes": f"• Rewards a guaranteed {MONTHLY_REWARD_OVR} OVR card."
    },
    "balance": {
        "description": "Check your or another user's coin and XP Star balance.",
        "usage": "/balance [user]",
        "example": "/balance @user",
        "notes": "• Shows current coin balance\n• Can check other users' balances"
    },
    "profile": {
        "description": "Views your or another user's profile.",
        "usage": "/profile [user]",
        "example": "/profile @user",
        "notes": "• Shows team OVR, value, and key player statistics like win streak, trophies, and global rank.\n• A great way to see a snapshot of a player's career."
    },
    "slots": {
        "description": "Play the slots machine to win coins",
        "usage": "/slots <bet>",
        "cooldown": "30 minutes",
        "example": "/slots 3000",
        "notes": "• Bet range: 1-3,000 coins\n• Different symbols have different multipliers\n• Match 3 symbols for full multiplier\n• Match 2 symbols for half multiplier"
    },
    "spin": {
        "description": "Spins the wheel for random rewards.",
        "usage": "/spin",
        "cooldown": "1 hour",
        "example": "/spin",
        "notes": "• Win XP stars and coins\n• Different colors give different rewards\n• Rare colors provide bigger rewards"
    },
    "leaderboard balance": {
        "description": "Show the balance leaderboard",
        "usage": "/leaderboard balance",
        "example": "/leaderboard balance",
        "notes": "• Shows top 10 richest players\n• Shows your rank if not in top 10"
    },
    "leaderboard streak": {
        "description": "Show the battle streak leaderboard",
        "usage": "/leaderboard streak",
        "example": "/leaderboard streak",
        "notes": "• Shows top 10 players with the longest win streaks\n• Shows your rank if not in top 10"
    },
    "leaderboard team": {
        "description": "Show the team value leaderboard",
        "usage": "/leaderboard team",
        "example": "/leaderboard team",
        "notes": "• Ranks players by the total value of their selected team.\n• Shows your rank if not in top 10."
    },
    "leaderboard atlas": {
        "description": "Show the Atlas wins leaderboard",
        "usage": "/leaderboard atlas",
        "example": "/leaderboard atlas",
        "notes": "• Ranks players by the total number of Atlas games won.\n• Shows your rank if not in top 10."
    },
    "leaderboard trophies": {
        "description": "Show the Ring Match trophy leaderboard.",
        "usage": "/leaderboard trophies",
        "example": "/leaderboard trophies",
        "notes": "• Ranks players by their total trophies from the `/ring` mode.\n• Shows your rank if not in top 10."
    },
    "leaderboard trivia": {
        "description": "Show the trivia leaderboard.",
        "usage": "/leaderboard trivia",
        "example": "/leaderboard trivia",
        "notes": "• Ranks players by their total correct trivia answers.\n• Shows your rank if not in top 10."
    },
    "leaderboard-vote": {
        "description": "View the top voters leaderboard.",
        "usage": "/leaderboard-vote",
        "example": "/leaderboard-vote",
        "notes": "• Ranks players by their current vote streak.\n• Shows your rank if not in top 10."
    },
    "cooldowns": {
        "description": "Checks your command cooldowns.",
        "usage": "/cooldowns",
        "example": "/cooldowns",
        "notes": "• Shows remaining time for all commands with a cooldown, including daily, weekly, monthly, claim, spin, slots, ring, and vote."
    },
    "stars": {
        "description": "Shows your card collection.",
        "usage": "/stars",
        "example": "/stars",
        "notes": "• Shows all your collected cards, sorted by OVR.\n• Displays card ID, name, type, style, OVR, value, sale price, and level."
    },
    "buy": {
        "description": "Buy a WWE superstar card",
        "usage": "/buy <player>",
        "example": "/buy John Cena",
        "notes": "• Must have enough coins\n• Shows card stats before purchase\n• If multiple matches are found, you'll be prompted to use a more specific name."
    },
    "sell": {
        "description": "Sells one of your superstar cards.",
        "usage": "/sell <player>",
        "example": "/sell Roman Reigns",
        "notes": "• Sells card for predetermined price\n• Cannot be undone\n• Supports multiple cards of same wrestler"
    },
    "multisell": {
        "description": "Sell multiple cards at once",
        "usage": "/multisell start_id: end_id:",
        "example": "/multisell start_id:5 end_id:10",
        "notes": "• Sell a range of cards by ID\n• Quickly liquidate parts of your collection\n• Helps manage large collections"
    },
    "select": {
        "description": "Select up to 3 cards for battles",
        "usage": "/select",
        "example": "/select",
        "notes": "• Card will be used in battles\n• Can select from multiple cards of same wrestler\n• Shows card stats before selection"
    },
    "battle": {
        "description": "Challenges another player or creates an open challenge.",
        "usage": "/battle [user]",
        "example": "/battle @username",
        "notes": "• Challenge a player to a strategic 1v1 match.\n• Uses the momentum-based battle system. See `/battle-guide`."
    },
    "ring": {
        "description": "Challenge a random opponent in a solo ring match to earn trophies.",
        "usage": "/ring",
        "cooldown": "10 minutes",
        "example": "/ring",
        "notes": "• A solo PvE mode to climb the league ladder.\n• You can play up to 6 matches per day.\n• No coin rewards, only trophies."
    },
    "battle-stats": {
        "description": "Views your battle statistics.",
        "usage": "/battle-stats",
        "example": "/battle-stats",
        "notes": "• Shows your PvP wins, losses, win rate, and current streak."
    },
    "battle-guide": {
        "description": "Learn about the momentum-based battle system.",
        "usage": "/battle-guide",
        "example": "/battle-guide",
        "notes": "• Explains approaches, momentum, strategies, and finishers."
    },
    "train": {
        "description": "Trains a card to learn new moves.",
        "usage": "/train <player>",
        "example": "/train John Cena",
        "notes": "• Cards can learn up to 5 moves in their available slots.\n• Each wrestler has unique signature moves at different levels.\n• Moves cost coins to learn."
    },
    "team": {
        "description": "View your or another user's team",
        "usage": "/team [user]",
        "example": "/team @user",
        "notes": "• Shows selected cards in your team\n• Displays card stats and move count\n• Shows team average overall rating"
    },
    "reset": {
        "description": "Creates a new account (new users only).",
        "usage": "/reset",
        "example": "/reset",
        "notes": "• Can only be used once\n• Initializes your account with 0 balance"
    },
    "pack": {
        "description": "Buy a standard card pack",
        "usage": "/pack",
        "example": "/pack",
        "notes": f"• Costs {PACK_COST_XP} XP Stars\n• Contains {CARDS_IN_PACK} random cards"
    },
    "help": {
        "description": "Gets help with bot commands.",
        "usage": "/help [command]",
        "example": "/help daily",
        "notes": "• Shows command list by category\n• Get detailed help on specific commands\n• Learn about cooldowns and usage"
    },
    "news": {
        "description": "Check your or another user's last 10 claim activities",
        "usage": "/news [user]",
        "example": "/news @username",
        "notes": "• Shows a history of recent claims, sells, and pack openings.\n• Leave user blank to check your own."
    },
    "results": {
        "description": "Check the results of your or another user's last 5 battles",
        "usage": "/results [user]",
        "example": "/results @username",
        "notes": "• Displays recent battle outcomes.\n• Leave user blank to check your own."
    },
    "ping": {
        "description": "Checks the bot's connection performance.",
        "usage": "/ping",
        "example": "/ping",
        "notes": "• Shows the bot's latency to Discord's servers."
    },
    "privacy": {
        "description": "Displays the bot's Privacy Policy",
        "usage": "/privacy",
        "example": "/privacy",
        "notes": "• Provides a summary of how your data is used."
    },
    "trivia": {
        "description": "Starts a wrestling trivia question for coins.",
        "usage": "/trivia",
        "example": "/trivia",
        "notes": "• The first person to answer correctly wins coins.\n• There is a cooldown per user and per channel."
    },
    "lfam": {
        "description": "Looking For A Match - Ping the configured role to find players.",
        "usage": "/lfam",
        "cooldown": "5 minutes",
        "example": "/lfam",
        "notes": "• Notifies all members with the LFAM role that you're ready to start a match.\n• Aliases: /lookingforamatch, /lfm\n• Only works in server text channels."
    },
    "setlfamrole": {
        "description": "[ADMIN] Configure which role gets pinged when someone uses /lfam.",
        "usage": "/setlfamrole @Role",
        "example": "/setlfamrole @Ready to Wrestle",
        "notes": "• Requires Manage Server permission.\n• Alias: /setlfm\n• Stores configuration in the database per server."
    },
    "getlfamrole": {
        "description": "Check which role is currently configured for LFAM.",
        "usage": "/getlfamrole",
        "example": "/getlfamrole",
        "notes": "• Shows the current LFAM role and its details.\n• Aliases: /lfamrole, /checklfamrole\n• Automatically detects and cleans up deleted roles."
    },
    "removelfamrole": {
        "description": "[ADMIN] Remove the LFAM role configuration from the server.",
        "usage": "/removelfamrole",
        "example": "/removelfamrole",
        "notes": "• Requires Manage Server permission.\n• Aliases: /clearlfamrole, /deletelfamrole\n• Clears the role configuration from the database."
    }
}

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
class HelpDatabaseService:
    @staticmethod
    @with_database_retry()
    async def get_user_data(user_id): # type: ignore
        """Get user data with retry mechanism"""
        return await db.users.find_one({"user_id": user_id})

class Help(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.categories = {
            "💰 Economy": ["balance", "claim", "daily", "weekly", "monthly", "sell", "buy", "multisell", "pack"],
            "🎮 Cards": ["stars", "select", "train"],
            "⚔️ Battle": ["ring", "battle", "team", "battle-stats", "battle-guide"],
            "👤 Profile": ["profile", "cooldowns", "reset", "news", "results"],
            "🎖 Rankings": ["leaderboard balance", "leaderboard streak", "leaderboard team", "leaderboard atlas", "leaderboard trophies", "leaderboard trivia", "leaderboard-vote"],
            "🎲 Games": ["atlas start", "atlas time", "atlas leave", "atlas end", "atlas status", "atlas history", "atlas stats", "atlas help", "trivia", "slots", "spin"],
            "🔔 Match Finding": ["lfam", "setlfamrole", "getlfamrole", "removelfamrole"],
            "❓ General": ["help", "ping", "privacy"]
        }
        
    async def command_autocomplete(self, interaction: discord.Interaction, current: str) -> List[app_commands.Choice[str]]:
        """Autocompletes the command argument for the help command."""
        commands = list(COMMAND_DETAILS.keys())
        choices = [
            app_commands.Choice(name=cmd, value=cmd)
            for cmd in commands if current.lower() in cmd.lower()
        ]
        # Discord's limit for choices is 25
        return choices[:25]
        
    @app_commands.command(name="help", description="Shows a list of all commands or get detailed help for a specific command.")
    @check_maintenance()
    @app_commands.describe(command="Specific command to get help for")
    @app_commands.autocomplete(command=command_autocomplete)
    async def help(self, interaction: discord.Interaction, command: Optional[str] = None):
        try:
            user_id = str(interaction.user.id)
            
            if not await check_rate_limit(user_id, "help", 1, COMMAND_COOLDOWN):
                await interaction.response.send_message(
                    f"Please wait before using this command again.",
                    ephemeral=True
                )
                logger.warning(f"Rate limit hit for user {user_id} on help command")
                return
                
            user_data = await HelpDatabaseService.get_user_data(user_id)

            if not user_data and command != "reset":
                await interaction.response.send_message(
                    "You don't have an account. Please use the `/reset` command to create one.",
                    ephemeral=True
                )
                logger.info(f"User {user_id} attempted to use help without an account")
                return
        
            if command:
                command = command.lower()
                if command not in COMMAND_DETAILS:
                    await interaction.response.send_message(
                        f"Command '{command}' not found. Use `/help` to see all available commands.",
                        ephemeral=True
                    )
                    logger.info(f"User {user_id} requested help for non-existent command: {command}")
                    return
                
                details = COMMAND_DETAILS[command]
                embed = discord.Embed(
                    title=f"`❓ Command: /{command} ❓`",
                    description=details["description"],
                    color=discord.Color.orange()
                )
                
                embed.add_field(name="__Usage__", value=f"`{details['usage']}`", inline=False)
                if "cooldown" in details:
                    embed.add_field(name="__Cooldown__", value=details["cooldown"], inline=False)
                embed.add_field(name="__Example__", value=f"`{details['example']}`", inline=False)
                embed.add_field(name="__Notes__", value=details["notes"], inline=False)
                
                logger.info(f"User {user_id} viewed help for command: {command}")
                
            else:
                embed = discord.Embed(
                    title="`❓ Slam Guru Help Menu ❓`",
                    description="Here is the list of all available commands, sorted by category.\nFor more info, use `/help [command]` \nNeed more help? Come join our [guild](https://discord.gg/x7aBB57726).",
                    color=discord.Color.orange()
                )
                
                for category, cmd_list in self.categories.items():
                    try:
                        emoji, title_text = category.split(' ', 1)
                        formatted_name = f"{emoji} __{title_text}__"
                    except ValueError:
                        formatted_name = f"__{category}__"

                    if cmd_list:
                        command_text = " ".join([f"`/{cmd}`" for cmd in cmd_list])
                        embed.add_field(
                            name=formatted_name,
                            value=command_text,
                            inline=False
                        )
                
                logger.info(f"User {user_id} viewed general help menu")
            
            await interaction.response.send_message(embed=embed)
            
        except Exception as e:
            logger.error(f"Error in help command: {e}")
            logger.error(traceback.format_exc())
            await interaction.response.send_message(
                "An error occurred while showing the help menu. Please try again.",
                ephemeral=True
            )

async def setup(bot):
    await bot.add_cog(Help(bot))
    logger.info("Help cog loaded successfully")