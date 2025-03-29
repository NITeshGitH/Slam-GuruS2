import discord
from discord.ext import commands
from discord import app_commands
from config import users_collection
import logging

logger = logging.getLogger(__name__)

class Team(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="team", description="Show your selected team of WWE superstar cards")
    async def team(self, interaction: discord.Interaction):
        user_id = str(interaction.user.id)

        # Check if the user exists in the database
        user_data = await users_collection.find_one({"user_id": user_id})

        if not user_data:
            await interaction.response.send_message("You don't have an account. Please use the `/reset` command to create one.", ephemeral=True)
            return

        # Get the selected cards
        selected_cards = user_data.get("selected_cards", None)

        # Create an embed to show the selected team
        embed = discord.Embed(
            title=f"{interaction.user.name}'s Team",
            color=discord.Color.blue()
        )

        if not selected_cards:
            embed.description = "No cards selected."
        else:
            # Sort the selected cards by OVR in descending order
            sorted_cards = sorted(selected_cards, key=lambda x: x['ovr'], reverse=True)

            # If there are selected cards, display their details
            for card in sorted_cards:
                embed.add_field(
                    name=card['player_name'],
                    value=f"OVR: {card['ovr']} | Type: {card['card_type']}",
                    inline=False
                )

        await interaction.response.send_message(embed=embed)

async def setup(bot):
    await bot.add_cog(Team(bot))
