import discord
from discord.ext import commands
from discord import app_commands
from db import db
from typing import Optional
import logging

logger = logging.getLogger(__name__)

class Audits(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    results_group = app_commands.Group(name="results", description="Check the results of your recent activities.")

    @app_commands.command(name="news", description="Check the last 10 claim, sell, and pack opening activities for a user.")
    @app_commands.describe(user="Optional: The user whose claim activities you want to view (defaults to yourself)")
    async def news(self, interaction: discord.Interaction, user: Optional[discord.User] = None):
        """Displays the user's last 10 claim-related activities."""
        target_user = user or interaction.user
        user_id = str(target_user.id) # type: ignore
        user_data = await db.users.find_one({"user_id": user_id})

        claim_history = user_data.get("claim_history", []) if isinstance(user_data, dict) else []

        if not claim_history:
            message = "You have no claim history to show."
            if user:
                message = f"{target_user.display_name} has no claim history to show."
            await interaction.response.send_message(message, ephemeral=False)
            return

        embed = discord.Embed(
            title=f"`📜 {target_user.display_name}'s Claim News`",
            color=discord.Color.blue()
        )

        # Create clean list format like the image
        history_lines = []
        
        # The list is stored oldest to newest, so we reverse it for display
        for entry in reversed(claim_history[-10:]):
            timestamp = entry.get("timestamp")
            details = entry.get("details", "No details available.")
            
            # Format timestamp using Discord's relative time format
            if timestamp:
                # Convert to naive datetime if timezone-aware for consistent timestamp calculation
                if timestamp.tzinfo is not None:
                    timestamp = timestamp.replace(tzinfo=None)
                time_str = f"<t:{int(timestamp.timestamp())}:R>"
            else:
                time_str = "Unknown time"
            
            # Parse the activity type and format it nicely
            if "Claimed card:" in details or "Auto-claimed" in details:
                # Extract card name
                if ":" in details:
                    card_name = details.split(":", 1)[1].strip()
                elif "'" in details:
                    card_name = details.split("'")[1]
                else:
                    card_name = details
                history_lines.append(f"▲ Claimed **{card_name}** {time_str}")
            elif "Sold" in details and ("card drop" in details or "streak bonus card" in details or "Auto-sold" in details):
                # Extract card name, removing the "for X coins" part
                if "'" in details:
                    card_name = details.split("'")[1]
                else:
                    card_name = details.split("Sold ")[-1].split(" for")[0]
                history_lines.append(f"▼ Sold **{card_name}** {time_str}")
            elif "Replaced" in details and "with" in details:
                # Extract both card names
                parts = details.replace("Replaced '", "").split("' with '")
                old_card = parts[0]
                new_card = parts[1].replace("'", "")
                history_lines.append(f"↻ Replaced **{old_card}** with **{new_card}** {time_str}")
            elif "daily reward" in details.lower():
                history_lines.append(f"★ Claimed daily reward {time_str}")
            else:
                history_lines.append(f"• {details} {time_str}")
        
        embed.description = "\n".join(history_lines)
        await interaction.response.send_message(embed=embed, ephemeral=False)

    @results_group.command(name="battle", description="Check the outcome of your last 5 PvP battles.")
    @app_commands.describe(user="Optional: The user whose battle results you want to view (defaults to yourself)")
    async def battle_results(self, interaction: discord.Interaction, user: Optional[discord.User] = None):
        """Displays the results of the user's last 5 battles."""
        target_user = user or interaction.user
        user_id = str(target_user.id) # type: ignore
        user_data = await db.users.find_one({"user_id": user_id})

        battle_history = user_data.get("battle_history", []) if isinstance(user_data, dict) else []

        if not battle_history:
            message = "You have no battle history to show."
            if user:
                message = f"{target_user.display_name} has no battle history to show."
            await interaction.response.send_message(message, ephemeral=True)
            return

        embed = discord.Embed(
            title=f"`⚔️ {target_user.display_name}'s Battle Results`",
            color=discord.Color.orange()
        )

        history_lines = []
        
        for entry in reversed(battle_history[-5:]):
            timestamp = entry.get("timestamp")
            opponent = entry.get("opponent", "Unknown Opponent")
            result = entry.get("result", "Unknown")

            result_icon = "✓" if result.lower() == "win" else "✗"
            result_text = "Won" if result.lower() == "win" else "Lost"
            
            if timestamp:
                # Convert to naive datetime if timezone-aware for consistent timestamp calculation
                if timestamp.tzinfo is not None:
                    timestamp = timestamp.replace(tzinfo=None)
                time_str = f"<t:{int(timestamp.timestamp())}:R>"
            else:
                time_str = "Unknown time"
            
            history_lines.append(f"{result_icon} {result_text} vs {opponent} {time_str}")
        
        embed.description = "\n".join(history_lines)
        await interaction.response.send_message(embed=embed, ephemeral=False)

    @results_group.command(name="ring", description="Check the outcome of your last 10 PvE ring matches.")
    @app_commands.describe(user="Optional: The user whose ring match results you want to view (defaults to yourself)")
    async def ring_results(self, interaction: discord.Interaction, user: Optional[discord.User] = None):
        """Displays the results of the user's last 10 ring matches."""
        target_user = user or interaction.user
        user_id = str(target_user.id)
        user_data = await db.users.find_one({"user_id": user_id})

        ring_history = user_data.get("ring_history", []) if isinstance(user_data, dict) else []

        if not ring_history:
            message = "You have no ring match history to show."
            if user:
                message = f"{target_user.display_name} has no ring match history to show."
            await interaction.response.send_message(message, ephemeral=True)
            return

        embed = discord.Embed(
            title=f"`🥊 {target_user.display_name}'s Ring Match Results`",
            color=discord.Color.dark_orange()
        )

        history_lines = []
        
        for entry in reversed(ring_history[-10:]):
            timestamp = entry.get("timestamp")
            opponent = entry.get("opponent_name", "Unknown Opponent")
            result = entry.get("result", "Unknown")
            trophy_change = entry.get("trophy_change", 0)

            result_icon = "✓" if result.lower() == "win" else "✗"
            result_text = "Won" if result.lower() == "win" else "Lost"
            trophy_text = f"(+{trophy_change} `🏆`)" if trophy_change > 0 else f"({trophy_change} `🏆`)"
            
            if timestamp:
                if timestamp.tzinfo is not None:
                    timestamp = timestamp.replace(tzinfo=None)
                time_str = f"<t:{int(timestamp.timestamp())}:R>"
            else:
                time_str = "Unknown time"
            
            history_lines.append(f"{result_icon} {result_text} vs. {opponent} {trophy_text} {time_str}")
        
        embed.description = "\n".join(history_lines)
        await interaction.response.send_message(embed=embed, ephemeral=False)

async def setup(bot: commands.Bot):
    await bot.add_cog(Audits(bot))
    logger.info("Audits cog loaded successfully")