import discord
from discord.ext import commands
from discord.ext.commands import Cog
from discord import app_commands
import logging
from db import db
from config import banned_users
import traceback
import io
import asyncio
from functools import wraps
from typing import TYPE_CHECKING, cast, Optional
from motor.motor_asyncio import AsyncIOMotorCursor
from datetime import datetime, timedelta, timezone
from pymongo.results import UpdateResult
if TYPE_CHECKING:
    from main import WweBot
    from cogs.atlas import Atlas
    from cogs.gameplay import GamePlay

logger = logging.getLogger(__name__)

ADMIN_IDS = [867377789372334092, 885829739254808617]

def admin_only():
    async def predicate(interaction: discord.Interaction) -> bool:
        if interaction.user.id in ADMIN_IDS:
            return True
        command_name = interaction.command.name if interaction.command else "Unknown"
        logger.warning(f"Unauthorized admin command attempt by {interaction.user.name} ({interaction.user.id}) for command /{command_name}")
        return False
    return app_commands.check(predicate)


def with_database_retry(max_retries=3, retry_delay=1.0):
    def decorator(func):
        if TYPE_CHECKING:            
            pass

        @wraps(func)
        async def wrapper(*args, **kwargs):
            for attempt in range(max_retries):
                try:
                    return await func(*args, **kwargs)
                except Exception as e:
                    if attempt < max_retries - 1:
                        logger.warning(f"Database operation failed, retrying ({attempt+1}/{max_retries}): {e}")
                        await asyncio.sleep(retry_delay)
                    else:
                        logger.error(f"Database operation failed after {max_retries} attempts: {e}")
                        logger.error(traceback.format_exc())
                        raise
        return wrapper
    return decorator

class AdminDatabaseService:
    @staticmethod
    @with_database_retry()
    async def get_user_data(user_id): # type: ignore
        return await db.users.find_one({"user_id": user_id})
    
    @staticmethod
    @with_database_retry()
    async def get_ban_data(user_id): # type: ignore
        return await db.bans.find_one({"user_id": user_id})

    @staticmethod
    @with_database_retry()
    async def get_all_bans(): # type: ignore
        """Fetch all ban records from the database."""
        # Cast the result to tell the type checker it's a cursor
        cursor = cast(AsyncIOMotorCursor, await db.bans.find({}))
        return await cursor.to_list(length=None)

    @staticmethod
    @with_database_retry()
    async def update_user_values(user_id, balance_change, xp_star_change):
        update_data = {}
        if balance_change != 0:
            update_data["balance"] = balance_change
        if xp_star_change != 0:
            update_data["xp_star"] = xp_star_change
        
        if not update_data:
            return None
            
        if balance_change >= 0 and xp_star_change >= 0:
            return await db.users.update_one(
                {"user_id": user_id},
                {"$inc": update_data}
            )
        else:
            user_data = await AdminDatabaseService.get_user_data(user_id)
            if not user_data:
                return None

            current_balance = user_data.get("balance", 0) if isinstance(user_data, dict) else 0
            current_xp = user_data.get("xp_star", 0) if isinstance(user_data, dict) else 0
            new_balance = current_balance + balance_change
            new_xp = max(0, current_xp + xp_star_change)
            
            return await db.users.update_one(
                {"user_id": user_id},
                {"$set": {"balance": new_balance, "xp_star": new_xp}}
            )

