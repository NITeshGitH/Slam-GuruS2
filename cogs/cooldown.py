import discord
from discord.ext import commands
from discord import app_commands
from datetime import datetime, timedelta
from config import claim_cooldowns, slots_cooldowns, users_collection
import logging

logger = logging.getLogger(__name__)

class Cooldown(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="cooldown", description="Check your command cooldowns")
    async def cooldown(self, interaction: discord.Interaction):
        user_id = str(interaction.user.id)
        
        # Check if the user exists in the database
        user_data = await users_collection.find_one({"user_id": user_id})

        if not user_data:
            await interaction.response.send_message("You don't have an account. Please use the `/reset` command to create one.", ephemeral=True)
            return

        current_time = datetime.now()
        
        embed = discord.Embed(
            title="`⏳` Your Cooldowns",
            color=discord.Color.blue()
        )
        
        # Check claim cooldown
        if user_id in claim_cooldowns:
            time_diff = current_time - claim_cooldowns[user_id]
            if time_diff < timedelta(hours=1):
                ready_time = int((claim_cooldowns[user_id] + timedelta(hours=1)).timestamp())
                embed.add_field(
                    name="**Claim Command**",
                    value=f"`🕒` <t:{ready_time}:R>",
                    inline=False
                )
            else:
                embed.add_field(
                    name="**Claim Command**",
                    value="`✅ Ready to use!`",
                    inline=False
                )
        else:
            embed.add_field(
                name="**Claim Command**",
                value="`✅ Ready to use!`",
                inline=False
            )
        
        # Check slots cooldown
        if user_id in slots_cooldowns:
            time_diff = current_time - slots_cooldowns[user_id]
            if time_diff < timedelta(minutes=30):
                ready_time = int((slots_cooldowns[user_id] + timedelta(minutes=30)).timestamp())
                embed.add_field(
                    name="**Slots Command**",
                    value=f"`🕒` <t:{ready_time}:R>",
                    inline=False
                )
            else:
                embed.add_field(
                    name="**Slots Command**",
                    value="`✅ Ready to use!`",
                    inline=False
                )
        else:
            embed.add_field(
                name="**Slots Command**",
                value="`✅ Ready to use!`",
                inline=False
            )
        
        await interaction.response.send_message(embed=embed)

async def setup(bot):
    await bot.add_cog(Cooldown(bot))
