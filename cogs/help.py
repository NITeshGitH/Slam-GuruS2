import discord
from discord.ext import commands
from discord import app_commands
from typing import Optional
from config import users_collection, check_rate_limit
import logging
import traceback
import asyncio
from functools import wraps

# Set up logging with proper format
logger = logging.getLogger(__name__)

# Constants
COMMAND_COOLDOWN = 3  # seconds between help command uses

# Command information dictionary
COMMAND_DETAILS = {
    "claim": {
        "description": "Claim a random WWE superstar card",
        "usage": "/claim",
        "cooldown": "1 hour",
        "example": "/claim",
        "notes": "• Each card has random stats and prices\n• Cards can be collected and used in battles"
    },
    "balance": {
        "description": "Check your or another user's balance",
        "usage": "/balance [user]",
        "example": "/balance @user",
        "notes": "• Shows current coin balance\n• Can check other users' balances"
    },
    "slots": {
        "description": "Play the slots machine to win coins",
        "usage": "/slots <bet>",
        "cooldown": "30 minutes",
        "example": "/slots 3000",
        "notes": "• Bet range: 1-3,000 coins\n• Different symbols have different multipliers\n• Match 3 symbols for full multiplier\n• Match 2 symbols for half multiplier"
    },
    "leaderboard balance": {
        "description": "Show the balance leaderboard",
        "usage": "/leaderboard balance",
        "example": "/leaderboard balance",
        "notes": "• Shows top 10 richest players\n• Shows your rank if not in top 10"
    },
    "cooldown": {
        "description": "Check your command cooldowns",
        "usage": "/cooldown",
        "example": "/cooldown",
        "notes": "• Shows remaining time for claim command\n• Shows remaining time for slots command"
    },
    "stars": {
        "description": "Show your card collection",
        "usage": "/stars",
        "example": "/stars",
        "notes": "• Shows all your collected cards\n• Sorted by power\n• Shows buying and selling prices"
    },
    "buy": {
        "description": "Buy a WWE superstar card",
        "usage": "/buy <player_name>",
        "example": "/buy John Cena",
        "notes": "• Must have enough coins\n• Shows card stats before purchase\n• Supports multiple cards of same wrestler"
    },
    "sell": {
        "description": "Sell a WWE superstar card",
        "usage": "/sell <player_name>",
        "example": "/sell Roman Reigns",
        "notes": "• Sells card for predetermined price\n• Cannot be undone\n• Supports multiple cards of same wrestler"
    },
    "select": {
        "description": "Select up to 3 cards for battles",
        "usage": "/select",
        "example": "/select",
        "notes": "• Card will be used in battles\n• Can select from multiple cards of same wrestler\n• Shows card stats before selection"
    },
    "battle": {
        "description": "Challenge another user to a battle",
        "usage": "/battle [opponent]",
        "example": "/battle @user",
        "notes": "• Can challenge specific user or create open challenge\n• Uses selected cards\n• Winner determined by total attributes"
    },
    "train": {
        "description": "Train a card to learn new moves",
        "usage": "/train <player_name>",
        "example": "/train John Cena",
        "notes": "• Cards can learn moves at levels 30, 45, 60, 80, and 100\n• Each wrestler has unique signature moves\n• Moves cost 50,000 coins to learn"
    },
    "team": {
        "description": "View your or another user's team",
        "usage": "/team [user]",
        "example": "/team @user",
        "notes": "• Shows selected cards in your team\n• Displays card stats and move count\n• Shows team average overall rating"
    },
    "reset": {
        "description": "Create a new account (new users only)",
        "usage": "/reset",
        "example": "/reset",
        "notes": "• Can only be used once\n• Initializes your account with 0 balance"
    }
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
class HelpDatabaseService:
    @staticmethod
    @with_database_retry()
    async def get_user_data(user_id):
        """Get user data with retry mechanism"""
        return await users_collection.find_one({"user_id": user_id})

class Help(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        # Command categories for organization
        self.categories = {
            "Card Management": ["claim", "stars", "buy", "sell", "select", "train"],
            "Economy": ["balance", "slots", "leaderboard balance"],
            "Battle": ["battle", "team"],
            "Utility": ["cooldown", "help", "reset"]
        }

    @app_commands.command(name="help", description="Get help with bot commands")
    @app_commands.describe(command="Specific command to get help for")
    async def help(self, interaction: discord.Interaction, command: Optional[str] = None):
        try:
            user_id = str(interaction.user.id)
            
            # Check rate limit
            if not await check_rate_limit(user_id, "help", 1, COMMAND_COOLDOWN):
                await interaction.response.send_message(
                    f"Please wait before using this command again.",
                    ephemeral=True
                )
                logger.warning(f"Rate limit hit for user {user_id} on help command")
                return
                
            # Check if the user exists in the database
            user_data = await HelpDatabaseService.get_user_data(user_id)

            if not user_data and command != "reset":
                await interaction.response.send_message(
                    "You don't have an account. Please use the `/reset` command to create one.",
                    ephemeral=True
                )
                logger.info(f"User {user_id} attempted to use help without an account")
                return
        
            if command:
                # Show detailed help for specific command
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
                    title=f"Command Help: {command}",
                    description=details["description"],
                    color=discord.Color.blue()
                )
                
                embed.add_field(name="Usage", value=f"`{details['usage']}`", inline=False)
                if "cooldown" in details:
                    embed.add_field(name="Cooldown", value=details["cooldown"], inline=False)
                embed.add_field(name="Example", value=f"`{details['example']}`", inline=False)
                embed.add_field(name="Notes", value=details["notes"], inline=False)
                
                logger.info(f"User {user_id} viewed help for command: {command}")
                
            else:
                # Show all commands
                embed = discord.Embed(
                    title="WWE Card Game Bot Commands",
                    description="Use `/help <command>` for detailed information about a specific command.",
                    color=discord.Color.blue()
                )
                
                # Add commands by category
                for category, cmd_list in self.categories.items():
                    command_list = []
                    for cmd in cmd_list:
                        details = COMMAND_DETAILS.get(cmd, {})
                        if details:
                            command_list.append(f"`/{cmd}` - {details.get('description', 'No description')}")
                    
                    if command_list:
                        embed.add_field(
                            name=f"📌 {category}",
                            value="\n".join(command_list),
                            inline=False
                        )
                
                # Add footer with tip
                embed.set_footer(text="Tip: Use /help <command> to see detailed usage information")
                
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