class Admin(Cog):
    """Cog for administrative commands."""
    def __init__(self, bot: "WweBot"):
        self.bot: "WweBot" = bot

    maintenance_group = app_commands.Group(
        name="maintenance",
        description="Manage bot maintenance mode.",
        default_permissions=discord.Permissions(administrator=True)
    )

    ban_management_group = app_commands.Group(
        name="sg",
        description="Manage user bans.",
        default_permissions=discord.Permissions(ban_members=True)
    )

    @maintenance_group.command(name="enable", description="Enable maintenance mode.")
    @admin_only()
    async def enable_maintenance(self, interaction: discord.Interaction):
        logger.info(f"Admin action 'enable_maintenance' executed by {interaction.user.name} ({interaction.user.id})")
        await db.maintenance.update_one(
            {"_id": "maintenance_status"},
            {"$set": {"is_active": True}},
            upsert=True
        )
        self.bot.maintenance_mode = True
        logger.info(f"Maintenance mode ENABLED by {interaction.user.name}")
        await interaction.response.send_message("✅ **Maintenance mode has been enabled.** New commands are now blocked.", ephemeral=True)

    @maintenance_group.command(name="disable", description="Disable maintenance mode.")
    @admin_only()
    async def disable_maintenance(self, interaction: discord.Interaction):
        logger.info(f"Admin action 'disable_maintenance' executed by {interaction.user.name} ({interaction.user.id})")
        await db.maintenance.update_one(
            {"_id": "maintenance_status"},
            {"$set": {"is_active": False}},
            upsert=True
        )
        self.bot.maintenance_mode = False
        logger.info(f"Maintenance mode DISABLED by {interaction.user.name}")
        await interaction.response.send_message("✅ **Maintenance mode has been disabled.** The bot is now fully operational.", ephemeral=True)

    @maintenance_group.command(name="status", description="Check the status of maintenance mode and active sessions.")
    @admin_only()
    async def maintenance_status(self, interaction: discord.Interaction):
        logger.info(f"Admin action 'maintenance_status' executed by {interaction.user.name} ({interaction.user.id})")
        is_active = self.bot.maintenance_mode

        active_atlas_games = 0
        atlas_cog = cast("Atlas | None", self.bot.get_cog("Atlas"))
        if atlas_cog:
            active_atlas_games = len(atlas_cog.active_games)

        active_battles = 0
        # We cast here to inform the type checker about the specific cog type
        gameplay_cog = cast("GamePlay | None", self.bot.get_cog("GamePlay"))
        if gameplay_cog:
            active_battles = len(gameplay_cog.active_battles)

        total_sessions = active_atlas_games + active_battles

        status_text = "🟢 **Operational**"
        if is_active:
            status_text = "🔴 **Maintenance Mode Active**"

        embed = discord.Embed(
            title="`🛠️ Bot Status`",
            description=f"**Current State:** {status_text}",
            color=discord.Color.red() if is_active else discord.Color.green()
        )

        embed.add_field(
            name="Active Sessions",
            value=(
                f"**Atlas Games:** `{active_atlas_games}`\n"
                f"**Battles:** `{active_battles}`\n"
                f"**Total:** `{total_sessions}`"
            ),
            inline=False
        )

        if is_active:
            if total_sessions == 0:
                embed.set_footer(text="All active sessions have concluded. It is now safe to restart.")
            else:
                embed.set_footer(text="Waiting for active sessions to conclude before restarting.")

        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="add", description="Add balance or xp star to a user")
    @app_commands.describe(
        user="User to add values to",
        balance="Balance to add",
        xp_star="XP stars to add"
    )
    @admin_only()
    async def add(self, interaction: discord.Interaction, user: discord.User, balance: int = 0, xp_star: int = 0):
        logger.info(f"Admin action 'add' executed by {interaction.user.name} ({interaction.user.id}) for user {user.id} (balance: {balance}, xp_star: {xp_star})")
        try:
            if balance == 0 and xp_star == 0:
                await interaction.response.send_message(
                    f"🪝 **{user.mention}, you just got played like a rookie!**\n"
                    f"_<@{interaction.user.id}> came in like The Miz and gave you... NOTHING._ 🎭",
                    ephemeral=False
                )
                return
            
            user_data = await AdminDatabaseService.get_user_data(str(user.id))
            if not user_data:
                await interaction.response.send_message(
                    f"❌ **{user.mention} isn't on the roster yet!**\n"
                    f"_Tell them to use `/reset` and join the federation!_ 🧾",
                    ephemeral=True
                )
                return
            
            result = await AdminDatabaseService.update_user_values(str(user.id), balance, xp_star)
            
            if isinstance(result, UpdateResult) and result.modified_count > 0:
                await interaction.response.send_message(
                    f"🏆 **The Champ Is Here!**\n\n"
                    f"👤 **User:** {user.mention}\n"
                    f"💵 **Balance:** `+{balance}` <:wcoin:1345744175068352543>\n"
                    f"🌟 **XP Stars:** `+{xp_star}` <:xpstar:1345629215088836669>\n\n"
                    f"🔥 _They just got that **push** from the GM!_ 🔥",
                    ephemeral=False
                )
            else:
                await interaction.response.send_message(
                    f"⚠️ Couldn't update {user.mention}. The script was off tonight. 🎬",
                    ephemeral=True
                )
        except Exception as e:
            logger.error(f"Error in add command: {e}")
            logger.error(traceback.format_exc())
            await interaction.response.send_message("💥 Something went wrong backstage...", ephemeral=True)

    @app_commands.command(name="minus", description="Subtract balance or xp star from a user")
    @app_commands.describe(
        user="User to subtract values from",
        balance="Balance to subtract",
        xp_star="XP stars to subtract"
    )
    @admin_only()
    async def minus(self, interaction: discord.Interaction, user: discord.User, balance: int = 0, xp_star: int = 0):
        logger.info(f"Admin action 'minus' executed by {interaction.user.name} ({interaction.user.id}) for user {user.id} (balance: -{balance}, xp_star: -{xp_star})")
        try:
            if balance == 0 and xp_star == 0:
                await interaction.response.send_message(
                    f"😅 **{user.mention}, you just avoided an RKO outta nowhere!**\n"
                    f"_But the Viper never sleeps..._ 🐍",
                    ephemeral=False
                )
                return
            
            user_data = await AdminDatabaseService.get_user_data(str(user.id))
            if not user_data:
                await interaction.response.send_message(
                    f"❌ **{user.mention} isn't on the roster!**\n_Nothing to subtract from!_ 🚫",
                    ephemeral=True
                )
                return
            
            result = await AdminDatabaseService.update_user_values(str(user.id), -balance, -xp_star)
            
            if isinstance(result, UpdateResult) and result.modified_count > 0:
                await interaction.response.send_message(
                    f"💀 **Rest In Peace...**\n\n"
                    f"👤 **User:** {user.mention}\n"
                    f"💸 **Balance Removed:** `-{balance}` <:wcoin:1345744175068352543>\n"
                    f"🌑 **XP Stars Removed:** `-{xp_star}` <:xpstar:1345629215088836669>\n\n"
                    f"_They just got **buried** by the Authority!_ 🧱",
                    ephemeral=False
                )
            else:
                await interaction.response.send_message(
                    f"⚠️ Couldn't subtract from {user.mention}. Try again, GM. 🎮",
                    ephemeral=True
                )
        except Exception as e:
            logger.error(f"Error in minus command: {e}")
            logger.error(traceback.format_exc())
            await interaction.response.send_message("💣 A backstage brawl broke the system. Try again later!", ephemeral=True)

    @ban_management_group.command(name="ban", description="Ban a user from using the bot.")
    @app_commands.describe(
        user="The user to ban.",
        reason="The reason for the ban.",
        duration="Ban duration (e.g., '7d', '24h', '30m'). Permanent if not specified."
    )
    @admin_only()
    async def ban_user(self, interaction: discord.Interaction, user: discord.User, reason: Optional[str] = None, duration: Optional[str] = None):
        target_user_id = str(user.id)
        
        # Check if user is already banned
        if await AdminDatabaseService.get_ban_data(target_user_id):
            await interaction.response.send_message(f"⚠️ **{user.display_name}** is already banned.", ephemeral=False)
            return

        expires_at = None
        duration_text = "Permanent"
        if duration:
            try:
                unit = duration[-1].lower()
                value = int(duration[:-1])
                if unit == 'd':
                    expires_at = datetime.now(timezone.utc) + timedelta(days=value)
                    duration_text = f"{value} day(s)"
                elif unit == 'h':
                    expires_at = datetime.now(timezone.utc) + timedelta(hours=value)
                    duration_text = f"{value} hour(s)"
                elif unit == 'm':
                    expires_at = datetime.now(timezone.utc) + timedelta(minutes=value)
                    duration_text = f"{value} minute(s)"
                else:
                    await interaction.response.send_message("Invalid duration format. Use 'd' for days, 'h' for hours, 'm' for minutes.", ephemeral=False)
                    return
            except (ValueError, IndexError):
                await interaction.response.send_message("Invalid duration format. Example: `7d`, `24h`, `30m`.", ephemeral=False)
                return

        ban_record = {
            "user_id": target_user_id,
            "username": user.name,
            "banned_by": str(interaction.user.id),
            "banned_at": datetime.now(timezone.utc),
            "reason": reason,
            "expires_at": expires_at
        }

        await db.bans.insert_one(ban_record)
        banned_users.add(user.id)

        logger.info(f"Admin {interaction.user.name} ({interaction.user.id}) banned user {user.name} ({user.id}). Reason: {reason}, Duration: {duration_text}")

        embed = discord.Embed(
            title="`🚫 User Banned`",
            description=f"**{user.mention} has been banned from using the bot.**",
            color=discord.Color.dark_red()
        )
        embed.add_field(name="Reason", value=reason or "Not specified", inline=False)
        embed.add_field(name="Duration", value=duration_text, inline=False)
        embed.set_footer(text=f"Banned by: {interaction.user.display_name}")

        await interaction.response.send_message(embed=embed)

    @ban_management_group.command(name="unban", description="Unban a user from the bot.")
    @app_commands.describe(user="The user to unban.")
    @admin_only()
    async def unban_user(self, interaction: discord.Interaction, user: discord.User):
        target_user_id = str(user.id)

        ban_record = await AdminDatabaseService.get_ban_data(target_user_id)
        if not ban_record:
            await interaction.response.send_message(f"⚠️ **{user.display_name}** is not currently banned.", ephemeral=False)
            return

        await db.bans.delete_one({"user_id": target_user_id})
        if user.id in banned_users:
            banned_users.remove(user.id)

        logger.info(f"Admin {interaction.user.name} ({interaction.user.id}) unbanned user {user.name} ({user.id}).")

        embed = discord.Embed(
            title="`✅ User Unbanned`",
            description=f"**{user.mention} has been unbanned and can now use the bot again.**",
            color=discord.Color.green()
        )
        embed.set_footer(text=f"Unbanned by: {interaction.user.display_name}")
        await interaction.response.send_message(embed=embed)

    @ban_management_group.command(name="banlist", description="View the list of banned users.")
    @admin_only()
    async def ban_list(self, interaction: discord.Interaction):
        await interaction.response.defer(thinking=True, ephemeral=False)

        all_bans = await AdminDatabaseService.get_all_bans()

        if not all_bans:
            await interaction.followup.send("No users are currently banned.", ephemeral=False)
            return

        embed = discord.Embed(
            title="`🚫 Banned Users List`",
            color=discord.Color.dark_grey()
        )

        description_lines = []
        now = datetime.now(timezone.utc)

        for ban in all_bans:
            user_id = ban.get("user_id")
            username = ban.get("username", "Unknown")
            reason = ban.get("reason") or "No reason specified"
            expires_at = ban.get("expires_at")

            duration_str = "Permanent"
            if expires_at:
                if now > expires_at:
                    # This ban is expired and should be cleaned up, but we'll show it for now
                    duration_str = f"Expired <t:{int(expires_at.timestamp())}:R>"
                else:
                    duration_str = f"Expires <t:{int(expires_at.timestamp())}:R>"

            description_lines.append(
                f"**User:** {username} (`{user_id}`)\n"
                f"**Reason:** {reason}\n"
                f"**Status:** {duration_str}\n"
                f"--------------------"
            )

        embed.description = "\n".join(description_lines)
        await interaction.followup.send(embed=embed, ephemeral=True)

    # ── Announcement System ──────────────────────────────────────────
    announce_group = app_commands.Group(
        name="announce",
        description="Broadcast announcements to all registered users.",
        default_permissions=discord.Permissions(administrator=True)
    )

    # Announcement type config
    ANNOUNCE_TYPES = {
        "update":      {"color": discord.Color.blurple(), "emoji": "📢", "label": "Update"},
        "event":       {"color": discord.Color.gold(),    "emoji": "🎉", "label": "Event"},
        "maintenance": {"color": discord.Color.red(),     "emoji": "🔧", "label": "Maintenance"},
        "giveaway":    {"color": discord.Color.green(),   "emoji": "🎁", "label": "Giveaway"},
    }

    def _build_announcement_embed(
        self,
        title: str,
        message: str,
        announce_type: str,
    ) -> discord.Embed:
        """Build a themed announcement embed."""
        cfg = self.ANNOUNCE_TYPES.get(announce_type, self.ANNOUNCE_TYPES["update"])
        embed = discord.Embed(
            title=f"`{cfg['emoji']} {cfg['label']}: {title}`",
            description=message,
            color=cfg["color"],
            timestamp=datetime.now(timezone.utc),
        )
        embed.set_footer(text="Slam Guru • Official Announcement")
        return embed

    @announce_group.command(name="preview", description="Preview an announcement before sending.")
    @app_commands.describe(
        title="Announcement title",
        message="Announcement message body",
        announce_type="Category of the announcement"
    )
    @app_commands.choices(announce_type=[
        app_commands.Choice(name="📢 Update",      value="update"),
        app_commands.Choice(name="🎉 Event",       value="event"),
        app_commands.Choice(name="🔧 Maintenance", value="maintenance"),
        app_commands.Choice(name="🎁 Giveaway",    value="giveaway"),
    ])
    @admin_only()
    async def announce_preview(
        self,
        interaction: discord.Interaction,
        title: str,
        message: str,
        announce_type: app_commands.Choice[str],
    ):
        logger.info(f"Admin {interaction.user.name} previewing announcement: {title}")
        embed = self._build_announcement_embed(title, message, announce_type.value)
        embed.set_author(name="⚠️ PREVIEW — This has NOT been sent yet")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    async def _try_channel_fallback(
        self,
        user_id: int,
        embed: discord.Embed,
    ) -> bool:
        for guild in self.bot.guilds:
            member = guild.get_member(user_id)
            if not member:
                continue

            # Categorise channels: public text → private text → voice text
            public_text = []
            private_text = []
            voice_text = []

            for ch in guild.channels:
                bot_perms = ch.permissions_for(guild.me)
                if not bot_perms.send_messages:
                    continue

                if isinstance(ch, discord.TextChannel):
                    if ch.overwrites_for(guild.default_role).read_messages is False:
                        private_text.append(ch)
                    else:
                        public_text.append(ch)
                elif isinstance(ch, discord.VoiceChannel) and hasattr(ch, 'send'):
                    voice_text.append(ch)

            # Try in priority order
            for channel in public_text + private_text + voice_text:
                try:
                    await channel.send(
                        content=f"📢 **Announcement for** <@{user_id}>",
                        embed=embed,
                    )
                    return True
                except Exception:
                    continue

        return False

    @announce_group.command(name="send", description="Broadcast a DM announcement to ALL registered users.")
    @app_commands.describe(
        title="Announcement title",
        message="Announcement message body",
        announce_type="Category of the announcement"
    )
    @app_commands.choices(announce_type=[
        app_commands.Choice(name="📢 Update",      value="update"),
        app_commands.Choice(name="🎉 Event",       value="event"),
        app_commands.Choice(name="🔧 Maintenance", value="maintenance"),
        app_commands.Choice(name="🎁 Giveaway",    value="giveaway"),
    ])
    @admin_only()
    async def announce_send(
        self,
        interaction: discord.Interaction,
        title: str,
        message: str,
        announce_type: app_commands.Choice[str],
    ):
        logger.info(f"Admin {interaction.user.name} sending announcement: {title}")
        await interaction.response.defer(thinking=True, ephemeral=False)

        embed = self._build_announcement_embed(title, message, announce_type.value)

        # Fetch all registered user IDs
        cursor = cast(AsyncIOMotorCursor, await db.users.find({}, {"user_id": 1}))
        all_users = await cursor.to_list(length=None)
        total = len(all_users)

        if total == 0:
            await interaction.followup.send("⚠️ No registered users found.", ephemeral=True)
            return

        dm_sent = 0
        channel_sent = 0
        failed_count = 0
        CHUNK_SIZE = 25  # Send a new progress message every N users

        # Per-user report lines for the TXT file
        report_lines: list[str] = []
        report_lines.append(f"{'Username':<32} {'User ID':<22} {'Status'}")
        report_lines.append("-" * 76)

        # Initial progress message
        await interaction.followup.send(
            f"📡 **Starting broadcast to {total} registered users…**",
            ephemeral=False,
        )

        for i, user_doc in enumerate(all_users):
            user_id = user_doc.get("user_id")
            if not user_id:
                failed_count += 1
                report_lines.append(f"{'Unknown':<32} {'N/A':<22} ❌ No user_id in DB")
                continue

            username = "Unknown"
            status = ""

            try:
                user = await self.bot.fetch_user(int(user_id))
                username = str(user)

                # Attempt 1: DM
                try:
                    await user.send(embed=embed)
                    dm_sent += 1
                    status = "✅ DM sent"
                except (discord.Forbidden, discord.HTTPException):
                    # Attempt 2: Channel fallback
                    fallback_ok = await self._try_channel_fallback(int(user_id), embed)
                    if fallback_ok:
                        channel_sent += 1
                        status = "📨 Sent via server channel"
                    else:
                        failed_count += 1
                        status = "❌ DM blocked & no mutual channel found"

            except discord.NotFound:
                failed_count += 1
                status = "❌ User not found on Discord"
            except Exception as e:
                failed_count += 1
                status = f"❌ Error: {e}"
                logger.warning(f"Failed to announce to {user_id}: {e}")

            report_lines.append(f"{username:<32} {str(user_id):<22} {status}")

            # Rate-limit: 0.5s between sends to avoid Discord throttling
            await asyncio.sleep(0.5)

            # Chunk progress: send a NEW message every CHUNK_SIZE users
            if (i + 1) % CHUNK_SIZE == 0 and (i + 1) < total:
                remaining = total - (i + 1)
                total_sent = dm_sent + channel_sent
                await interaction.followup.send(
                    f"📡 **Progress: {i + 1}/{total}**\n"
                    f"✅ DM: `{dm_sent}` | 📨 Channel: `{channel_sent}` | "
                    f"❌ Failed: `{failed_count}` | ⏳ Remaining: `{remaining}`",
                    ephemeral=False,
                )

        # ── Final summary ──
        total_sent = dm_sent + channel_sent
        cfg = self.ANNOUNCE_TYPES.get(announce_type.value, self.ANNOUNCE_TYPES["update"])
        summary_embed = discord.Embed(
            title="`📢 Announcement Delivered`",
            description=(
                f"**Title:** {title}\n"
                f"**Type:** {cfg['emoji']} {cfg['label']}\n\n"
                f"✅ **DM Sent:** `{dm_sent}`\n"
                f"📨 **Channel Fallback:** `{channel_sent}`\n"
                f"❌ **Failed:** `{failed_count}`\n"
                f"📊 **Total Users:** `{total}`"
            ),
            color=discord.Color.green() if failed_count == 0 else discord.Color.orange(),
        )
        summary_embed.set_footer(text=f"Broadcast by {interaction.user.display_name}")

        # ── Generate TXT report ──
        report_content = "\n".join(report_lines)
        txt_file = discord.File(
            fp=io.BytesIO(report_content.encode("utf-8")),
            filename=f"announcement_report_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}.txt",
        )

        await interaction.followup.send(embed=summary_embed, file=txt_file, ephemeral=False)

        # ── Log to database ──
        try:
            await db.announcements.insert_one({
                "title": title,
                "message": message,
                "type": announce_type.value,
                "sent_by": str(interaction.user.id),
                "sent_at": datetime.now(timezone.utc),
                "total_users": total,
                "dm_sent": dm_sent,
                "channel_sent": channel_sent,
                "failed_count": failed_count,
            })
        except Exception as e:
            logger.error(f"Failed to log announcement to DB: {e}")

        logger.info(
            f"Announcement '{title}' by {interaction.user.name}: "
            f"dm={dm_sent}, channel={channel_sent}, failed={failed_count}, total={total}"
        )

    @announce_group.command(name="history", description="View past announcements with delivery stats.")
    @admin_only()
    async def announce_history(self, interaction: discord.Interaction):
        logger.info(f"Admin {interaction.user.name} viewing announcement history")
        await interaction.response.defer(thinking=True, ephemeral=True)

        cursor = cast(
            AsyncIOMotorCursor,
            await db.announcements.find({}, sort=[("sent_at", -1)], limit=5)
        )
        records = await cursor.to_list(length=5)

        if not records:
            await interaction.followup.send("📭 No announcements have been sent yet.", ephemeral=True)
            return

        embed = discord.Embed(
            title="`📋 Announcement History`",
            color=discord.Color.blurple(),
        )

        for rec in records:
            cfg = self.ANNOUNCE_TYPES.get(rec.get("type", "update"), self.ANNOUNCE_TYPES["update"])
            sent_at = rec.get("sent_at")
            timestamp_str = f"<t:{int(sent_at.timestamp())}:R>" if sent_at else "Unknown"
            embed.add_field(
                name=f"{cfg['emoji']} {rec.get('title', 'Untitled')}",
                value=(
                    f"**Type:** {cfg['label']}\n"
                    f"**When:** {timestamp_str}\n"
                    f"✅ `{rec.get('dm_sent', rec.get('sent_count', 0))}` DM · "
                    f"📨 `{rec.get('channel_sent', 0)}` channel · "
                    f"❌ `{rec.get('failed_count', 0)}` failed · "
                    f"📊 `{rec.get('total_users', 0)}` total"
                ),
                inline=False,
            )

        await interaction.followup.send(embed=embed, ephemeral=True)

async def setup(bot: "WweBot"):
    await bot.add_cog(Admin(bot))
    logger.info("Admin cog loaded successfully")