import discord
from discord.ext import commands
import os
from dotenv import load_dotenv
import asyncio
import logging
import random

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
        self.tree.interaction_check = self.global_ban_check
        self.tree.on_error = self.on_app_command_error
    
    async def global_ban_check(self, interaction: discord.Interaction) -> bool:
        """A global check to prevent banned users from using commands."""
        from config import banned_users
        if interaction.user.id in banned_users:
            await interaction.response.send_message("🚫 You are banned from using this bot.", ephemeral=True)
            return False
        return True

    async def setup_hook(self):
        # Initialize database
        from config import init_db, maintenance_collection, bans_collection, banned_users
        if await init_db():
            logger.info("Database initialized successfully")
            from cogs.bot_grace_utils import record_restart_time
            await record_restart_time()
        else:
            logger.error("Failed to initialize database")

        banned_users.clear()
        async for ban in bans_collection.find({}, {"user_id": 1}):
            banned_users.add(int(ban["user_id"]))
        logger.info(f"Loaded {len(banned_users)} banned users from the database.")


        maintenance_status = await maintenance_collection.find_one({"_id": "maintenance_status"})
        if maintenance_status and maintenance_status.get("is_active"):
            self.maintenance_mode = True
            logger.warning("Bot is starting in MAINTENANCE MODE.")
        else:
            self.maintenance_mode = False
        for filename in os.listdir('./cogs'):
            if filename.endswith('.py') and not filename.startswith('__'):
                if filename.startswith('gameplay_') and filename != 'gameplay.py':
                    continue
                if filename in ['bot_grace_utils.py']:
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

        if self.activity_task is None or self.activity_task.done():
            self.activity_task = asyncio.create_task(self._rotate_activity())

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
            activity_templates = [
                (discord.ActivityType.watching, "{guild_count} servers"),
                (discord.ActivityType.watching, "{user_count} wrestlers battle"),
                (discord.ActivityType.listening, "/help"),
                (discord.ActivityType.playing, "/battle"),
                (discord.ActivityType.playing, "/atlas start"),
                (discord.ActivityType.playing, "/trivia"),
                (discord.ActivityType.playing, "/claim"),
            ]
            
            from config import users_collection

            while True:
                activity_type, template = random.choice(activity_templates)
                guild_count = len(self.guilds)
                user_count = await users_collection.count_documents({})
                status_text = template.format(guild_count=guild_count, user_count=user_count)
                
                await self.change_presence(activity=discord.Activity(type=activity_type, name=status_text))
                await asyncio.sleep(60)
        except asyncio.CancelledError:
            await self.change_presence(activity=None)
            raise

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

if __name__ == "__main__":
    asyncio.run(main())