import discord
from discord.ext import commands
import os
from dotenv import load_dotenv
import asyncio
import logging
import random
import topgg

from typing import cast
from motor.motor_asyncio import AsyncIOMotorCursor
load_dotenv()
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

TOKEN = os.getenv('DISCORD_TOKEN')
if not TOKEN:
    logger.error("DISCORD_TOKEN is not set in the environment variables")
    raise ValueError("Discord token not found")

intents = discord.Intents.default()
intents.message_content = True
intents.guilds = True
intents.members = True

# Create bot instance
class WweBot(commands.Bot):
    def __init__(self):
        super().__init__(
            command_prefix='/',
            intents=intents
        )
        self.activity_task: asyncio.Task | None = None
        self.maintenance_mode = False
        self.is_first_ready = True
        self.tree.interaction_check = self.global_ban_check
        self.tree.on_error = self.on_app_command_error
        
        # Top.gg integration
        self.dblclient: topgg.DBLClient | None = None
        self.webhook_manager: topgg.WebhookManager | None = None
        self.autoposter: topgg.AutoPoster | None = None
    
    async def global_ban_check(self, interaction: discord.Interaction) -> bool:
        """A global check to prevent banned users from using commands."""
        from config import banned_users
        if interaction.user.id in banned_users:
            await interaction.response.send_message("🚫 You are banned from using this bot.", ephemeral=True)
            return False
        return True

    async def setup_hook(self):
        from db import db
        from config import banned_users
        if db and await db.init_indexes():
            logger.info("Database initialized successfully")
            from bot_grace_utils import record_restart_time
            await record_restart_time()
        else:
            logger.error("Failed to initialize database")

        banned_users.clear() # type: ignore
        # We must await the find() method to get the cursor object for iteration
        cursor = cast(AsyncIOMotorCursor, await db.bans.find({}, {"user_id": 1}))
        async for ban in cursor:
            banned_users.add(int(ban["user_id"]))
        logger.info(f"Loaded {len(banned_users)} banned users from the database.")


        maintenance_status = await db.maintenance.find_one({"_id": "maintenance_status"})
        if isinstance(maintenance_status, dict) and maintenance_status.get("is_active"):
            self.maintenance_mode = True
            logger.warning("Bot is starting in MAINTENANCE MODE.")
        else:
            self.maintenance_mode = False
        for filename in os.listdir('./cogs'):
            if filename.endswith('.py') and not filename.startswith('__'):
                if filename.startswith('gameplay_') and filename != 'gameplay.py':
                    continue
                try:
                    await self.load_extension(f'cogs.{filename[:-3]}')
                    logger.info(f"Loaded cog: {filename}")
                except Exception as e:
                    logger.error(f"Failed to load cog {filename}: {e}")
       
        logger.info("All cogs loaded.")

    async def on_ready(self):
        if not self.user:
            logger.error("on_ready was called, but the bot user is not available.")
            return

        logger.info(f'Logged in as {self.user} (ID: {self.user.id})')
        logger.info('------')
        
        try:
            logger.info("Starting command sync...")
            await self.tree.sync()
            logger.info("Command tree synced successfully!")
        except Exception as e:
            logger.error(f"Failed to sync commands: {e}")

        # Initialize Top.gg integration
        if self.is_first_ready:
            try:
                topgg_token = os.getenv('TOPGG_TOKEN')
                if topgg_token:
                    # Import callback functions from vote cog
                    from cogs.vote import on_autopost_success, on_autopost_error, stats, webhook_endpoint
                    
                    # Initialize DBL client
                    self.dblclient = topgg.DBLClient(topgg_token).set_data(self)
                    logger.info("Top.gg DBL client initialized")
                    
                    # Initialize and start autoposter
                    if self.dblclient:
                        self.autoposter = (
                            self.dblclient.autopost()
                            .on_success(on_autopost_success)
                            .on_error(on_autopost_error)
                            .stats(stats)
                        )
                    
                    if self.autoposter and not self.autoposter.is_running:
                        self.autoposter.start()
                        logger.info("Top.gg autoposter started")
                    
                    # Initialize and start webhook manager
                    webhook_port = int(os.getenv('TOPGG_WEBHOOK_PORT', '8000'))
                    self.webhook_manager = topgg.WebhookManager().set_data(self).endpoint(webhook_endpoint)
                    
                    if self.webhook_manager and not self.webhook_manager.is_running:
                        await self.webhook_manager.start(webhook_port)
                        logger.info(f"Top.gg webhook manager started on port {webhook_port}")
                else:
                    logger.warning("TOPGG_TOKEN not found in environment variables - Top.gg integration disabled")
            except Exception as e:
                logger.error(f"Failed to initialize Top.gg integration: {e}")

        if self.activity_task is None or self.activity_task.done():
            self.activity_task = asyncio.create_task(self._rotate_activity())
        
        if self.is_first_ready:
            await self.announce_restart()
            self.is_first_ready = False

    async def on_app_command_error(self, interaction: discord.Interaction, error: discord.app_commands.AppCommandError):
        """A global error handler for all application commands."""
        command_name = interaction.command.name if interaction.command else "Unknown"
        if isinstance(error, discord.app_commands.CheckFailure):
            logger.debug(f"Command '{command_name}' check failed for {interaction.user.name}: {error}")
        else:
            logger.error(f"Ignoring exception in command '{command_name}':", exc_info=error)
            if not interaction.response.is_done():
                try:
                    await interaction.response.send_message("An unexpected error occurred. Please try again later.", ephemeral=True)
                except discord.HTTPException:
                    pass

    async def _rotate_activity(self):
        try:
            from db import db
            activity_templates = [
                (discord.ActivityType.watching, "{guild_count} servers"),
                (discord.ActivityType.watching, "{user_count} wrestlers battle"),
                (discord.ActivityType.listening, "/help"),
                (discord.ActivityType.playing, "/battle"),
                (discord.ActivityType.playing, "/atlas start"),
                (discord.ActivityType.playing, "/trivia"),
                (discord.ActivityType.playing, "/claim"),
            ]
            
            while True:
                activity_type, template = random.choice(activity_templates)
                guild_count = len(self.guilds)
                # Use the new db object to get the user count
                user_count = await db.users.count_documents({}) if db else 0
                status_text = template.format(guild_count=guild_count, user_count=user_count)
                
                await self.change_presence(activity=discord.Activity(type=activity_type, name=status_text))
                await asyncio.sleep(60)
        except asyncio.CancelledError:
            await self.change_presence(activity=None)
            raise

    async def announce_restart(self):
        """Announces in each server that the bot has restarted, only if it was down for a significant time."""
        from datetime import datetime, timezone, timedelta
        from bot_grace_utils import (
            get_shutdown_time, 
            get_last_announcement_time, 
            record_announcement_time,
            format_downtime
        )
        
        logger.info("Evaluating whether to announce bot restart...")
        
        # Get the last shutdown time and last announcement time
        shutdown_time = await get_shutdown_time()
        last_announcement = await get_last_announcement_time()
        current_time = datetime.now(timezone.utc)
        
        # Calculate downtime
        if shutdown_time:
            downtime_duration = current_time - shutdown_time
        else:
            # If no shutdown time recorded, assume this is first boot or long downtime
            downtime_duration = timedelta(minutes=10)  # Default to significant downtime
            logger.info("No shutdown time found - assuming fresh start or long downtime")
        
        # Minimum downtime threshold (5 minutes)
        min_downtime = timedelta(minutes=5)
        
        # Check if we should announce
        if downtime_duration < min_downtime:
            logger.info(f"Downtime was only {format_downtime(downtime_duration)} - skipping announcement (minimum: 5 minutes)")
            return
        
        # Check if we announced recently (within last 10 minutes) to prevent spam
        if last_announcement:
            time_since_last_announcement = current_time - last_announcement
            if time_since_last_announcement < timedelta(minutes=10):
                logger.info(f"Last announcement was {format_downtime(time_since_last_announcement)} ago - skipping to prevent spam")
                return
        
        logger.info(f"Bot was offline for {format_downtime(downtime_duration)} - proceeding with announcement")
        
        # Create announcement embed with downtime information
        announcement_embed = discord.Embed(
            title="🔥 Slam Guru is Back Online! 🔥",
            description="I'm back from a quick break and ready for action. Let the battles begin!",
            color=discord.Color.gold()
        )
        
        if self.user and self.user.avatar:
            announcement_embed.set_thumbnail(url=self.user.avatar.url)
        
        # Add downtime information
        if downtime_duration < timedelta(hours=1):
            downtime_text = f"Downtime: {format_downtime(downtime_duration)}"
        else:
            downtime_text = f"Downtime: {format_downtime(downtime_duration)}\nThanks for your patience!"
        
        announcement_embed.add_field(
            name="⏱️ Service Update",
            value=downtime_text,
            inline=False
        )
        
        announcement_embed.set_footer(text="All systems operational • Ready to wrestle!")
        
        # Track successful and failed announcements
        successful_announcements = 0
        failed_announcements = 0

        for guild in self.guilds:
            channel_to_send = None
            # Prefer system channel if it's available, public, and we can send messages
            if (guild.system_channel 
                and isinstance(guild.system_channel, discord.TextChannel)
                and not guild.system_channel.is_news()
                and guild.system_channel.permissions_for(guild.me).send_messages):
                channel_to_send = guild.system_channel
            else:
                # Otherwise, find the first public text channel we can write in
                for channel in guild.text_channels:
                    # Only use regular public text channels (not threads, news channels, or private channels)
                    if (isinstance(channel, discord.TextChannel)
                        and not channel.is_news()
                        and channel.permissions_for(guild.me).send_messages
                        and channel.permissions_for(guild.default_role).view_channel):
                        channel_to_send = channel
                        break
            
            if channel_to_send:
                try:
                    await channel_to_send.send(embed=announcement_embed)
                    successful_announcements += 1
                    logger.debug(f"Sent restart announcement to '{guild.name}' in channel '#{channel_to_send.name}'.")
                except (discord.Forbidden, discord.HTTPException) as e:
                    failed_announcements += 1
                    logger.warning(f"Could not send restart announcement to '{guild.name}': {e}")
            else:
                failed_announcements += 1
                logger.warning(f"No suitable public channel found to send restart announcement in '{guild.name}'.")
        
        # Record this announcement time
        await record_announcement_time()
        
        # Log summary
        logger.info(
            f"Restart announcement complete: "
            f"{successful_announcements} successful, "
            f"{failed_announcements} failed/skipped out of {len(self.guilds)} guilds"
        )



bot = WweBot()

# Run the bot
async def main():
    async with bot:
        try:
            if not TOKEN:
                logger.critical("DISCORD_TOKEN is not defined. The bot cannot start.")
                return
            await bot.start(TOKEN)
        except Exception as e:
            logger.error(f"Error starting bot: {e}")
        finally:
            # Cleanup Top.gg services
            try:
                if bot.autoposter and bot.autoposter.is_running:
                    bot.autoposter.stop()
                    logger.info("Top.gg autoposter stopped")
                
                if bot.webhook_manager and bot.webhook_manager.is_running:
                    await bot.webhook_manager.close()
                    logger.info("Top.gg webhook manager closed")
                
                if bot.dblclient:
                    await bot.dblclient.close()
                    logger.info("Top.gg DBL client closed")
            except Exception as e:
                logger.error(f"Error closing Top.gg services: {e}")
            
            from bot_grace_utils import record_shutdown_time
            await record_shutdown_time()
            logger.info("Bot shutdown complete.")

if __name__ == "__main__":
    asyncio.run(main())