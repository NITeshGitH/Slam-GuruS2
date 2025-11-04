import discord
from discord.ext import commands
from discord import app_commands

class PrivacyCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="privacy", description="Displays a summary of the bot's Privacy Policy.")
    async def privacy(self, interaction: discord.Interaction):
        github_policy_url = "https://github.com/NITSU-14/SLAM-GURU-Privacy-Policy/blob/main/Privacy_Policy.md"

        embed = discord.Embed(
            title="`🔒 Slam Guru - Privacy Policy 🔒`",
            description=f"This is a summary of our data practices. For the full, detailed policy, please visit our [Privacy Policy on GitHub]({github_policy_url}).",
            color=discord.Color.orange()
        )
        
        embed.add_field(
            name="🔒 __What Data We Collect__",
            value="• **Discord User ID:** To identify your unique game profile.\n"
                  "• **Game Data:** Your balance, cards, XP, cooldowns, and stats.\n"
                  "• We fetch your **Username/Avatar** for display but do not store it.",
            inline=False
        )
        
        embed.add_field(
            name="✅ __How We Use Your Data__",
            value="• To save your game progress and manage your inventory.\n"
                  "• To display your profile and rank on leaderboards.\n"
                  "• To fix bugs and provide technical support.",
            inline=False
        )
        
        embed.add_field(
            name="🗑️ __Data Retention & Deletion__",
            value=f"Your data is stored while you use the bot. You can request a full data deletion at any time by contacting us in our support server.",
            inline=False
        )

        embed.add_field(
            name="🤝 __Data Sharing__",
            value="We **do not** sell or share your data with any third parties.",
            inline=False
        )

        embed.set_footer(text="Last Updated: September 7, 2025")

        await interaction.response.send_message(embed=embed, ephemeral=False)

async def setup(bot: commands.Bot):
    await bot.add_cog(PrivacyCog(bot))