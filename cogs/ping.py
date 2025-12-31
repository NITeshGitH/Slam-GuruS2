import discord
from discord.ext import commands
from discord import app_commands
from datetime import datetime
import logging
import time
import psutil
import os
from db import db

logger = logging.getLogger(__name__)

# Function to get appropriate color based on latency
def get_ping_color(latency):
    if latency < 50:
        return discord.Color.from_rgb(75, 181, 67)  # Green
    elif latency < 100:
        return discord.Color.from_rgb(107, 203, 119)  # Light green
    elif latency < 200:
        return discord.Color.from_rgb(255, 204, 0)  # Yellow
    elif latency < 400:
        return discord.Color.from_rgb(255, 149, 0)  # Orange
    else:
        return discord.Color.from_rgb(255, 74, 74)  # Red

class Ping(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.start_time = datetime.now()

    def get_uptime(self) -> str:
        """Calculates the bot's uptime and returns a formatted string."""
        uptime_delta = datetime.now() - self.start_time
        days = uptime_delta.days
        hours, rem = divmod(uptime_delta.seconds, 3600)
        minutes, _ = divmod(rem, 60)
        return f"{days}d {hours}h {minutes}m"

    @app_commands.command(name="ping", description="Check the bot's latency and operational statistics.")
    async def ping(self, interaction: discord.Interaction):
        try:
            start_time = time.perf_counter()
            await interaction.response.defer(thinking=True, ephemeral=False)
            end_time = time.perf_counter()
            api_latency = round((end_time - start_time) * 1000)  # ms
            gateway_latency = round(self.bot.latency * 1000)  # ms
            
            # Get average latency for color
            avg_latency = (api_latency + gateway_latency) // 2
            embed_color = get_ping_color(avg_latency)
            # --- Gather Bot Statistics ---
            uptime = self.get_uptime()
            memory_usage = psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024)  # in MB
            
            # Get accurate server count from Top.gg API
            server_count = len(self.bot.guilds)  # Fallback
            try:
                if hasattr(self.bot, 'dblclient') and self.bot.dblclient: # type: ignore
                    bot_stats = await self.bot.dblclient.get_bot_info() # type: ignore
                    if bot_stats and hasattr(bot_stats, 'server_count'):
                        server_count = bot_stats.server_count
                        logger.info(f"Using Top.gg server count: {server_count}")
            except Exception as e:
                logger.warning(f"Could not fetch Top.gg stats, using local count ({len(self.bot.guilds)}): {e}")
            
            # Count actual bot users from database
            user_count = await db.users.count_documents({}) # type: ignore
            card_count = await db.cards.count_documents({}) # type: ignore
            
            # Get Top.gg monthly votes
            monthly_votes = 0
            try:
                if hasattr(self.bot, 'dblclient') and self.bot.dblclient: # type: ignore
                    bot_votes = await self.bot.dblclient.get_bot_votes() # type: ignore
                    if bot_votes:
                        monthly_votes = len(bot_votes)
                        logger.info(f"Successfully fetched {monthly_votes} Top.gg votes this month")
                    else:
                        logger.info("Top.gg votes endpoint returned empty result")
            except Exception as e:
                logger.warning(f"Could not fetch Top.gg votes (may require owner-only API access): {e}")

            bot_name = self.bot.user.name if self.bot.user else "Bot"
            # Create embed with dynamic styling
            embed = discord.Embed(
                title=f"`📊 {bot_name} - Stats`",
                color=get_ping_color((api_latency + gateway_latency) // 2)
            )
            
            embed.add_field(
                name="<:latency:1455813713167646756> Latency",
                value=f"┕**API**: `{api_latency}ms`\n┕**Gateway**: `{gateway_latency}ms`",
                inline=True
            )
            
            embed.add_field(
                name="<:uptime:1455814084783243306> Uptime",
                value=f"┕`{uptime}`",
                inline=True
            )
            embed.add_field(
                name="<:memory:1455813855656808518> Memory",
                value=f"┕`{memory_usage:.2f} MB`",
                inline=True
            )
            
            embed.add_field(
                name="<:server:1455813952851148955> Servers",
                value=f"┕`{server_count:,}`",
                inline=True
            )
            
            embed.add_field(
                name="<:users:1455814296670834846> Users",
                value=f"┕`{user_count:,}`",
                inline=True
            )
            
            embed.add_field(
                name="<:cards:1455813627713159219> Cards",
                value=f"┕`{card_count:,}`",
                inline=True
            )
            
            embed.add_field(
                name="<:UpVotes:1455814176172937286> Votes",
                value=f"┕`{monthly_votes:,}`",
                inline=True
            )
            
            embed.set_footer(text=f"Requested by {interaction.user.display_name}", icon_url=interaction.user.display_avatar.url)
            
            # Add timestamp for when the test was performed
            embed.timestamp = discord.utils.utcnow()

            # Send the final embed
            await interaction.followup.send(embed=embed)
            logger.info(f"Ping command used by {interaction.user.id} - Gateway: {gateway_latency}ms, API: {api_latency}ms")

        except discord.HTTPException as e:
            logger.error(f"HTTP error in ping command: {e}")
            await interaction.followup.send(
                "Discord API error occurred. Please try again later.",
                ephemeral=True
            )
        except Exception as e:
            logger.error(f"Unexpected error in ping command: {e}")
            await interaction.followup.send(
                "An error occurred while fetching bot statistics.",
                ephemeral=True
            )

async def setup(bot):
    await bot.add_cog(Ping(bot))
    logger.info("Ping cog loaded successfully")
