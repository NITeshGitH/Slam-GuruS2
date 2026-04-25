import discord
from discord.ext import commands, tasks
from discord import app_commands
import logging
import random
import asyncio
import re
from typing import cast, Optional
from motor.motor_asyncio import AsyncIOMotorLatentCommandCursor, AsyncIOMotorCursor
from datetime import datetime, timezone, timedelta

from db import db
from config import check_rate_limit, HOME_GUILD_ID, SUPPORT_SERVER_LINK
from utilss.checks import check_maintenance
from utilss.ring_config_manager import ring_config
from utilss.activity import UserActivity
from .gameplay_pve import RingBattleHandler
from .gameplay_utils import CardSelectView

logger = logging.getLogger(__name__)

COMMAND_COOLDOWN = 30

LEAGUES = [
    {"name": "Unranked", "min_trophies": 0, "max_trophies": 399, "icon_url": "https://raw.githubusercontent.com/WrestGit/Trophies/refs/heads/main/UNRANKED.png"},
    {"name": "Bronze III", "min_trophies": 400, "max_trophies": 499, "icon_url": "https://raw.githubusercontent.com/WrestGit/Trophies/refs/heads/main/Bronze%20III.png"},
    {"name": "Bronze II", "min_trophies": 500, "max_trophies": 599, "icon_url": "https://raw.githubusercontent.com/WrestGit/Trophies/refs/heads/main/Bronze%20II.png"},
    {"name": "Bronze I", "min_trophies": 600, "max_trophies": 799, "icon_url": "https://raw.githubusercontent.com/WrestGit/Trophies/refs/heads/main/Bronze%20I.png"},
    {"name": "Silver III", "min_trophies": 800, "max_trophies": 999, "icon_url": "https://raw.githubusercontent.com/WrestGit/Trophies/refs/heads/main/Silver%20III.png"},
    {"name": "Silver II", "min_trophies": 1000, "max_trophies": 1199, "icon_url": "https://raw.githubusercontent.com/WrestGit/Trophies/refs/heads/main/Silver%20II.png"},
    {"name": "Silver I", "min_trophies": 1200, "max_trophies": 1399, "icon_url": "https://raw.githubusercontent.com/WrestGit/Trophies/refs/heads/main/Silver%20I.png"},
    {"name": "Gold III", "min_trophies": 1400, "max_trophies": 1599, "icon_url": "https://raw.githubusercontent.com/WrestGit/Trophies/refs/heads/main/Gold%20III.png"},
    {"name": "Gold II", "min_trophies": 1600, "max_trophies": 1799, "icon_url": "https://raw.githubusercontent.com/WrestGit/Trophies/refs/heads/main/Gold%20II.png"},
    {"name": "Gold I", "min_trophies": 1800, "max_trophies": 1999, "icon_url": "https://raw.githubusercontent.com/WrestGit/Trophies/refs/heads/main/Gold%20I.png"},
    {"name": "Crystal III", "min_trophies": 2000, "max_trophies": 2199, "icon_url": "https://raw.githubusercontent.com/WrestGit/Trophies/refs/heads/main/Crystal%20III.png"},
    {"name": "Crystal II", "min_trophies": 2200, "max_trophies": 2399, "icon_url": "https://raw.githubusercontent.com/WrestGit/Trophies/refs/heads/main/Crystal%20II.png"},
    {"name": "Crystal I", "min_trophies": 2400, "max_trophies": 2599, "icon_url": "https://raw.githubusercontent.com/WrestGit/Trophies/refs/heads/main/Crystal%20I.png"},
    {"name": "Master III", "min_trophies": 2600, "max_trophies": 2799, "icon_url": "https://raw.githubusercontent.com/WrestGit/Trophies/refs/heads/main/Master%20III.png"},
    {"name": "Master II", "min_trophies": 2800, "max_trophies": 2999, "icon_url": "https://raw.githubusercontent.com/WrestGit/Trophies/refs/heads/main/Master%20II.png"},
    {"name": "Master I", "min_trophies": 3000, "max_trophies": 3199, "icon_url": "https://raw.githubusercontent.com/WrestGit/Trophies/refs/heads/main/Master%20I.png"},
    {"name": "Champion III", "min_trophies": 3200, "max_trophies": 3499, "icon_url": "https://raw.githubusercontent.com/WrestGit/Trophies/refs/heads/main/Champion%20III.png"},
    {"name": "Champion II", "min_trophies": 3500, "max_trophies": 3799, "icon_url": "https://raw.githubusercontent.com/WrestGit/Trophies/refs/heads/main/Champion%20II.png"},
    {"name": "Champion I", "min_trophies": 3800, "max_trophies": 4099, "icon_url": "https://raw.githubusercontent.com/WrestGit/Trophies/refs/heads/main/Champion%20I.png"},
    {"name": "Titan III", "min_trophies": 4100, "max_trophies": 4399, "icon_url": "https://raw.githubusercontent.com/WrestGit/Trophies/refs/heads/main/Titan%20III.png"},
    {"name": "Titan II", "min_trophies": 4400, "max_trophies": 4699, "icon_url": "https://raw.githubusercontent.com/WrestGit/Trophies/refs/heads/main/Titan%20II.png"},
    {"name": "Titan I", "min_trophies": 4700, "max_trophies": 4999, "icon_url": "https://raw.githubusercontent.com/WrestGit/Trophies/refs/heads/main/Titan%20I.png"},
    {"name": "Legend", "min_trophies": 5000, "max_trophies": float('inf'), "icon_url": "https://raw.githubusercontent.com/WrestGit/Trophies/refs/heads/main/LEGEND.png"},
]

