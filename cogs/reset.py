import discord
from discord.ext import commands
from discord import app_commands
from config import users_collection
import logging

logger = logging.getLogger(__name__)

class Reset(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="reset", description="Reset your user data in the database")
    async def reset(self, interaction: discord.Interaction):
        user_id = str(interaction.user.id)

        # Check if the user already exists in the database
        user_data = await users_collection.find_one({"user_id": user_id})

        if user_data:
            await interaction.response.send_message("You already have an account. You cannot use the `/reset` command again.", ephemeral=True)
            return

        # Create a new user document with the specified schema
        new_user_data = {
            "user_id": user_id,
            "balance": 0,
            "xp_star": 0,
            "battles_won": 0,
            "battles_lost": 0,
            "streak": 0,
            "total_cards": 0,
            "selected_cards": [],
            "cards": []
        }

        # Insert the new user document into the database
        await users_collection.insert_one(new_user_data)

        await interaction.response.send_message("Your account has been created successfully!", ephemeral=True)

async def setup(bot):
    await bot.add_cog(Reset(bot))
