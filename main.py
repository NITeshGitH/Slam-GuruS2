import discord
from discord.ext import commands
import os
from dotenv import load_dotenv
import asyncio
import logging
import random
from topgg.client import DBLClient

from typing import cast
from motor.motor_asyncio import AsyncIOMotorCursor
load_dotenv()
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

logging.getLogger('topgg').setLevel(logging.CRITICAL)
logging.getLogger('aiohttp').setLevel(logging.WARNING)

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
        
        # Top.gg integration (topggpy 1.4.0)
        self.dblclient: DBLClient | None = None
        self.webhook_runner = None  # aiohttp webhook server runner
    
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
                    # Initialize DBL client with autoposting enabled (topggpy 1.4.0 API)
                    self.dblclient = DBLClient(self, topgg_token, autopost=True)
                    logger.info("Top.gg DBL client initialized with autoposting enabled")
                    
                    # Start webhook server to receive vote notifications
                    from webhook_server import start_webhook_server
                    self.webhook_runner = await start_webhook_server(self)
                    logger.info("Top.gg webhook server started")
                else:
                    logger.warning("TOPGG_TOKEN not found in environment variables - Top.gg integration disabled")
            except Exception as e:
                logger.error(f"Failed to initialize Top.gg integration: {e}")

        if self.activity_task is None or self.activity_task.done():
            self.activity_task = asyncio.create_task(self._rotate_activity())
        
        self.is_first_ready = False

    async def on_app_command_error(self, interaction: discord.Interaction, error: discord.app_commands.AppCommandError):
        """A global error handler for all application commands."""
        command_name = interaction.command.name if interaction.command else "Unknown"

        async def _reply(msg: str, *, ephemeral: bool = True):
            try:
                if not interaction.response.is_done():
                    await interaction.response.send_message(msg, ephemeral=ephemeral)
                else:
                    await interaction.followup.send(msg, ephemeral=ephemeral)
            except discord.HTTPException:
                pass

        if isinstance(error, discord.app_commands.CommandOnCooldown):
            retry = error.retry_after
            if retry < 60:
                wait = f"**{retry:.1f} seconds**"
            elif retry < 3600:
                wait = f"**{retry / 60:.1f} minutes**"
            else:
                wait = f"**{retry / 3600:.1f} hours**"
            await _reply(f"⏳ **Slow down!** This command is on cooldown. Try again in {wait}.")

        elif isinstance(error, discord.app_commands.MissingPermissions):
            perms = ", ".join(f"`{p}`" for p in error.missing_permissions)
            await _reply(f"🔒 **Missing Permissions** — you need {perms} to use this command.")

        elif isinstance(error, discord.app_commands.BotMissingPermissions):
            perms = ", ".join(f"`{p}`" for p in error.missing_permissions)
            await _reply(f"⚠️ **I'm missing permissions** — I need {perms} to run this command. Please ask a server admin to fix my role.")

        elif isinstance(error, discord.app_commands.CheckFailure):
            logger.debug(f"Command '{command_name}' check failed for {interaction.user.name}: {error}")
            # Maintenance mode check failures have their own message via the decorator,
            # so only reply if the interaction hasn't been responded to yet.
            if not interaction.response.is_done():
                await _reply("❌ You cannot use this command right now.")

        else:
            logger.error(f"Unhandled exception in command '{command_name}':", exc_info=error)
            await _reply("💥 An unexpected error occurred. Please try again later or contact support.")


    async def _rotate_activity(self):
        try:
            from db import db
            from datetime import datetime as dt, timezone as tz
            activity_templates = [
                (discord.ActivityType.watching, "in {guild_count} servers"),
                (discord.ActivityType.competing, "{user_count} wrestlers competing"),
                (discord.ActivityType.listening, "/help — need a hand?"),
                (discord.ActivityType.playing, "/battle — challenge rivals!"),
                (discord.ActivityType.playing, "/atlas start — name wrestlers!"),
                (discord.ActivityType.playing, "/trivia — test your knowledge!"),
                (discord.ActivityType.playing, "/claim — daily rewards!"),
                (discord.ActivityType.competing, "Ring Matches — earn trophies!"),
                (discord.ActivityType.streaming, "/vote — support Slam Guru!"),
                (discord.ActivityType.competing, "🏆 {ring_matches} ring matches played!"),
                (discord.ActivityType.watching, "🔥 Top league: {top_league}!"),
            ]
            
            while True:
                activity_type, template = random.choice(activity_templates)
                guild_count = len(self.guilds)
                user_count = await db.users.count_documents({}) if db else 0

                # Ring matches aggregate and top league for presence
                ring_matches = 0
                top_league = "Unranked"
                try:
                    if db:
                        from motor.motor_asyncio import AsyncIOMotorLatentCommandCursor
                        from typing import cast as tc
                        # Total ring matches across all users
                        pipeline = [{"$group": {"_id": None, "total": {"$sum": "$activity.ring_matches"}}}]
                        cursor = tc(AsyncIOMotorLatentCommandCursor, await db.users.aggregate(pipeline))
                        result = await cursor.to_list(length=1)
                        ring_matches = result[0]["total"] if result else 0

                        # Top league (highest trophies user)
                        from cogs.ring import get_league_info
                        top_cursor = tc(AsyncIOMotorLatentCommandCursor, await db.users.aggregate([
                            {"$sort": {"trophies": -1}}, {"$limit": 1}, {"$project": {"trophies": 1}}
                        ]))
                        top_result = await top_cursor.to_list(length=1)
                        if top_result:
                            top_league = get_league_info(top_result[0].get("trophies", 0))["name"]
                except Exception:
                    pass  # Silently fallback for presence — not critical

                # Time-based override (occasional)
                hour_utc = dt.now(tz.utc).hour
                if hour_utc >= 22 or hour_utc < 5:
                    if random.random() < 0.3:  # 30% chance to show night message
                        activity_type = discord.ActivityType.playing
                        template = "🌙 Late night wrestling!"

                status_text = template.format(
                    guild_count=guild_count, user_count=user_count,
                    ring_matches=ring_matches, top_league=top_league
                )
                
                await self.change_presence(activity=discord.Activity(type=activity_type, name=status_text))
                await asyncio.sleep(60)
        except asyncio.CancelledError:
            await self.change_presence(activity=None)
            raise
    
    async def on_guild_join(self, guild: discord.Guild):
        """Called when the bot joins a new server"""
        try:
            logger.info("=" * 60)
            logger.info("🎉 BOT INSTALLED TO NEW SERVER")
            logger.info(f"Server Name: {guild.name}")
            logger.info(f"Server ID: {guild.id}")
            logger.info(f"Owner: {guild.owner.name if guild.owner else 'Unknown'} (ID: {guild.owner_id})")
            logger.info(f"Member Count: {guild.member_count}")
            logger.info(f"Total Servers: {len(self.guilds)}")
            logger.info("=" * 60)
            
            # Optional: Send notification to a webhook
            webhook_url = os.getenv('SERVER_TRACKING_WEBHOOK')
            if webhook_url:
                import aiohttp
                embed = {
                    "embeds": [{
                        "title": "🎉 Bot Added to New Server",
                        "color": 0x00ff00,
                        "fields": [
                            {"name": "Server", "value": f"{guild.name} ({guild.id})", "inline": False},
                            {"name": "Owner", "value": f"{guild.owner.name if guild.owner else 'Unknown'} ({guild.owner_id})", "inline": False},
                            {"name": "Members", "value": str(guild.member_count), "inline": True},
                            {"name": "Total Servers", "value": str(len(self.guilds)), "inline": True}
                        ]
                    }]
                }
                async with aiohttp.ClientSession() as session:
                    await session.post(webhook_url, json=embed)
        except Exception as e:
            logger.error(f"Error in on_guild_join: {e}")
    
    async def on_guild_remove(self, guild: discord.Guild):
        """Called when the bot is removed from a server"""
        try:
            logger.info("=" * 60)
            logger.info("⚠️ BOT REMOVED FROM SERVER")
            logger.info(f"Server Name: {guild.name}")
            logger.info(f"Server ID: {guild.id}")
            logger.info(f"Owner: {guild.owner.name if guild.owner else 'Unknown'} (ID: {guild.owner_id})")
            logger.info(f"Member Count: {guild.member_count}")
            logger.info(f"Remaining Servers: {len(self.guilds)}")
            logger.info("=" * 60)
            
            # Optional: Send notification to a webhook
            webhook_url = os.getenv('SERVER_TRACKING_WEBHOOK')
            if webhook_url:
                import aiohttp
                embed = {
                    "embeds": [{
                        "title": "⚠️ Bot Removed from Server",
                        "color": 0xff0000,
                        "fields": [
                            {"name": "Server", "value": f"{guild.name} ({guild.id})", "inline": False},
                            {"name": "Owner", "value": f"{guild.owner.name if guild.owner else 'Unknown'} ({guild.owner_id})", "inline": False},
                            {"name": "Members", "value": str(guild.member_count), "inline": True},
                            {"name": "Remaining Servers", "value": str(len(self.guilds)), "inline": True}
                        ]
                    }]
                }
                async with aiohttp.ClientSession() as session:
                    await session.post(webhook_url, json=embed)
        except Exception as e:
            logger.error(f"Error in on_guild_remove: {e}")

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
                # Cleanup webhook server
                if bot.webhook_runner:
                    await bot.webhook_runner.cleanup()
                    logger.info("Top.gg webhook server stopped")
                
                # Cleanup DBL client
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