def get_league_info(trophies):
    for league in reversed(LEAGUES):
        if trophies >= league["min_trophies"]:
            return {"name": league["name"], "icon_url": league["icon_url"]}
    return {"name": "Unranked", "icon_url": "https://raw.githubusercontent.com/WrestGit/Trophies/refs/heads/main/UNRANKED.png"}

class Ring(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        """Start the background reminder loops when the cog is loaded."""
        self.daily_reset_reminder_loop.start()
        self.inactivity_reminder_loop.start()
        logger.info("Daily reset reminder loop started")
        logger.info("Inactivity reminder loop started")

    async def cog_unload(self):
        """Stop the background reminder loops when the cog is unloaded."""
        self.daily_reset_reminder_loop.cancel()
        self.inactivity_reminder_loop.cancel()
        logger.info("Daily reset reminder loop stopped")
        logger.info("Inactivity reminder loop stopped")

    async def _try_channel_fallback(
        self,
        user_id: int,
        embed: discord.Embed,
    ) -> bool:
        """Try to send an embed to a user via a mutual server channel when DMs fail."""
        for guild in self.bot.guilds:
            member = guild.get_member(user_id)
            if not member:
                continue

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

            for channel in public_text + private_text + voice_text:
                try:
                    await channel.send(
                        content=f"🥊 **Ring Notification for** <@{user_id}>",
                        embed=embed,
                    )
                    return True
                except Exception:
                    continue

        return False

    async def _schedule_cooldown_dm(self, user_id: str, discord_user_id: int, cooldown_seconds: int, cooldown_end_time: datetime):
        try:
            await asyncio.sleep(cooldown_seconds)

            user_data = await db.users.find_one({"user_id": user_id})
            if not user_data or not isinstance(user_data, dict):
                return
            current_next_ring = user_data.get("next_ring_time")
            if isinstance(current_next_ring, datetime):
                if current_next_ring.tzinfo is None:
                    current_next_ring = current_next_ring.replace(tzinfo=timezone.utc)
                if current_next_ring > cooldown_end_time:
                    return  

            today = datetime.now(timezone.utc).date()
            last_match_date_str = user_data.get("last_ring_match_date")
            matches_today = 0
            if last_match_date_str:
                try:
                    last_match_date = datetime.fromisoformat(last_match_date_str).date()
                    if last_match_date == today:
                        matches_today = user_data.get("ring_matches_today", 0)
                except (ValueError, TypeError):
                    pass

            daily_limit = 6
            if matches_today >= daily_limit:
                return  # Daily limit reached — no DM

            remaining = daily_limit - matches_today

            # Send the DM
            user = self.bot.get_user(discord_user_id) or await self.bot.fetch_user(discord_user_id)
            embed = discord.Embed(
                title="`🥊 Ring Cooldown Over!`",
                description=(
                    f"Your ring cooldown has ended! You have **{remaining}** ring match(es) remaining today.\n\n"
                    f"Use `/ring` to jump back into the action!"
                ),
                color=discord.Color.from_rgb(46, 204, 113)
            )
            embed.set_footer(text="Slam Guru • Ring Match")
            await user.send(embed=embed)
            logger.info(f"Sent ring cooldown DM to user {user_id} ({remaining} matches remaining)")

        except discord.Forbidden:
            logger.debug(f"Cannot DM user {user_id} — DMs are disabled or bot is blocked")
        except discord.NotFound:
            logger.debug(f"Cannot DM user {user_id} — user not found")
        except asyncio.CancelledError:
            pass  # Task canceled (e.g. bot shutdown) — expected
        except Exception as e:
            logger.error(f"Error in cooldown DM for user {user_id}: {e}", exc_info=True)

    async def _schedule_daily_reset_dm(self, user_id: str, discord_user_id: int, reset_time: datetime):
        """Schedule a DM to be sent when this user's daily ring matches reset (per-user, once per reset)."""
        try:
            # Ensure the scheduled reset time is timezone-aware UTC
            if reset_time.tzinfo is None:
                reset_time = reset_time.replace(tzinfo=timezone.utc)

            now = datetime.now(timezone.utc)
            seconds_until_reset = (reset_time - now).total_seconds()
            if seconds_until_reset <= 0:
                return

            await asyncio.sleep(seconds_until_reset)

            # Re-fetch user data to get current state at reset time
            user_data = await db.users.find_one({"user_id": user_id})
            if not user_data or not isinstance(user_data, dict):
                return

            # If a newer daily reset has been scheduled, skip this stale task
            current_reset = user_data.get("next_daily_reset_time")
            if isinstance(current_reset, datetime):
                if current_reset.tzinfo is None:
                    current_reset = current_reset.replace(tzinfo=timezone.utc)
                if current_reset > reset_time:
                    return

            daily_limit = 6
            trophies = user_data.get("trophies", 0)
            league_info = get_league_info(trophies)

            user = self.bot.get_user(discord_user_id) or await self.bot.fetch_user(discord_user_id)

            embed = discord.Embed(
                title="`🌅 Daily Ring Reset!`",
                description=(
                    f"A new day has dawned in the arena! Your daily ring matches have been **refreshed**.\n\n"
                    f"🥊 **{daily_limit}** fresh matches are waiting for you!\n"
                    f"🏆 Current Trophies: **{trophies}**\n"
                    f"🎖️ League: **{league_info['name']}**\n\n"
                    f"Step into the ring and climb the ranks — use `/ring` to start battling!"
                ),
                color=discord.Color.from_rgb(245, 166, 35)
            )
            embed.set_thumbnail(url=league_info['icon_url'])
            embed.set_footer(text="Slam Guru • Daily Reset • New day, new battles!")

            try:
                await user.send(embed=embed)
                logger.info(f"Sent daily reset DM to user {user_id}")
            except discord.NotFound:
                logger.debug(f"Cannot notify user {user_id} — user not found")
            except (discord.Forbidden, discord.HTTPException):
                # DM failed — try channel fallback
                fallback_ok = await self._try_channel_fallback(discord_user_id, embed)
                if fallback_ok:
                    logger.info(f"Sent daily reset via channel fallback to user {user_id}")
                else:
                    logger.debug(f"Cannot notify user {user_id} — DM blocked & no mutual channel found")
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"Error in daily reset DM for user {user_id}: {e}", exc_info=True)

    @tasks.loop(hours=1)
    async def daily_reset_reminder_loop(self):
        """Background task that reminds ALL ring users when their daily matches reset,
        regardless of whether they used /ring that day."""
        try:
            today = datetime.now(timezone.utc).date()
            today_iso = today.isoformat()

            # Find users who have used ring before but whose last match date is before today
            # AND who haven't been reminded today yet
            cursor = cast(AsyncIOMotorCursor, await db.users.find(
                {
                    "last_ring_match_date": {"$exists": True, "$ne": today_iso},
                    "$or": [
                        {"last_reset_reminder_date": {"$exists": False}},
                        {"last_reset_reminder_date": {"$ne": today_iso}},
                    ],
                },
                {"user_id": 1, "trophies": 1},
            ))

            reminded = 0
            async for user_doc in cursor:
                user_id = user_doc.get("user_id")
                if not user_id:
                    continue

                discord_user_id = int(user_id)
                trophies = user_doc.get("trophies", 0)
                league_info = get_league_info(trophies)
                daily_limit = 6

                embed = discord.Embed(
                    title="`🌅 Daily Ring Reset!`",
                    description=(
                        f"A new day has dawned in the arena! Your daily ring matches have been **refreshed**.\n\n"
                        f"🥊 **{daily_limit}** fresh matches are waiting for you!\n"
                        f"🏆 Current Trophies: **{trophies}**\n"
                        f"🎖️ League: **{league_info['name']}**\n\n"
                        f"Step into the ring and climb the ranks — use `/ring` to start battling!"
                    ),
                    color=discord.Color.from_rgb(245, 166, 35),
                )
                embed.set_thumbnail(url=league_info["icon_url"])
                embed.set_footer(text="Slam Guru • Daily Reset • New day, new battles!")

                sent = False
                try:
                    user = self.bot.get_user(discord_user_id) or await self.bot.fetch_user(discord_user_id)
                    await user.send(embed=embed)
                    sent = True
                    logger.info(f"Sent daily reset reminder DM to user {user_id}")
                except discord.NotFound:
                    logger.debug(f"Cannot remind user {user_id} — user not found on Discord")
                except (discord.Forbidden, discord.HTTPException):
                    # DM failed — try channel fallback
                    fallback_ok = await self._try_channel_fallback(discord_user_id, embed)
                    if fallback_ok:
                        sent = True
                        logger.info(f"Sent daily reset reminder via channel fallback to user {user_id}")
                    else:
                        logger.debug(f"Cannot remind user {user_id} — DM blocked & no mutual channel found")

                # Mark as reminded today regardless of send success to avoid retrying constantly
                if sent:
                    await db.users.update_one(
                        {"user_id": user_id},
                        {"$set": {"last_reset_reminder_date": today_iso}},
                    )
                    reminded += 1

                # Rate-limit: small delay between users
                await asyncio.sleep(0.5)

            if reminded > 0:
                logger.info(f"Daily reset reminder loop: reminded {reminded} user(s)")

        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"Error in daily reset reminder loop: {e}", exc_info=True)

    @daily_reset_reminder_loop.before_loop
    async def before_daily_reset_reminder_loop(self):
        """Wait until the bot is ready before starting the reminder loop."""
        await self.bot.wait_until_ready()
        logger.info("Daily reset reminder loop is ready")

    @tasks.loop(hours=24)
    async def inactivity_reminder_loop(self):
        """Background task that DMs users who haven't played ring in 3+ days."""
        try:
            cutoff_date = (datetime.now(timezone.utc) - timedelta(days=3)).date().isoformat()
            today_iso = datetime.now(timezone.utc).date().isoformat()

            # Find users who have played ring before but not in the last 3 days,
            # and haven't been reminded today yet
            cursor = cast(AsyncIOMotorCursor, await db.users.find(
                {
                    "last_ring_match_date": {"$exists": True, "$lt": cutoff_date},
                    "$or": [
                        {"last_inactivity_reminder_date": {"$exists": False}},
                        {"last_inactivity_reminder_date": {"$ne": today_iso}},
                    ],
                },
                {"user_id": 1, "trophies": 1, "last_ring_match_date": 1},
            ))

            reminded = 0
            async for user_doc in cursor:
                user_id = user_doc.get("user_id")
                if not user_id:
                    continue

                discord_user_id = int(user_id)
                trophies = user_doc.get("trophies", 0)
                league_info = get_league_info(trophies)

                last_played = user_doc.get("last_ring_match_date", "a while ago")

                embed = discord.Embed(
                    title="`🔔 We Miss You in the Ring!`",
                    description=(
                        f"Hey champion! You haven't stepped into the ring since **{last_played}**.\n\n"
                        f"🏆 Your Trophies: **{trophies}**\n"
                        f"🎖️ League: **{league_info['name']}**\n\n"
                        f"Your rivals are climbing the ranks — don't let them pass you!\n"
                        f"Use `/ring` to defend your position and earn more trophies!"
                    ),
                    color=discord.Color.from_rgb(255, 165, 0),
                )
                embed.set_thumbnail(url=league_info["icon_url"])
                embed.set_footer(text="Slam Guru • Come back to the arena!")

                sent = False
                try:
                    user = self.bot.get_user(discord_user_id) or await self.bot.fetch_user(discord_user_id)
                    await user.send(embed=embed)
                    sent = True
                    logger.info(f"Sent inactivity reminder DM to user {user_id}")
                except discord.NotFound:
                    logger.debug(f"Cannot remind user {user_id} — user not found on Discord")
                except (discord.Forbidden, discord.HTTPException):
                    fallback_ok = await self._try_channel_fallback(discord_user_id, embed)
                    if fallback_ok:
                        sent = True
                        logger.info(f"Sent inactivity reminder via channel fallback to user {user_id}")
                    else:
                        logger.debug(f"Cannot remind user {user_id} — DM blocked & no mutual channel found")

                if sent:
                    await db.users.update_one(
                        {"user_id": user_id},
                        {"$set": {"last_inactivity_reminder_date": today_iso}},
                    )
                    reminded += 1

                # Rate-limit between users
                await asyncio.sleep(0.5)

            if reminded > 0:
                logger.info(f"Inactivity reminder loop: reminded {reminded} user(s)")

        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"Error in inactivity reminder loop: {e}", exc_info=True)

    @inactivity_reminder_loop.before_loop
    async def before_inactivity_reminder_loop(self):
        """Wait until the bot is ready before starting the inactivity reminder loop."""
        await self.bot.wait_until_ready()
        logger.info("Inactivity reminder loop is ready")


    def get_highest_ovr_card(self, cards):
        if not cards:
            return None
        return max(cards, key=lambda c: c.get('ovr', 0))

    async def find_opponent(self, user_id): # type: ignore
        pipeline = [
            {"$match": {
                "user_id": {"$ne": user_id}
            }},
            {"$sample": {"size": 1}}
        ]
        cursor = cast(AsyncIOMotorLatentCommandCursor, await db.users.aggregate(pipeline))
        opponents = await cursor.to_list(1)
        return opponents[0] if opponents else None

    def create_progress_bar(self, current, maximum, length=10):
        filled = int((current / maximum) * length)
        filled = max(0, min(length, filled))
        
        if current <= 0:
            return "🟥" * length
        elif filled >= length * 0.7:
            return "🟩" * filled + "⬛" * (length - filled)
        elif filled >= length * 0.4:
            return "🟨" * filled + "⬛" * (length - filled)
        else:
            return "🟥" * filled + "⬛" * (length - filled)

    async def display_enhanced_battle_logs(self, interaction: discord.Interaction, round_logs, fighter1_name, fighter2_name, handler):
        current_round_data = {
            "round_num": 0, "actions": [], "lockup": None,
            "damage": [], "commentary": [], "status": None
        }
        rounds_data = []

        for log in round_logs:
            if log.startswith("**Initial Status"):
                current_round_data["status"] = log
                rounds_data.append(current_round_data.copy())
                current_round_data = {"round_num": 0, "actions": [], "lockup": None, "damage": [], "commentary": [], "status": None}
            elif log.startswith("**Round"):
                if current_round_data["round_num"] > 0:
                    rounds_data.append(current_round_data.copy())
                try:
                    round_num = int(log.split("**Round ")[1].split("**")[0])
                except (IndexError, ValueError):
                    round_num = 0
                current_round_data = {"round_num": round_num, "actions": [], "lockup": None, "damage": [], "commentary": [], "status": None}
            elif "chooses" in log:
                current_round_data["actions"].append(log)
            elif "lock-up" in log or "Collision" in log or "Uneventful" in log:
                current_round_data["lockup"] = log
            elif "dmg!" in log:
                current_round_data["damage"].append(log)
            elif log.startswith("**Status after"):
                current_round_data["status"] = log
            elif "WINNER" in log or "TIME LIMIT" in log:
                current_round_data["status"] = log
            elif log.strip():
                current_round_data["commentary"].append(log)

        if current_round_data["round_num"] > 0 or current_round_data.get("status"):
            rounds_data.append(current_round_data)

        def _hp_bar(hp, max_hp, length=10):
            pct = max(0, hp) / max(1, max_hp)
            filled = int(pct * length)
            if pct > 0.6:
                return "🟩" * filled + "⬛" * (length - filled)
            elif pct > 0.3:
                return "🟨" * filled + "⬛" * (length - filled)
            else:
                return ("🟥" * max(1, filled) + "⬛" * (length - filled)) if hp > 0 else "🟥" * length

        def _stm_bar(stm, length=8):
            filled = max(0, min(length, int((stm / 100) * length)))
            return "🟩" * filled + "⬛" * (length - filled)

        def _parse_status_line(line):
            hp_m = re.search(r'HP `[^`]*` (\d+)', line)
            stm_m = re.search(r'STM `[^`]*` (\d+)', line)
            mom_m = re.search(r'MOM `(🔥*)', line)
            hp = int(hp_m.group(1)) if hp_m else 0
            stm = int(stm_m.group(1)) if stm_m else 0
            mom = len(mom_m.group(1)) if mom_m else 0
            return hp, stm, mom

        batch_size = 3
        for i in range(0, len(rounds_data), batch_size):
            batch = rounds_data[i:i+batch_size]
            try:
                batch_message = None
                for round_index, round_data in enumerate(batch):
                    embed = discord.Embed(
                        title=f"`🥊 Ring Match: {fighter1_name} vs. {fighter2_name}`",
                        color=discord.Color.from_rgb(220, 20, 60),
                        timestamp=datetime.now(timezone.utc)
                    )

                    for idx in range(round_index + 1):
                        current_round = batch[idx]
                        field_name = ""
                        field_value = ""

                        if current_round["round_num"] == 0 and current_round.get("status"):
                            f1, f2 = handler.fighter1, handler.fighter2
                            max1, max2 = f1.max_health, f2.max_health
                            bar1_hp = _hp_bar(max1, max1)
                            bar2_hp = _hp_bar(max2, max2)
                            stm1_bar = _stm_bar(100)
                            stm2_bar = _stm_bar(100)
                            field_name = "`⚔️ Initial Status`"
                            field_value = (
                                f"**{fighter1_name}**\n"
                                f"`❤️ HP: {max1}/{max1} {bar1_hp}`\n"
                                f"`⚡ Stamina: 100/100 {stm1_bar}`\n"
                                f"`🔥 Momentum: 0`\n\n"
                                f"**{fighter2_name}**\n"
                                f"`❤️ HP: {max2}/{max2} {bar2_hp}`\n"
                                f"`⚡ Stamina: 100/100 {stm2_bar}`\n"
                                f"`🔥 Momentum: 0`"
                            )

                        elif current_round["round_num"] > 0:
                            round_text = ""
                            for line in current_round["commentary"]:
                                round_text += f"{line}\n"
                            if current_round["commentary"]:
                                round_text += "\n"
                            for action in current_round["actions"]:
                                cleaned = action.replace("`", "**").replace("chooses", "➜")
                                round_text += f"{cleaned}\n"
                            if current_round["lockup"]:
                                lockup = current_round["lockup"]
                                prefix = "✅" if "wins" in lockup else "💥"
                                round_text += f"\n{prefix} {lockup}\n"
                            if current_round["damage"]:
                                round_text += "\n"
                                for dmg in current_round["damage"]:
                                    round_text += f"💢 {dmg}\n"
                            if current_round["status"] and "Status after" in current_round["status"]:
                                status_lines = current_round["status"].split("\n")
                                round_text += "\n`📊 Status:`\n"
                                for sl in status_lines[1:]:
                                    sl = sl.strip()
                                    if not sl:
                                        continue
                                    try:
                                        name_part = sl.split("`")[1] if sl.startswith("`") else sl.split(":")[0].strip("`").strip()
                                        hp, stm, mom = _parse_status_line(sl)
                                        bar = _hp_bar(hp, handler.fighter1.max_health if name_part in fighter1_name else handler.fighter2.max_health)
                                        round_text += f"`{name_part}: ❤️:{hp} {bar}|⚡:{stm}|🔥:{mom}`\n"
                                    except Exception:
                                        round_text += f"`{sl}`\n"
                                if "WINNER" not in str(current_round.get("status", "")) and "TIME LIMIT" not in str(current_round.get("status", "")):
                                    round_text += "`----------------------------------------------`"
                            field_name = f"`🔔 Round {current_round['round_num']}`"
                            field_value = round_text

                        if field_name and field_value:
                            embed.add_field(name=field_name, value=field_value[:1024], inline=False)

                        if current_round.get("status") and ("WINNER" in current_round["status"] or "TIME LIMIT" in current_round["status"]):
                            winner_text = current_round["status"]
                            if "WINNER" in winner_text:
                                try:
                                    winner_name = winner_text.split("WINNER: ")[1].replace("**", "").strip()
                                except IndexError:
                                    winner_name = winner_text
                                embed.add_field(name="`🏆 Match Result`", value=f"**{winner_name}** has won the match!", inline=False)
                            else:
                                embed.add_field(name="`⏰ Match Result`", value="The match has ended due to time limit!", inline=False)

                    if batch[0]["round_num"] == 0:
                        embed.set_footer(text="Ring Match • Opening Bell")
                    else:
                        embed.set_footer(text=f"Ring Match • Round {batch[0]['round_num']}")

                    channel = cast(discord.TextChannel, interaction.channel)
                    if round_index == 0:
                        batch_message = await channel.send(embed=embed)
                    else:
                        if batch_message:
                            await batch_message.edit(embed=embed)
                    if round_index < len(batch) - 1:
                        await asyncio.sleep(2)

                if i + batch_size < len(rounds_data):
                    await asyncio.sleep(2)
            except Exception as e:
                logger.error(f"Error displaying battle logs for batch starting at round {batch[0]['round_num']}: {e}", exc_info=True)
                try:
                    channel = cast(discord.TextChannel, interaction.channel)
                    await channel.send("An error occurred while displaying match results.")
                except discord.HTTPException:
                    pass
    async def calculate_trophy_change(self, is_win, user_ovr, opponent_ovr):
        """Calculate trophy change using database configuration."""
        return await ring_config.calculate_trophy_change(is_win, user_ovr, opponent_ovr) 


    @app_commands.command(name="ring", description="Enter the ring for a solo PvE match to earn trophies and climb the leagues.")
    @check_maintenance()
    async def ring(self, interaction: discord.Interaction):
        if not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message(
                "This command can only be used in text channels.",
                ephemeral=True
            )
            return
        
        await interaction.response.defer(thinking=True)
        user_id = str(interaction.user.id)

        if not await check_rate_limit(user_id, "ring", 1, COMMAND_COOLDOWN):
            await interaction.followup.send(
                f"You're using the /ring command too frequently. Please wait before trying again.",
                ephemeral=True
            )
            return

        try:
            user_data = await db.users.find_one({"user_id": user_id})

            # --- Persistent Cooldown Check ---
            if isinstance(user_data, dict) and "next_ring_time" in user_data:
                next_ring_time = user_data["next_ring_time"]
                if isinstance(next_ring_time, datetime):
                    if next_ring_time.tzinfo is None:
                        next_ring_time = next_ring_time.replace(tzinfo=timezone.utc)
                if isinstance(next_ring_time, datetime) and datetime.now(timezone.utc) < next_ring_time: # type: ignore
                    ready_time = int(next_ring_time.timestamp())
                    await interaction.followup.send(
                        f"You're on cooldown! Your next ring match is available <t:{ready_time}:R>.",
                        ephemeral=True
                    )
                    return
            
            update_payload = {}

            if not user_data:
                await interaction.followup.send("You don't have an account yet. Use `/reset` to start your journey!", ephemeral=True)
                return
            user_cards_list = user_data.get("cards", []) if isinstance(user_data, dict) else []

            today = datetime.now(timezone.utc).date()
            last_match_date = None
            matches_today = 0
            if isinstance(user_data, dict):
                last_match_date_str = user_data.get("last_ring_match_date")
                last_match_date = datetime.fromisoformat(last_match_date_str).date() if last_match_date_str else None
                if last_match_date == today:
                    matches_today = user_data.get("ring_matches_today", 0)

            if last_match_date != today:
                matches_today = 1
                update_payload["$set"] = {"last_ring_match_date": today.isoformat(), "ring_matches_today": 1}
            else:
                update_payload["$set"] = {"last_ring_match_date": today.isoformat()}
                update_payload["$inc"] = {"ring_matches_today": 1}

            daily_limit = 6
            if matches_today >= daily_limit:
                await interaction.followup.send(f"You have already played your {daily_limit} ring matches for today. Please come back tomorrow!", ephemeral=True)
                return

            if len(user_cards_list) < 3:
                await interaction.followup.send(f"You need at least 3 cards in your inventory to participate in a ring match. You currently have {len(user_cards_list)}.", ephemeral=True)
                return

            card_select_view = CardSelectView(user_cards_list, user_id)
            select_msg: discord.WebhookMessage | None = await interaction.followup.send(
                f"{interaction.user.mention}, select your champion for the ring match:",
                view=card_select_view
            )
            if select_msg is None:
                await interaction.followup.send("Failed to send card selection message. Please try again.", ephemeral=True)
                return
            card_select_view.message = select_msg
            await card_select_view.wait()
            user_card = card_select_view.selected_card

            if not user_card:
                await interaction.edit_original_response(content="Ring match canceled because you did not select a wrestler.", view=None)
                
                try:
                    next_ring_cooldown_time = datetime.now(timezone.utc) + timedelta(seconds=1800)
                    update_payload.setdefault("$set", {})["next_ring_time"] = next_ring_cooldown_time

                    # Schedule daily reset DM
                    now_cancel = datetime.now(timezone.utc)
                    next_midnight_cancel = (now_cancel + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
                    current_reset_cancel = user_data.get("next_daily_reset_time") if isinstance(user_data, dict) else None
                    already_scheduled_cancel = False
                    if isinstance(current_reset_cancel, datetime):
                        if current_reset_cancel.tzinfo is None:
                            current_reset_cancel = current_reset_cancel.replace(tzinfo=timezone.utc)
                        already_scheduled_cancel = current_reset_cancel >= next_midnight_cancel
                    if not already_scheduled_cancel:
                        update_payload.setdefault("$set", {})["next_daily_reset_time"] = next_midnight_cancel
                        asyncio.create_task(self._schedule_daily_reset_dm(user_id, interaction.user.id, next_midnight_cancel))

                    await db.users.update_one({"user_id": user_id}, update_payload, upsert=True)
                    asyncio.create_task(self._schedule_cooldown_dm(user_id, interaction.user.id, 1800, next_ring_cooldown_time))
                except Exception as e:
                    logger.error(f"Failed to set next_ring_time for user {user_id} (no card selected): {e}", exc_info=True)
                return

            try:
                if select_msg:
                    selection_embed = discord.Embed(
                        title="`Champion Selected!`",
                        description=f"You have chosen **{user_card['player_name']}** to enter the ring!",
                        color=discord.Color.blue()
                    )
                    selection_embed.set_thumbnail(url=user_card.get('card_image_url'))
                    selection_embed.add_field(name="OVR", value=user_card.get('ovr', 0), inline=True)
                    selection_embed.add_field(name="Style", value=user_card.get('style', 'N/A'), inline=True)
                    selection_embed.set_footer(text="Finding a worthy opponent...")
                    await interaction.edit_original_response(content=None, embed=selection_embed, view=None)
                    
                    try:
                        next_ring_cooldown_time = datetime.now(timezone.utc) + timedelta(seconds=1800)
                        update_payload.setdefault("$set", {})["next_ring_time"] = next_ring_cooldown_time
                        asyncio.create_task(self._schedule_cooldown_dm(user_id, interaction.user.id, 1800, next_ring_cooldown_time))
                    except Exception as e:
                        logger.error(f"Failed to set next_ring_time for user {user_id}: {e}", exc_info=True)
            except (discord.HTTPException, discord.NotFound) as e:
                try:
                    logger.warning(
                        f"Could not edit original response to show selection embed for user {user_id}: {e}",
                        exc_info=True
                    )
                except Exception:
                    pass

            moves_count = sum(1 for move in user_card.get('moves', []) if move)
            if moves_count < 3:
                penalty = await ring_config.get_penalty_trophies()
                current_trophies = user_data.get("trophies", 0) if isinstance(user_data, dict) else 0
                new_trophies = max(0, current_trophies - penalty)
                
                update_payload.setdefault("$set", {})["trophies"] = new_trophies # type: ignore

                # Schedule daily reset DM
                now_penalty = datetime.now(timezone.utc)
                next_midnight_penalty = (now_penalty + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
                current_reset_penalty = user_data.get("next_daily_reset_time") if isinstance(user_data, dict) else None
                already_scheduled_penalty = False
                if isinstance(current_reset_penalty, datetime):
                    if current_reset_penalty.tzinfo is None:
                        current_reset_penalty = current_reset_penalty.replace(tzinfo=timezone.utc)
                    already_scheduled_penalty = current_reset_penalty >= next_midnight_penalty
                if not already_scheduled_penalty:
                    update_payload.setdefault("$set", {})["next_daily_reset_time"] = next_midnight_penalty
                    asyncio.create_task(self._schedule_daily_reset_dm(user_id, interaction.user.id, next_midnight_penalty))

                await db.users.update_one({"user_id": user_id}, update_payload)

                penalty_embed = discord.Embed(
                    title="`Match Terminated: Invalid Card`",
                    description=f"Your champion, **{user_card['player_name']}**, needs at least 3 moves trained to battle in the ring! Use `/train`.",
                    color=discord.Color.magenta()
                )
                penalty_embed.add_field(name="Penalty", value=f"You have lost **{penalty}** trophies for failing to field a valid competitor.")
                penalty_embed.add_field(name="Trophy Update", value=f"Old: {current_trophies} 🏆\nNew: **{new_trophies}** 🏆")
                
                await interaction.followup.send(embed=penalty_embed)
                return

            opponent_data = None
            opponent_card = None
            
            await asyncio.sleep(2)

            for _ in range(5):
                potential_opponent_data = await self.find_opponent(user_id)
                if not potential_opponent_data:
                    continue
                opponent_cards_list = potential_opponent_data.get("cards", [])
                if len(opponent_cards_list) < 3:
                    continue
                potential_opponent_card = self.get_highest_ovr_card(opponent_cards_list)
                if not potential_opponent_card:
                    continue

                opponent_moves_count = sum(1 for move in potential_opponent_card.get('moves', []) if move)
                if opponent_moves_count >= 3:
                    opponent_data = potential_opponent_data
                    opponent_card = potential_opponent_card
                    break

            if not opponent_data or not opponent_card:
                reward = await ring_config.get_auto_win_trophies()
                current_trophies = user_data.get("trophies", 0) if isinstance(user_data, dict) else 0
                old_league_info = get_league_info(current_trophies)
                new_trophies = current_trophies + reward
                new_league_info = get_league_info(new_trophies)

                milestone_reward = 0
                promotion_message = ""
                if new_league_info['name'] != old_league_info['name'] and new_trophies > current_trophies:
                    if isinstance(user_data, dict) and new_league_info['name'] not in user_data.get("leagues_unlocked", []):
                        milestone_reward = 10000
                        promotion_message = f"Congratulations on your promotion to {new_league_info['name']}!"

                update_payload.setdefault("$set", {})["trophies"] = new_trophies # type: ignore
                
                if milestone_reward > 0:
                    update_payload.setdefault("$inc", {})["balance"] = milestone_reward
                    update_payload["$addToSet"] = {"leagues_unlocked": new_league_info['name']}

                # Schedule daily reset DM for auto-win path
                now_aw = datetime.now(timezone.utc)
                next_midnight_aw = (now_aw + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
                current_reset_aw = user_data.get("next_daily_reset_time") if isinstance(user_data, dict) else None
                already_scheduled_aw = False
                if isinstance(current_reset_aw, datetime):
                    if current_reset_aw.tzinfo is None:
                        current_reset_aw = current_reset_aw.replace(tzinfo=timezone.utc)
                    already_scheduled_aw = current_reset_aw >= next_midnight_aw
                if not already_scheduled_aw:
                    update_payload.setdefault("$set", {})["next_daily_reset_time"] = next_midnight_aw
                    asyncio.create_task(self._schedule_daily_reset_dm(user_id, interaction.user.id, next_midnight_aw))

                await db.users.update_one({"user_id": user_id}, update_payload)

                auto_win_embed = discord.Embed(
                    title="`🏆 Auto Win!`",
                    description=f"Your opponent failed to build a full team with trained wrestlers. You have been granted the win!",
                    color=discord.Color.brand_green()
                )
                
                trophy_change_display = f"+ {reward}"
                current_status = f"`🏆 Trophies: {current_trophies} {trophy_change_display} ➜ {new_trophies} | League: {old_league_info['name']} ➜ {new_league_info['name']}`"
                auto_win_embed.add_field(name="", value=current_status, inline=False)
                auto_win_embed.set_thumbnail(url=new_league_info['icon_url'])
                
                footer_text = f"{interaction.user.display_name}"
                auto_win_embed.set_footer(text=footer_text, icon_url=interaction.user.display_avatar.url)
                
                if new_league_info['name'] != old_league_info['name']:
                    if promotion_message:
                        auto_win_embed.add_field(name="`🏆 Promotion Bonus!`", value=f"`You earned {milestone_reward:,} coins for reaching a new league!`", inline=False)
                        auto_win_embed.set_footer(text=promotion_message)
                    else:
                        auto_win_embed.set_footer(text=f"Congratulations on your promotion to {new_league_info['name']}! 🎉")
                
                await interaction.followup.send(embed=auto_win_embed)

                # Promote support server if outside home guild
                if interaction.guild_id != HOME_GUILD_ID:
                    await interaction.followup.send(f"🎮 For help & support, join our server: {SUPPORT_SERVER_LINK}")

                return

            pre_match_embed = discord.Embed(
                title="`Ring Match Starting!`",
                color=discord.Color.dark_orange()
            )

            opponent_user = await self.bot.fetch_user(int(opponent_data["user_id"]))
            opponent_mention = opponent_user.mention if opponent_user else opponent_data.get('username', 'Unknown')

            pre_match_embed.add_field(name="Your Champion", 
                                     value=f"{interaction.user.mention}\n`{user_card['player_name']} [OVR: {user_card['ovr']}]`", 
                                     inline=True)
            pre_match_embed.add_field(name="Opponent's Champion", 
                                     value=f"{opponent_mention}\n`{opponent_card['player_name']} [OVR: {opponent_card['ovr']}]`", 
                                     inline=True)
            pre_match_embed.set_footer(text="The bell is about to ring!")

            await interaction.followup.send(embed=pre_match_embed)

            handler = RingBattleHandler(self.bot, interaction, interaction.user, user_card, opponent_card, opponent_data.get("username", "The Challenger"))

            round_logs = await handler.run_simulation()

            await self.display_enhanced_battle_logs(
                interaction, 
                round_logs, 
                user_card['player_name'], 
                opponent_card['player_name'],
                handler
            )

            if handler.fighter1.health > 0 and handler.fighter2.health <= 0:
                is_win = True
            elif handler.fighter2.health > 0 and handler.fighter1.health <= 0:
                is_win = False
            else:
                is_win = handler.fighter1.health > handler.fighter2.health
            trophy_change = await self.calculate_trophy_change(is_win, user_card['ovr'], opponent_card['ovr'])

            current_trophies = user_data.get("trophies", 400) if isinstance(user_data, dict) else 400
            old_league_info = get_league_info(current_trophies)

            new_trophies = max(0, current_trophies + trophy_change)
            new_league_info = get_league_info(new_trophies)
            
            if is_win:
                result_title = "`Match Result`"
                result_color = discord.Color.from_rgb(2, 250, 79)
                result_desc = f"Match complete, you defeated **{opponent_card['player_name']}** and earned **{abs(trophy_change)}** trophies."
                result_emoji = "🎉"
            else:
                result_title = "`Match Result`"
                result_color = discord.Color.from_rgb(220, 20, 60)
                result_desc = f"Match complete, you were defeated by **{opponent_card['player_name']}** and lost **{abs(trophy_change)}** trophies."
                result_emoji = "💔"

            # --- Milestone Reward Logic ---
            milestone_reward = 0
            promotion_message = ""
            if new_league_info['name'] != old_league_info['name'] and new_trophies > current_trophies:
                # Check if this is the first time reaching this league
                if isinstance(user_data, dict) and new_league_info['name'] not in user_data.get("leagues_unlocked", []):
                    milestone_reward = 10000
                    promotion_message = f"Congratulations on your promotion to {new_league_info['name']}!"
            match_history_entry = {
                "opponent_id": opponent_data["user_id"],
                "opponent_name": opponent_data.get("username", "Unknown"),
                "user_card": user_card["player_name"],
                "opponent_card": opponent_card["player_name"],
                "result": "win" if is_win else "loss",
                "trophy_change": trophy_change,
                "timestamp": datetime.now(timezone.utc)
            }

            update_payload.setdefault("$set", {})["trophies"] = new_trophies
            update_payload["$push"] = {
                "ring_history": {
                    "$each": [match_history_entry],
                    "$slice": -20
                }
            }

            if milestone_reward > 0:
                update_payload.setdefault("$inc", {})["balance"] = milestone_reward
                update_payload["$addToSet"] = {"leagues_unlocked": new_league_info['name']}

            next_ring_cooldown_time = datetime.now(timezone.utc) + timedelta(seconds=1800)
            update_payload.setdefault("$set", {})["next_ring_time"] = next_ring_cooldown_time
            asyncio.create_task(self._schedule_cooldown_dm(user_id, interaction.user.id, 1800, next_ring_cooldown_time))

            # Schedule daily reset DM for this user (once per upcoming reset), regardless of how many matches were used today
            now = datetime.now(timezone.utc)
            next_midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)

            current_reset = None
            if isinstance(user_data, dict):
                current_reset = user_data.get("next_daily_reset_time")

            if isinstance(current_reset, datetime):
                if current_reset.tzinfo is None:
                    current_reset = current_reset.replace(tzinfo=timezone.utc)
                already_scheduled = current_reset >= next_midnight
            else:
                already_scheduled = False

            if not already_scheduled:
                update_payload.setdefault("$set", {})["next_daily_reset_time"] = next_midnight
                asyncio.create_task(self._schedule_daily_reset_dm(user_id, interaction.user.id, next_midnight))

            await db.users.update_one(
                {"user_id": user_id},
                update_payload,
                upsert=True
            )

            # Track ring activity stats
            user_activity = UserActivity(user_id)
            await user_activity.record_ring_result(is_win)

            result_embed = discord.Embed(
                title=result_title,
                description=result_desc,
                color=result_color
            )
            footer_text = f"{interaction.user.display_name}"
            result_embed.set_footer(text=footer_text, icon_url=interaction.user.display_avatar.url)
            
            trophy_change_display = f"+ {abs(trophy_change)}" if is_win else f"- {abs(trophy_change)}"
            current_status = f"`🏆 Trophies: {current_trophies} {trophy_change_display} ➜ {new_trophies} | League: {old_league_info['name']} ➜ {new_league_info['name']}`"
            
            result_embed.add_field(name="", value=current_status, inline=False)
            result_embed.set_thumbnail(url=new_league_info['icon_url'])

            if new_league_info['name'] != old_league_info['name']:
                if promotion_message:
                    result_embed.add_field(name="`🏆 Promotion Bonus!`", value=f"`You earned {milestone_reward:,} coins for reaching a new league!`", inline=False)
                    result_embed.set_footer(text=promotion_message)
                elif new_trophies > current_trophies:
                    result_embed.set_footer(text=f"Congratulations on your promotion to {new_league_info['name']}! {result_emoji}")
                else:
                    result_embed.set_footer(text=f"You've been demoted to {new_league_info['name']}.")

            await interaction.followup.send(embed=result_embed)

            # Promote support server if outside home guild
            if interaction.guild_id != HOME_GUILD_ID:
                await interaction.followup.send(f"🎮 For help & support, join our server: {SUPPORT_SERVER_LINK}")

        except Exception as e:
            logger.error(f"Error in /ring command for user {user_id}: {e}", exc_info=True)
            if not interaction.response.is_done():
                await interaction.followup.send("An unexpected error occurred while processing your match. Please try again later.", ephemeral=True)
            else:
                try:
                    await interaction.edit_original_response(content="An unexpected error occurred. The match could not be completed.", embed=None, view=None)
                except discord.HTTPException:
                    pass

async def setup(bot):
    await bot.add_cog(Ring(bot))
    logger.info("Ring cog loaded successfully")