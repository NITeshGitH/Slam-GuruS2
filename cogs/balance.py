from discord import app_commands
import discord
from discord.ext import commands
from config import users_collection

class Balance(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="balance", description="Check your or another user's balance")
    async def balance(self, interaction: discord.Interaction, user: discord.User = None):
        target_user = user or interaction.user
        
        # Get user data from database
        user_data = await users_collection.find_one({"user_id": str(target_user.id)})

        if not user_data:
            await interaction.response.send_message("You don't have an account. Please use the `/reset` command to create one.", ephemeral=True)
            return
        
        # Create embed
        embed = discord.Embed(
            title=f"{target_user.display_name}'s Purse",
            color=discord.Color.gold()
        )
        
        # Get balance and xp stars with proper formatting
        balance = user_data.get('balance', 0)
        xp_stars = user_data.get('xp_star', 0)
        
        # Add balance field with coin emoji
        embed.add_field(
            name="Balance",
            value=f"**{balance:,}** <:wcoin:1345744175068352543>",
            inline=True
        )
        
        # Add XP stars field with star emoji
        embed.add_field(
            name="XP Stars",
            value=f"**{xp_stars:,}** <:xpstar:1345629215088836669>",
            inline=True
        )
        
        await interaction.response.send_message(embed=embed)

async def setup(bot):
    await bot.add_cog(Balance(bot)) 