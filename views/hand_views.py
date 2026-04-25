import discord
from typing import Optional


async def _check_dm(user: discord.User | discord.Member) -> bool:
    try:
        msg = await user.send("🔔 Checking DM access for Hand Match...")
        await msg.delete()
        return True
    except (discord.Forbidden, discord.HTTPException):
        return False


class ChallengeAcceptView(discord.ui.View):
    def __init__(self, challenger_id: int, opponent_id: int, active_players: set[int], timeout: float = 60.0):
        super().__init__(timeout=timeout)
        self.challenger_id = challenger_id
        self.opponent_id = opponent_id
        self.active_players = active_players
        self.accepted: bool | None = None
        self.message: Optional[discord.Message] = None

    @discord.ui.button(label="✅ Accept", style=discord.ButtonStyle.success, custom_id="hand_challenge_accept")
    async def accept_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.opponent_id:
            await interaction.response.send_message("Only the challenged player can respond!", ephemeral=True)
            return

        if interaction.user.id in self.active_players:
            await interaction.response.send_message(
                "⚠️ You're already in an active match! Finish it before accepting another.", ephemeral=True
            )
            return

        await interaction.response.defer(ephemeral=True)
        if not await _check_dm(interaction.user):
            await interaction.followup.send(
                "❌ **Your DMs are closed!**\n"
                "Hand Match requires DMs to send you turn prompts.\n"
                "Please enable **\"Allow direct messages from server members\"** in your Privacy Settings and try again.",
                ephemeral=True,
            )
            return

        self.accepted = True
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True
        button.label = "✅ Challenge Accepted!"
        button.style = discord.ButtonStyle.success
        await interaction.edit_original_response(content="✅ DMs verified! Match starting...")
        if self.message:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass
        self.stop()

    @discord.ui.button(label="❌ Decline", style=discord.ButtonStyle.danger, custom_id="hand_challenge_decline")
    async def decline_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.opponent_id:
            await interaction.response.send_message("Only the challenged player can respond!", ephemeral=True)
            return

        self.accepted = False
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True
        button.label = "❌ Challenge Declined"
        await interaction.response.edit_message(view=self)
        self.stop()

    async def on_timeout(self):
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True
                child.style = discord.ButtonStyle.secondary
        if self.message:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass
        self.stop()


class JoinMatchView(discord.ui.View):
    def __init__(self, host_id: int, active_players: set[int], timeout: float = 120.0):
        super().__init__(timeout=timeout)
        self.host_id = host_id
        self.active_players = active_players
        self.joiner_id: Optional[int] = None
        self.joiner_name: str = ""
        self.joined = False
        self.cancelled = False
        self.message: Optional[discord.Message] = None

    @discord.ui.button(label="⚔️ Join Match", style=discord.ButtonStyle.success, custom_id="hand_join_match")
    async def join_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id == self.host_id:
            await interaction.response.send_message("You can't join your own match!", ephemeral=True)
            return

        if self.joined:
            await interaction.response.send_message("This match already has a second player!", ephemeral=True)
            return

        if interaction.user.id in self.active_players:
            await interaction.response.send_message(
                "⚠️ You're already in an active match! Finish it before joining another.", ephemeral=True
            )
            return

        await interaction.response.defer(ephemeral=True)
        if not await _check_dm(interaction.user):
            await interaction.followup.send(
                "❌ **Your DMs are closed!**\n"
                "Hand Match requires DMs to send you turn prompts.\n"
                "Please enable **\"Allow direct messages from server members\"** in your Privacy Settings and try again.",
                ephemeral=True,
            )
            return

        self.joiner_id = interaction.user.id
        self.joiner_name = interaction.user.display_name
        self.joined = True

        button.label = f"✅ {interaction.user.display_name} joined!"
        button.disabled = True
        button.style = discord.ButtonStyle.secondary
        for child in self.children:
            if isinstance(child, discord.ui.Button) and child.custom_id == "hand_cancel_match":
                child.disabled = True
        await interaction.edit_original_response(content="✅ DMs verified! Match starting...")
        if self.message:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass
        self.stop()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.danger, custom_id="hand_cancel_match")
    async def cancel_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.host_id:
            await interaction.response.send_message("Only the host can cancel the lobby!", ephemeral=True)
            return

        self.cancelled = True
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True
        button.label = "❌ Cancelled"
        await interaction.response.edit_message(view=self)
        self.stop()

    async def on_timeout(self):
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True
                child.style = discord.ButtonStyle.secondary
        if self.message:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass
        self.stop()


