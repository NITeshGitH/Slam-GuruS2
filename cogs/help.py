import discord
from discord.ext import commands
from discord import app_commands
from typing import Optional
from config import users_collection
import logging

logger = logging.getLogger(__name__)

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
    "lb": {
        "description": "Show the balance leaderboard",
        "usage": "/lb",
        "example": "/lb",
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
    }
}

class Help(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
    @app_commands.command(name="help", description="Get help with bot commands")
    @app_commands.describe(command="Specific command to get help for")
    async def help(self, interaction: discord.Interaction, command: Optional[str] = None):
        try:
            user_id = str(interaction.user.id)
            # Check if the user exists in the database
            user_data = await users_collection.find_one({"user_id": user_id})

            if not user_data:
                await interaction.response.send_message("You don't have an account. Please use the `/reset` command to create one.", ephemeral=True)
                return
        
            if command:
                # Show detailed help for specific command
                command = command.lower()
                if command not in COMMAND_DETAILS:
                    await interaction.response.send_message(
                        f"Command '{command}' not found. Use `/help` to see all available commands.",
                        ephemeral=True
                    )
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
                
            else:
                # Show all commands
                embed = discord.Embed(
                    title="WWE Card Game Bot Commands",
                    description="Use `/help <command>` for detailed information about a specific command.",
                    color=discord.Color.blue()
                )
                
                # Group commands by category
                categories = {
                    "Card Management": ["claim", "stars", "buy", "sell", "select"],
                    "Economy": ["balance", "slots", "lb"],
                    "Battle": ["battle"],
                    "Utility": ["cooldown", "help"]
                }
                
                for category, commands in categories.items():
                    command_list = []
                    for cmd in commands:
                        details = COMMAND_DETAILS.get(cmd, {})
                        command_list.append(f"`/{cmd}` - {details.get('description', 'No description')}")
                    
                    embed.add_field(
                        name=f"📌 {category}",
                        value="\n".join(command_list),
                        inline=False
                    )
            
            await interaction.response.send_message(embed=embed)
        except Exception as e:
            logger.error(f"Error in help command: {e}")
            await interaction.response.send_message("An error occurred while showing the help menu. Please try again.", ephemeral=True)

async def setup(bot):
    await bot.add_cog(Help(bot)) 