import discord
from discord.ext import commands
from discord import app_commands

import logging
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Literal

from cogs.admin import admin_only, ADMIN_IDS
from hand_flag import hand_flag
from utilss.hand_config_manager import hand_config_mgr, EDITABLE_KEYS, DEFAULT_CONFIG

if TYPE_CHECKING:
    from main import WweBot

logger = logging.getLogger(__name__)


class HandAdmin(commands.Cog):
    """Admin controls for the Hand Match feature flag & testing mode."""

    def __init__(self, bot: "WweBot"):
        self.bot = bot

    handadmin_group = app_commands.Group(
        name="handadmin",
        description="Admin controls for the Hand PvP feature flag and testing mode.",
        default_permissions=discord.Permissions(administrator=True),
    )

    flag_group = app_commands.Group(
        name="flag",
        description="Toggle the Hand Match dev/testing feature flag.",
        parent=handadmin_group,
    )

    @flag_group.command(name="enable", description="Enable Hand Match dev mode (whitelist-only access).")
    @admin_only()
    async def flag_enable(self, interaction: discord.Interaction):
        is_already_on = await hand_flag.is_dev_mode()
        if is_already_on:
            await interaction.response.send_message(
                "⚠️ Hand Match dev mode is **already enabled**.", ephemeral=True
            )
            return

        await hand_flag.set_flag(enabled=True, toggled_by=interaction.user.id)
        logger.warning(
            f"[HandAdmin] Dev mode ENABLED by {interaction.user.name} ({interaction.user.id})"
        )

        embed = discord.Embed(
            title="`🔴 Hand Match — Dev Mode ENABLED`",
            description=(
                "**Hand Match is now in testing mode.**\n\n"
                "🔒 Only whitelisted testers can use `/hand` commands.\n"
                "🗃️ All stat writes are routed to the **in-memory TTL cache** — "
                "no production DB writes.\n"
                "📋 Use `/handadmin tester add` to whitelist users.\n"
                "⚠️ Use `/handadmin flag disable` to return to production mode."
            ),
            color=discord.Color.red(),
            timestamp=datetime.now(timezone.utc),
        )
        embed.set_footer(text=f"Toggled by {interaction.user.display_name}")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @flag_group.command(name="disable", description="Disable Hand Match dev mode (restore production access).")
    @admin_only()
    async def flag_disable(self, interaction: discord.Interaction):
        is_on = await hand_flag.is_dev_mode()
        if not is_on:
            await interaction.response.send_message(
                "⚠️ Hand Match dev mode is **already disabled** (production mode active).",
                ephemeral=True,
            )
            return

        await hand_flag.set_flag(enabled=False, toggled_by=interaction.user.id)
        logger.warning(
            f"[HandAdmin] Dev mode DISABLED by {interaction.user.name} ({interaction.user.id})"
        )

        embed = discord.Embed(
            title="`🟢 Hand Match — Production Mode RESTORED`",
            description=(
                "**Hand Match is now in production mode.**\n\n"
                "✅ All users can access `/hand` commands normally.\n"
                "🗃️ Stat writes go to MongoDB (production).\n\n"
                "> Dev-mode cache data has **not** been flushed automatically.\n"
                "> Use `/handadmin flush` to clear it if needed."
            ),
            color=discord.Color.green(),
            timestamp=datetime.now(timezone.utc),
        )
        embed.set_footer(text=f"Toggled by {interaction.user.display_name}")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    tester_group = app_commands.Group(
        name="tester",
        description="Manage the Hand Match tester whitelist.",
        parent=handadmin_group,
    )

    @tester_group.command(name="add", description="Add a user to the Hand Match tester whitelist.")
    @app_commands.describe(user="The user to whitelist as a tester.")
    @admin_only()
    async def tester_add(self, interaction: discord.Interaction, user: discord.User):
        added = await hand_flag.add_tester(
            user_id=user.id, added_by=interaction.user.id
        )
        if not added:
            await interaction.response.send_message(
                f"⚠️ **{user.display_name}** is already on the tester whitelist.",
                ephemeral=True,
            )
            return

        embed = discord.Embed(
            title="`✅ Tester Added`",
            description=(
                f"**{user.mention}** has been added to the Hand Match tester whitelist.\n\n"
                f"They can now use `/hand` commands while dev mode is active."
            ),
            color=discord.Color.green(),
            timestamp=datetime.now(timezone.utc),
        )
        embed.set_footer(text=f"Added by {interaction.user.display_name}")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @tester_group.command(name="remove", description="Remove a user from the Hand Match tester whitelist.")
    @app_commands.describe(user="The user to remove from the whitelist.")
    @admin_only()
    async def tester_remove(self, interaction: discord.Interaction, user: discord.User):
        removed = await hand_flag.remove_tester(
            user_id=user.id, removed_by=interaction.user.id
        )
        if not removed:
            await interaction.response.send_message(
                f"⚠️ **{user.display_name}** is not on the tester whitelist.",
                ephemeral=True,
            )
            return

        embed = discord.Embed(
            title="`🗑️ Tester Removed`",
            description=(
                f"**{user.mention}** has been removed from the Hand Match tester whitelist.\n\n"
                f"They will no longer be able to use `/hand` in dev mode."
            ),
            color=discord.Color.orange(),
            timestamp=datetime.now(timezone.utc),
        )
        embed.set_footer(text=f"Removed by {interaction.user.display_name}")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @tester_group.command(name="list", description="List all users on the Hand Match tester whitelist.")
    @admin_only()
    async def tester_list(self, interaction: discord.Interaction):
        whitelist = await hand_flag.get_whitelist()
        dev_mode  = await hand_flag.is_dev_mode()

        embed = discord.Embed(
            title="`📋 Hand Match Tester Whitelist`",
            color=discord.Color.blurple(),
            timestamp=datetime.now(timezone.utc),
        )
        embed.add_field(
            name="🔴 Dev Mode Active" if dev_mode else "🟢 Production Mode",
            value=(
                "Whitelist is **enforced** — only listed users can play."
                if dev_mode
                else "Whitelist is **NOT enforced** — all users can play."
            ),
            inline=False,
        )

        if whitelist:
            lines = [f"<@{uid}> (`{uid}`)" for uid in whitelist]
            embed.add_field(
                name=f"👥 Whitelisted Testers ({len(whitelist)})",
                value="\n".join(lines),
                inline=False,
            )
        else:
            embed.add_field(
                name="👥 Whitelisted Testers",
                value="*(none — add users with `/handadmin tester add`)*",
                inline=False,
            )

        await interaction.response.send_message(embed=embed, ephemeral=True)

    @handadmin_group.command(
        name="status",
        description="View the Hand Match feature flag observability dashboard.",
    )
    @admin_only()
    async def handadmin_status(self, interaction: discord.Interaction):
        status = await hand_flag.get_status()

        state_label = "🔴 DEV MODE (testing)" if status["dev_mode_enabled"] else "🟢 PRODUCTION"

        embed = discord.Embed(
            title="`📊 Hand Match — Feature Flag Status`",
            color=discord.Color.red() if status["dev_mode_enabled"] else discord.Color.green(),
            timestamp=datetime.now(timezone.utc),
        )
        embed.add_field(
            name="🚦 Current State",
            value=(
                f"**{state_label}**\n"
                f"Flag cache expires in: "
                f"`{status['flag_cache_expires_in']:.0f}s`"
            ),
            inline=False,
        )
        embed.add_field(
            name="🔐 Access Control",
            value=(
                f"Whitelist size: **{status['whitelist_size']}** users\n"
                f"✅ Allowed attempts: **{status['allowed_attempts']}**\n"
                f"🚫 Blocked attempts: **{status['blocked_attempts']}**"
            ),
            inline=False,
        )
        embed.add_field(
            name="🗃️ Dev-Mode Stat Cache",
            value=(
                f"Active entries: **{status['cache']['active_entries']}**\n"
                f"TTL per entry: **{status['cache']['ttl_seconds']}s** "
                f"({status['cache']['ttl_seconds'] // 60} min)\n"
                f"Routing: **{'In-memory cache (no DB)' if status['dev_mode_enabled'] else 'MongoDB (production)'}**"
            ),
            inline=False,
        )
        embed.add_field(
            name="🔄 Active Matches",
            value=(
                f"Running now: **{len(self._get_hand_cog_matches())}**"
            ),
            inline=False,
        )
        embed.set_footer(text="Slam Guru • Hand Admin Dashboard")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    def _get_hand_cog_matches(self) -> dict:
        from cogs.hand import Hand
        hand_cog = self.bot.get_cog("Hand")
        if hand_cog and isinstance(hand_cog, Hand):
            return hand_cog.active_matches
        return {}

    @handadmin_group.command(
        name="flush",
        description="Flush the dev-mode stat cache (clears all cached test data).",
    )
    @admin_only()
    async def handadmin_flush(self, interaction: discord.Interaction):
        cleared = hand_flag.flush_cache()
        logger.warning(
            f"[HandAdmin] Cache FLUSH by {interaction.user.name} ({interaction.user.id}) "
            f"— {cleared} entries removed"
        )
        embed = discord.Embed(
            title="`🗑️ Dev-Mode Cache Flushed`",
            description=(
                f"**{cleared}** cached stat entr{'y' if cleared == 1 else 'ies'} "
                f"have been cleared.\n\n"
                f"> No production data was affected.\n"
                f"> Users in active matches may see their session stats reset."
            ),
            color=discord.Color.orange(),
            timestamp=datetime.now(timezone.utc),
        )
        embed.set_footer(text=f"Flushed by {interaction.user.display_name}")
        await interaction.response.send_message(embed=embed, ephemeral=True)


    # ── Config Group ──────────────────────────────────────────────────────────

    config_group = app_commands.Group(
        name="config",
        description="View and edit Hand Match game configuration.",
        parent=handadmin_group,
    )

    @config_group.command(name="view", description="View the current Hand Match game configuration.")
    @admin_only()
    async def config_view(self, interaction: discord.Interaction):
        await interaction.response.defer(thinking=True, ephemeral=True)
        try:
            cfg = await hand_config_mgr.get_config()

            gap_table = cfg.get("gap_table", {})
            gap_lines = "  ".join(
                f"`{v['name']}` +{v['points']}pts" for v in gap_table.values()
            )

            pin_thresh = cfg.get("pin_thresholds", {})
            pin_lines = "  ".join(f"`{k}pts` → {v}" for k, v in sorted(pin_thresh.items(), key=lambda x: int(x[0])))

            embed = discord.Embed(
                title="`⚙️ Hand Match — Game Configuration`",
                color=discord.Color.blurple(),
                timestamp=datetime.now(timezone.utc),
            )
            embed.add_field(
                name="⏱️ Timeouts",
                value=(
                    f"Turn: `{cfg.get('turn_timeout')}s`  "
                    f"Toss: `{cfg.get('toss_timeout')}s`  "
                    f"Lobby Singles: `{cfg.get('lobby_timeout_singles')}s`  "
                    f"Lobby Tag: `{cfg.get('lobby_timeout_tag')}s`"
                ),
                inline=False,
            )
            embed.add_field(
                name="🎯 Match Rules",
                value=(
                    f"Auto-Win Score: `{cfg.get('auto_win_score')} pts`  "
                    f"Min Pin Score: `{cfg.get('min_pin_score')} pts`  "
                    f"Score Bar Length: `{cfg.get('bar_length')}`"
                ),
                inline=False,
            )
            embed.add_field(
                name="🔄 Recovery",
                value=(
                    f"Max Uses: `{cfg.get('max_recovery_uses')}`  "
                    f"Debuff: `{cfg.get('recovery_debuff')} pts`"
                ),
                inline=False,
            )
            embed.add_field(
                name="🥊 Gap → Move Table",
                value=gap_lines or "*(default)*",
                inline=False,
            )
            embed.add_field(
                name="📌 Pin Kickout Thresholds",
                value=pin_lines or "*(default)*",
                inline=False,
            )
            embed.add_field(
                name="🗄️ Cache TTLs",
                value=(
                    f"Flag cache: `{cfg.get('flag_cache_ttl')}s`  "
                    f"Stats cache: `{cfg.get('stats_cache_ttl')}s`"
                ),
                inline=False,
            )

            last_updated = cfg.get("last_updated")
            footer = (
                f"Last updated: {last_updated.strftime('%Y-%m-%d %H:%M UTC')}"
                if last_updated
                else "Last updated: unknown"
            )
            embed.set_footer(text=footer)
            await interaction.followup.send(embed=embed, ephemeral=True)

        except Exception as e:
            logger.error(f"[HandAdmin] config view error: {e}", exc_info=True)
            await interaction.followup.send("❌ Failed to fetch configuration.", ephemeral=True)

    @config_group.command(name="set", description="Update a single Hand Match configuration value.")
    @app_commands.describe(
        key="The configuration key to update.",
        value="The new integer value.",
    )
    @app_commands.choices(key=[
        app_commands.Choice(name=k, value=k) for k in EDITABLE_KEYS
    ])
    @admin_only()
    async def config_set(
        self,
        interaction: discord.Interaction,
        key: str,
        value: int,
    ):
        meta = EDITABLE_KEYS.get(key)
        if not meta:
            await interaction.response.send_message(
                f"❌ `{key}` is not an editable config key.", ephemeral=True
            )
            return

        lo, hi = meta["min"], meta["max"]
        if not (lo <= value <= hi):
            await interaction.response.send_message(
                f"❌ `{key}` must be between **{lo}** and **{hi}** (got `{value}`).",
                ephemeral=True,
            )
            return

        await interaction.response.defer(thinking=True, ephemeral=True)
        success = await hand_config_mgr.update_config({key: value})
        if success:
            default_val = DEFAULT_CONFIG.get(key)
            embed = discord.Embed(
                title="`✅ Config Updated`",
                description=f"**`{key}`** → `{value}` *(default: {default_val})*",
                color=discord.Color.green(),
                timestamp=datetime.now(timezone.utc),
            )
            embed.set_footer(text=f"Updated by {interaction.user.display_name}")
            await interaction.followup.send(embed=embed, ephemeral=True)
            logger.warning(
                f"[HandAdmin] {interaction.user.name} set config {key}={value}"
            )
        else:
            await interaction.followup.send(
                "⚠️ Configuration update failed. Check logs.", ephemeral=True
            )

    @config_group.command(name="reset", description="Reset one or all Hand Match config keys to defaults.")
    @app_commands.describe(
        key="The key to reset, or leave blank to reset ALL.",
    )
    @app_commands.choices(key=[
        app_commands.Choice(name=k, value=k) for k in EDITABLE_KEYS
    ])
    @admin_only()
    async def config_reset(
        self,
        interaction: discord.Interaction,
        key: str = "",
    ):
        await interaction.response.defer(thinking=True, ephemeral=True)
        if key:
            success = await hand_config_mgr.reset_key(key)
            label = f"`{key}` → `{DEFAULT_CONFIG.get(key)}`"
        else:
            success = await hand_config_mgr.reset_all()
            label = "All editable keys reset to defaults."

        if success:
            embed = discord.Embed(
                title="`🔁 Config Reset`",
                description=label,
                color=discord.Color.orange(),
                timestamp=datetime.now(timezone.utc),
            )
            embed.set_footer(text=f"Reset by {interaction.user.display_name}")
            await interaction.followup.send(embed=embed, ephemeral=True)
            logger.warning(
                f"[HandAdmin] {interaction.user.name} reset config key='{key or 'ALL'}'"
            )
        else:
            await interaction.followup.send(
                "⚠️ Config reset failed. Check logs.", ephemeral=True
            )

    @config_group.command(name="refresh", description="Force-refresh the Hand Match config cache from the database.")
    @admin_only()
    async def config_refresh(self, interaction: discord.Interaction):
        await interaction.response.defer(thinking=True, ephemeral=True)
        try:
            cfg = await hand_config_mgr.refresh_cache()
            embed = discord.Embed(
                title="`🔄 Config Cache Refreshed`",
                description="Hand Match configuration cache has been reloaded from MongoDB.",
                color=discord.Color.green(),
                timestamp=datetime.now(timezone.utc),
            )
            embed.add_field(
                name="Auto-Win / Min Pin",
                value=f"`{cfg.get('auto_win_score')} pts` / `{cfg.get('min_pin_score')} pts`",
                inline=True,
            )
            embed.add_field(
                name="Turn / Toss Timeout",
                value=f"`{cfg.get('turn_timeout')}s` / `{cfg.get('toss_timeout')}s`",
                inline=True,
            )
            embed.set_footer(text=f"Refreshed by {interaction.user.display_name}")
            await interaction.followup.send(embed=embed, ephemeral=True)
            logger.info(
                f"[HandAdmin] {interaction.user.name} force-refreshed config cache."
            )
        except Exception as e:
            logger.error(f"[HandAdmin] config refresh error: {e}", exc_info=True)
            await interaction.followup.send(
                "❌ Failed to refresh config cache.", ephemeral=True
            )


async def setup(bot: "WweBot"):
    await bot.add_cog(HandAdmin(bot))
    logger.info("HandAdmin cog loaded successfully")