class TagTeamLobbyView(discord.ui.View):
    def __init__(self, captain_a_id: int, captain_b_id: int, active_players: set[int], timeout: float = 180.0):
        super().__init__(timeout=timeout)
        self.captain_a_id = captain_a_id
        self.captain_b_id = captain_b_id
        self.active_players = active_players
        self.partner_a_id: Optional[int] = None
        self.partner_a_name: str = ""
        self.partner_b_id: Optional[int] = None
        self.partner_b_name: str = ""
        self.cancelled = False
        self.message: Optional[discord.Message] = None

    def _is_ready(self) -> bool:
        return self.partner_a_id is not None and self.partner_b_id is not None

    @discord.ui.button(label="🔴 Join Red", style=discord.ButtonStyle.danger, custom_id="hand_join_team_a")
    async def join_team_a(self, interaction: discord.Interaction, button: discord.ui.Button):
        uid = interaction.user.id
        if uid in (self.captain_a_id, self.captain_b_id):
            await interaction.response.send_message("Captains cannot join as partners!", ephemeral=True)
            return
        if self.partner_a_id is not None:
            await interaction.response.send_message("Team Red already has a partner!", ephemeral=True)
            return
        if uid == self.partner_b_id:
            await interaction.response.send_message("You already joined Team Blue!", ephemeral=True)
            return
        if uid in self.active_players:
            await interaction.response.send_message(
                "⚠️ You're already in an active match!", ephemeral=True
            )
            return

        await interaction.response.defer(ephemeral=True)
        if not await _check_dm(interaction.user):
            await interaction.followup.send(
                "❌ **Your DMs are closed!** Please enable DMs from server members and try again.",
                ephemeral=True,
            )
            return

        self.partner_a_id = uid
        self.partner_a_name = interaction.user.display_name
        button.label = f"✅ {interaction.user.display_name} (Red Partner)"
        button.disabled = True
        await interaction.edit_original_response(content="✅ DMs verified!")
        if self.message:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass

        if self._is_ready():
            self.stop()

    @discord.ui.button(label="🔵 Join Blue", style=discord.ButtonStyle.primary, custom_id="hand_join_team_b")
    async def join_team_b(self, interaction: discord.Interaction, button: discord.ui.Button):
        uid = interaction.user.id
        if uid in (self.captain_a_id, self.captain_b_id):
            await interaction.response.send_message("Captains cannot join as partners!", ephemeral=True)
            return
        if self.partner_b_id is not None:
            await interaction.response.send_message("Team Blue already has a partner!", ephemeral=True)
            return
        if uid == self.partner_a_id:
            await interaction.response.send_message("You already joined Team Red!", ephemeral=True)
            return
        if uid in self.active_players:
            await interaction.response.send_message(
                "⚠️ You're already in an active match!", ephemeral=True
            )
            return

        await interaction.response.defer(ephemeral=True)
        if not await _check_dm(interaction.user):
            await interaction.followup.send(
                "❌ **Your DMs are closed!** Please enable DMs from server members and try again.",
                ephemeral=True,
            )
            return

        self.partner_b_id = uid
        self.partner_b_name = interaction.user.display_name
        button.label = f"✅ {interaction.user.display_name} (Blue Partner)"
        button.disabled = True
        await interaction.edit_original_response(content="✅ DMs verified!")
        if self.message:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass

        if self._is_ready():
            self.stop()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary, custom_id="hand_cancel_tag")
    async def cancel_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id not in (self.captain_a_id, self.captain_b_id):
            await interaction.response.send_message("Only captains can cancel the lobby!", ephemeral=True)
            return

        self.cancelled = True
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True
        button.label = "❌ Cancelled"
        await interaction.response.edit_message(view=self)
        self.stop()

    async def on_timeout(self):
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True
                child.style = discord.ButtonStyle.secondary
        if self.message:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass
        self.stop()


