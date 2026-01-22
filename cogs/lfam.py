import discord
from discord.ext import commands
from discord import app_commands
import logging
from datetime import datetime, timedelta, UTC
from typing import Optional
from db import db

logger = logging.getLogger(__name__)

class LFAM(commands.Cog):
    """Looking For A Match (LFAM) system for finding players to wrestle!"""
    
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.cooldowns: dict[int, datetime] = {}  # user_id -> last_use_time
        self.cooldown_duration = timedelta(minutes=5)
    
    def _get_cooldown_remaining(self, user_id: int) -> Optional[timedelta]:
        """Check if user is on cooldown and return remaining time."""
        if user_id not in self.cooldowns:
            return None
        
        last_use = self.cooldowns[user_id]
        time_passed = datetime.now(UTC) - last_use
        
        if time_passed >= self.cooldown_duration:
            # Cooldown expired, clean up
            del self.cooldowns[user_id]
            return None
        
        return self.cooldown_duration - time_passed
    
    def _set_cooldown(self, user_id: int):
        """Set cooldown for a user."""
        self.cooldowns[user_id] = datetime.now(UTC)
    
    @app_commands.command(
        name="lfam",
        description="🔔 Looking for a match! Ping wrestlers who are ready to rumble!"
    )
    async def lfam(self, interaction: discord.Interaction):
        """Main LFAM command - announce you're looking for a match!"""
        try:
            # Check if command is used in a text channel
            if not isinstance(interaction.channel, discord.TextChannel):
                await interaction.response.send_message(
                    "❌ This command can only be used in server text channels! "
                    "Head to the arena to call out your challenge!",
                    ephemeral=True
                )
                return
            
            # Check if guild exists
            if not interaction.guild:
                await interaction.response.send_message(
                    "❌ This command can only be used in a server!",
                    ephemeral=True
                )
                return
            
            # Check cooldown
            cooldown_remaining = self._get_cooldown_remaining(interaction.user.id)
            if cooldown_remaining:
                minutes = int(cooldown_remaining.total_seconds() // 60)
                seconds = int(cooldown_remaining.total_seconds() % 60)
                await interaction.response.send_message(
                    f"⏰ **Hold up, champ!** You just called for a match.\n"
                    f"You can use this command again in **{minutes}m {seconds}s**.\n"
                    f"(Even champions need to catch their breath!)",
                    ephemeral=True
                )
                return
            
            # Get LFAM role from database
            guild_config = await db.lfam_config.find_one({"guild_id": str(interaction.guild.id)})
            
            if not guild_config or "role_id" not in guild_config:
                await interaction.response.send_message(
                    "⚠️ **No LFAM role has been set up yet!**\n"
                    "Server admins can configure one with `/setlfamrole @Role`\n"
                    "Time to get your General Manager to set up the ring!",
                    ephemeral=True
                )
                return
            
            # Get the role
            role_id = int(guild_config["role_id"])
            role = interaction.guild.get_role(role_id)
            
            if not role:
                # Role was deleted, clean up database
                await db.lfam_config.delete_one({"guild_id": str(interaction.guild.id)})
                await interaction.response.send_message(
                    "⚠️ **The configured LFAM role has been deleted!**\n"
                    "Server admins need to set up a new one with `/setlfamrole @Role`\n"
                    "Looks like we need a new championship belt!",
                    ephemeral=True
                )
                return
            
            # Check if bot has permission to mention the role
            if not interaction.channel.permissions_for(interaction.guild.me).mention_everyone:
                if not role.mentionable:
                    await interaction.response.send_message(
                        f"⚠️ **Permission Issue!**\n"
                        f"I don't have permission to mention {role.mention}.\n"
                        f"Either make the role mentionable or give me the 'Mention Everyone' permission!",
                        ephemeral=True
                    )
                    return
            
            # All checks passed! Send the LFAM announcement
            await interaction.response.defer()
            
            # Create wrestling-themed embed
            embed = discord.Embed(
                title="🔔 LOOKING FOR A MATCH!",
                description=f"{interaction.user.mention} **is ready to step into the ring!**\n\n"
                           f"*ARE YOU READY TO RUMBLE?*",
                color=discord.Color.gold()
            )
            
            embed.set_thumbnail(url=interaction.user.display_avatar.url)
            embed.set_footer(
                text=f"{interaction.user.display_name} is calling you out!",
                icon_url=interaction.user.display_avatar.url
            )
            embed.timestamp = discord.utils.utcnow()
            
            # Send message with role ping
            await interaction.followup.send(
                content=f"🎺 {role.mention} **RING THE BELL!**",
                embed=embed
            )
            
            # Set cooldown
            self._set_cooldown(interaction.user.id)
            
            logger.info(
                f"LFAM used by {interaction.user.name} ({interaction.user.id}) "
                f"in {interaction.guild.name} ({interaction.guild.id})"
            )
            
        except Exception as e:
            logger.error(f"Error in LFAM command: {e}")
            if not interaction.response.is_done():
                await interaction.response.send_message(
                    "❌ An error occurred while announcing your match request. Please try again!",
                    ephemeral=True
                )
            else:
                await interaction.followup.send(
                    "❌ An error occurred while announcing your match request. Please try again!",
                    ephemeral=True
                )
    
    @app_commands.command(
        name="setlfamrole",
        description="⚙️ [ADMIN] Set the role to be pinged when someone uses /lfam"
    )
    @app_commands.describe(role="The role to ping for match requests")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def setlfamrole(self, interaction: discord.Interaction, role: discord.Role):
        """Set the LFAM role for the server."""
        try:
            if not interaction.guild:
                await interaction.response.send_message(
                    "❌ This command can only be used in a server!",
                    ephemeral=True
                )
                return
            
            # Store role in database
            await db.lfam_config.update_one(
                {"guild_id": str(interaction.guild.id)},
                {"$set": {
                    "guild_id": str(interaction.guild.id),
                    "role_id": str(role.id),
                    "role_name": role.name,
                    "updated_at": datetime.now(UTC),
                    "updated_by": str(interaction.user.id)
                }},
                upsert=True
            )
            
            await interaction.response.send_message(
                f"✅ **LFAM Role Configured!**\n"
                f"The {role.mention} role will now be pinged when someone uses `/lfam`.\n\n"
                f"*Let the matches begin!* 🎊",
                ephemeral=False
            )
            
            logger.info(
                f"LFAM role set to {role.name} ({role.id}) "
                f"in {interaction.guild.name} ({interaction.guild.id}) "
                f"by {interaction.user.name} ({interaction.user.id})"
            )
            
        except Exception as e:
            logger.error(f"Error in setlfamrole command: {e}")
            await interaction.response.send_message(
                "❌ An error occurred while setting the LFAM role. Please try again!",
                ephemeral=True
            )
    
    @app_commands.command(
        name="getlfamrole",
        description="🔍 Check which role is currently configured for LFAM"
    )
    async def getlfamrole(self, interaction: discord.Interaction):
        """Check the current LFAM role configuration."""
        try:
            if not interaction.guild:
                await interaction.response.send_message(
                    "❌ This command can only be used in a server!",
                    ephemeral=True
                )
                return
            
            # Get LFAM role from database
            guild_config = await db.lfam_config.find_one({"guild_id": str(interaction.guild.id)})
            
            if not guild_config or "role_id" not in guild_config:
                await interaction.response.send_message(
                    "⚠️ **No LFAM role configured!**\n"
                    "Server admins can set one up with `/setlfamrole @Role`",
                    ephemeral=True
                )
                return
            
            # Get the role
            role_id = int(guild_config["role_id"])
            role = interaction.guild.get_role(role_id)
            
            if not role:
                # Role was deleted, clean up database
                await db.lfam_config.delete_one({"guild_id": str(interaction.guild.id)})
                await interaction.response.send_message(
                    "⚠️ **The configured LFAM role has been deleted!**\n"
                    "Server admins need to set up a new one with `/setlfamrole @Role`",
                    ephemeral=True
                )
                return
            
            # Show current configuration
            embed = discord.Embed(
                title="🔍 LFAM Role Configuration",
                description=f"**Current LFAM Role:** {role.mention}\n\n"
                           f"Members with this role will be notified when someone uses `/lfam`.",
                color=discord.Color.blue()
            )
            
            # Add role info
            embed.add_field(
                name="📊 Role Details",
                value=f"**Name:** {role.name}\n"
                      f"**ID:** `{role.id}`\n"
                      f"**Members:** {len(role.members)}",
                inline=False
            )
            
            if "updated_at" in guild_config:
                updated_at = guild_config["updated_at"]
                embed.set_footer(text=f"Last updated: {updated_at.strftime('%Y-%m-%d %H:%M UTC')}")
            
            await interaction.response.send_message(embed=embed, ephemeral=True)
            
        except Exception as e:
            logger.error(f"Error in getlfamrole command: {e}")
            await interaction.response.send_message(
                "❌ An error occurred while fetching the LFAM role. Please try again!",
                ephemeral=True
            )
    
    @app_commands.command(
        name="removelfamrole",
        description="🗑️ [ADMIN] Remove the LFAM role configuration"
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def removelfamrole(self, interaction: discord.Interaction):
        """Remove the LFAM role configuration."""
        try:
            if not interaction.guild:
                await interaction.response.send_message(
                    "❌ This command can only be used in a server!",
                    ephemeral=True
                )
                return
            
            # Check if there's a configuration to remove
            guild_config = await db.lfam_config.find_one({"guild_id": str(interaction.guild.id)})
            
            if not guild_config:
                await interaction.response.send_message(
                    "⚠️ **No LFAM role to remove!**\n"
                    "There's no LFAM configuration for this server.",
                    ephemeral=True
                )
                return
            
            # Remove from database
            await db.lfam_config.delete_one({"guild_id": str(interaction.guild.id)})
            
            await interaction.response.send_message(
                "✅ **LFAM Role Removed!**\n"
                "The LFAM configuration has been cleared.\n"
                "You can set a new role anytime with `/setlfamrole @Role`.",
                ephemeral=False
            )
            
            logger.info(
                f"LFAM role removed from {interaction.guild.name} ({interaction.guild.id}) "
                f"by {interaction.user.name} ({interaction.user.id})"
            )
            
        except Exception as e:
            logger.error(f"Error in removelfamrole command: {e}")
            await interaction.response.send_message(
                "❌ An error occurred while removing the LFAM role. Please try again!",
                ephemeral=True
            )
    
    # ===== COMMAND ALIASES =====
    
    @app_commands.command(
        name="lookingforamatch",
        description="🔔 Looking for a match! Ping wrestlers who are ready to rumble!"
    )
    async def lookingforamatch(self, interaction: discord.Interaction):
        """Alias for /lfam"""
        await self.lfam(interaction)
    
    @app_commands.command(
        name="lfm",
        description="🔔 Looking for a match! Ping wrestlers who are ready to rumble!"
    )
    async def lfm(self, interaction: discord.Interaction):
        """Alias for /lfam"""
        await self.lfam(interaction)
    
    @app_commands.command(
        name="setlfm",
        description="⚙️ [ADMIN] Set the role to be pinged when someone uses /lfam"
    )
    @app_commands.describe(role="The role to ping for match requests")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def setlfm(self, interaction: discord.Interaction, role: discord.Role):
        """Alias for /setlfamrole"""
        await self.setlfamrole(interaction, role)
    
    @app_commands.command(
        name="lfamrole",
        description="🔍 Check which role is currently configured for LFAM"
    )
    async def lfamrole(self, interaction: discord.Interaction):
        """Alias for /getlfamrole"""
        await self.getlfamrole(interaction)
    
    @app_commands.command(
        name="checklfamrole",
        description="🔍 Check which role is currently configured for LFAM"
    )
    async def checklfamrole(self, interaction: discord.Interaction):
        """Alias for /getlfamrole"""
        await self.getlfamrole(interaction)
    
    @app_commands.command(
        name="clearlfamrole",
        description="🗑️ [ADMIN] Remove the LFAM role configuration"
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def clearlfamrole(self, interaction: discord.Interaction):
        """Alias for /removelfamrole"""
        await self.removelfamrole(interaction)
    
    @app_commands.command(
        name="deletelfamrole",
        description="🗑️ [ADMIN] Remove the LFAM role configuration"
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def deletelfamrole(self, interaction: discord.Interaction):
        """Alias for /removelfamrole"""
        await self.removelfamrole(interaction)

async def setup(bot):
    await bot.add_cog(LFAM(bot))
    logger.info("LFAM cog loaded successfully")