class HandStatsView(discord.ui.View):
    def __init__(self, target_user: discord.User | discord.Member, timeout: float = 60.0):
        super().__init__(timeout=timeout)
        self.target_user = target_user

    @discord.ui.button(label="🤼 Hand Match Stats", style=discord.ButtonStyle.secondary, custom_id="hand_profile_stats")
    async def show_hand_stats(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        from db import db

        user_data  = await db.users.find_one({"user_id": str(self.target_user.id)})
        hs: dict   = (user_data or {}).get("hand_stats", {}) if isinstance(user_data, dict) else {}

        matches    = hs.get("matches",     0)
        wins       = hs.get("wins",        0)
        losses     = hs.get("losses",      0)
        pins       = hs.get("pins",        0)
        stoppages  = hs.get("stoppages",   0)
        forfeits   = hs.get("forfeits",    0)
        hot_tags   = hs.get("hot_tags",    0)
        tag_matches = hs.get("tag_matches", 0)
        moves      = hs.get("moves",       {})
        recent     = hs.get("recent",      [])

        wr = round((wins / matches * 100), 1) if matches > 0 else 0

        loss_streak = 0
        for r in reversed(recent):
            if r == "L":
                loss_streak += 1
            else:
                break

        recent_icons = " ".join(
            f"`✅`" if r == "W" else f"`❎`" for r in recent[-5:]
        ) or "*(no matches yet)*"

        embed = discord.Embed(
            title=f"`🤼` **{self.target_user.display_name}'s 1v1 Career**",
            color=0x9B59B6,
        )
        embed.add_field(
            name="`📊` Overall Record",
            value=(
                f"Matches: **{matches}**\n"
                f"Wins: **{wins}** \u2502 Losses: **{losses}**\n"
                f"Win Rate: **{wr}%** \u2502 Loss Streak: **{loss_streak}**"
            ),
            inline=False,
        )
        embed.add_field(
            name="`🏆` Win Breakdown",
            value=(
                f"By Pin: **{pins}**\n"
                f"By Stoppage: **{stoppages}**\n"
                f"By Forfeit/Timeout: **{forfeits}**"
            ),
            inline=False,
        )
        embed.add_field(
            name="`🥊` Move Stats",
            value=(
                f"Blocks: **{moves.get('blocked',  0)}** \u2502 "
                f"Punches: **{moves.get('punch',   0)}** \u2502 "
                f"Kicks: **{moves.get('kick',      0)}**\n"
                f"Grapples: **{moves.get('grapple', 0)}** \u2502 "
                f"RKOs: **{moves.get('rko',        0)}** \u2502 "
                f"Finishers: **{moves.get('finisher', 0)}**"
            ),
            inline=False,
        )
        embed.add_field(
            name="`🔄` Tag Team",
            value=(
                f"Tag Matches: **{tag_matches}**\n"
                f"Hot Tags: **{hot_tags}**"
            ),
            inline=False,
        )
        embed.add_field(
            name="Recent 5 Matches",
            value=recent_icons,
            inline=False,
        )
        embed.set_footer(text="Slam Guru \u2022 Hand PvP System")
        await interaction.followup.send(embed=embed, ephemeral=True)

    async def on_timeout(self):
        self.stop()
