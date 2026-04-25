import discord
from discord.ext import commands
from discord import app_commands

import asyncio
import logging
import random
import uuid
from datetime import datetime, timezone
from typing import Optional, cast

from db import db
from utilss.checks import check_maintenance

from hand_config import (
    TURN_TIMEOUT,
    TOSS_TIMEOUT,
    COLOR_ATTACKER_AHEAD,
    COLOR_DEFENDER_AHEAD,
    COLOR_TIED,
    COLOR_MATCH_OVER,
    COLOR_LOBBY,
    COLOR_TOSS,
    MOVE_GIFS,
    MISC_GIFS,
    build_score_bar,
    AUTO_WIN_SCORE,
    MIN_PIN_SCORE,
    MAX_RECOVERY_USES,
    MAX_AFK_WARNINGS,
)
from hand_engine import (
    MatchState,
    PlayerState,
    TeamState,
    TurnResult,
    process_turn,
    resolve_toss,
    can_pin,
    get_pin_ranges,
    finalize_pin_success,
    finalize_pin_failure,
)
from views.hand_views import ChallengeAcceptView, JoinMatchView, TagTeamLobbyView
from hand_flag import hand_flag
from utilss.hand_config_manager import hand_config_mgr

logger = logging.getLogger(__name__)


def _gif(pool: dict[str, list[str]], key: str) -> str:
    """Pick a random GIF URL from the given pool / key."""
    urls = pool.get(key, [])
    return random.choice(urls) if urls else ""


def _move_gif(move_name: str) -> str:
    return _gif(MOVE_GIFS, move_name)


def _misc_gif(event: str) -> str:
    return _gif(MISC_GIFS, event)


def _embed_color(a_score: int, d_score: int) -> int:
    if a_score > d_score:
        return COLOR_ATTACKER_AHEAD
    elif d_score > a_score:
        return COLOR_DEFENDER_AHEAD
    return COLOR_TIED


async def _safe_send(channel: discord.TextChannel, *args, retries: int = 3, **kwargs) -> None:
    delay = 2.0
    for attempt in range(retries):
        try:
            await channel.send(*args, **kwargs)
            return
        except discord.errors.DiscordServerError as e:
            if attempt == retries - 1:
                raise
            logger.warning(f"[Hand] Discord 503 on channel.send (attempt {attempt + 1}/{retries}), retrying in {delay}s: {e}")
            await asyncio.sleep(delay)
            delay *= 2


async def _dm_number(
    bot: commands.Bot,
    user_id: int,
    prompt: str,
    valid_set: set[int],
    timeout: int,
) -> Optional[int]:
    """
    DM a user with `prompt`, wait for a valid numeric reply within `timeout` seconds.
    Re-prompts on invalid input (consuming remaining time). Returns None only on timeout.
    """
    try:
        user = bot.get_user(user_id) or await bot.fetch_user(user_id)
        await user.send(prompt)
    except (discord.Forbidden, discord.NotFound):
        return None

    def check(m: discord.Message) -> bool:
        return (
            m.author.id == user_id
            and isinstance(m.channel, discord.DMChannel)
            and m.content.strip().lstrip("-").isdigit()
        )

    loop = asyncio.get_event_loop()
    deadline = loop.time() + timeout

    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            return None
        try:
            msg = await bot.wait_for("message", check=check, timeout=remaining)
            val = int(msg.content.strip())
            if val in valid_set:
                try:
                    await msg.add_reaction("✅")
                except Exception:
                    pass
                return val
            await user.send(
                f"❌ Invalid input `{val}`. "
                f"Please enter one of: {', '.join(str(v) for v in sorted(valid_set))}"
            )
        except asyncio.TimeoutError:
            return None


def _build_lobby_embed(
    host_name: str,
    host_avatar: str,
    mode: str,
) -> discord.Embed:
    embed = discord.Embed(
        title="`🤼 HAND MATCH — Lobby Open!`",
        description=(
            f"**{host_name}** is challenging someone to a Hand Match!\n\n"
            f"**Mode:** `{mode.capitalize()}`\n"
            f"**Rules:**\n"
            f"> Each turn: both players DM a number **1–6**\n"
            f"> Gap between numbers determines the move & points\n"
            f"> First to **{AUTO_WIN_SCORE} pts** wins by Referee Stoppage\n"
            f"> Or attempt a **Pin** (input `0`) at **{MIN_PIN_SCORE}+ pts**\n"
        ),
        color=COLOR_LOBBY,
    )
    embed.set_thumbnail(url=host_avatar)
    embed.set_footer(text="Slam Guru • Hand PvP • Click the button below to join!")
    return embed


def _build_turn_embed(
    result: TurnResult,
    match: MatchState,
    turn_number: int,
    attacker_name: str,
    defender_name: str,
    mode: str,
) -> discord.Embed:
    """Build the per-turn result embed with GIF image."""

    a_score = result.attacker_score_after
    d_score = result.defender_score_after
    color = _embed_color(
        match.attacker.score,
        match.defender.score,
    )

    embed = discord.Embed(
        title=f"`🤼 HAND MATCH — Turn {turn_number}`",
        color=color,
        timestamp=datetime.now(timezone.utc),
    )

    # ── Scoreboard ──────────────────────────────────────────
    # After role swap, new attacker = match.attacker
    # For display we show the players as they were THIS turn
    a_bar = build_score_bar(a_score if result.roles_swapped else match.attacker.score)
    d_bar = build_score_bar(d_score if result.roles_swapped else match.defender.score)

    # Use the "before-swap" names for the score display
    embed.add_field(
        name="📊 Scoreboard",
        value=(
            f"⚔️ **{attacker_name}** (Attacker)\n"
            f"`{build_score_bar(result.attacker_score_after)} {result.attacker_score_after}/{AUTO_WIN_SCORE}`\n\n"
            f"🛡️ **{defender_name}** (Defender)\n"
            f"`{build_score_bar(result.defender_score_after)} {result.defender_score_after}/{AUTO_WIN_SCORE}`"
        ),
        inline=False,
    )

    gif_url = ""

    # ── Pin attempt section ──────────────────────────────────
    if result.pin_attempted:
        if result.pin_invalid:
            embed.add_field(
                name="🚫 Pin Rejected!",
                value=(
                    f"**{attacker_name}** tried to pin but their score is too low!\n"
                    f"Need at least **{match.attacker.pin_lock_threshold} pts** to attempt a pin."
                ),
                inline=False,
            )

    # ── Tag section ──────────────────────────────────────────
    elif result.tag_happened:
        if result.hot_tag:
            embed.add_field(
                name="🔥 HOT TAG!",
                value=(
                    f"**{attacker_name}** makes the HOT TAG to **{result.new_legal_player_name}**!\n"
                    f"🔻 **{defender_name}** loses **{10} Momentum Points!**\n"
                    f"*(Recovery uses remaining: {MAX_RECOVERY_USES - (match.team_defender.recovery_uses if match.team_defender else 0)} / {MAX_RECOVERY_USES})*"
                ),
                inline=False,
            )
            gif_url = _misc_gif("hot_tag")
        else:
            embed.add_field(
                name="🔄 Tag!",
                value=f"**{attacker_name}** tags out to **{result.new_legal_player_name}**.",
                inline=False,
            )
            gif_url = _misc_gif("normal_tag")
        embed.set_image(url=gif_url)
        embed.add_field(
            name="▶️ Next Turn",
            value=(
                f"⚔️ Attacker: **{result.new_attacker_name}**\n"
                f"🛡️ Defender: **{result.new_defender_name}**"
            ),
            inline=False,
        )

    # ── Normal move section ──────────────────────────────────
    else:
        rolls_text = (
            f"{attacker_name} rolled **{result.attacker_input}** • "
            f"{defender_name} rolled **{result.defender_input}** • "
            f"Gap: **{result.gap}**"
        )
        if result.move_name == "Blocked":
            embed.add_field(
                name="🛡️ Blocked!",
                value=f"{rolls_text}\n**{defender_name}** blocks the attack! No points awarded.",
                inline=False,
            )
        else:
            embed.add_field(
                name=f"💥 {result.move_name}! (+{result.points_awarded} pts)",
                value=(
                    f"{rolls_text}\n"
                    f"**{attacker_name}** lands a **{result.move_name}** for "
                    f"**+{result.points_awarded} pts**!"
                ),
                inline=False,
            )

        gif_url = _move_gif(result.move_name)
        embed.set_image(url=gif_url)

        if result.auto_win:
            embed.add_field(
                name="🏁 REFEREE STOPPAGE!",
                value=(
                    f"**{attacker_name}** has reached **{result.attacker_score_after} pts**!\n"
                    f"The referee stops the match — **{attacker_name}** wins by "
                    f"**TOTAL DOMINATION**! 🏆"
                ),
                inline=False,
            )
            gif_url = _misc_gif("auto_win")
            embed.set_image(url=gif_url)
        elif result.roles_swapped:
            can_pin_next = match.attacker.score >= match.attacker.pin_lock_threshold
            pin_hint = (
                f" *(can pin at {match.attacker.pin_lock_threshold} pts — type `0`)*"
                if not can_pin_next and match.attacker.score >= MIN_PIN_SCORE
                else " *(pin available — type `0`!)*"
                if can_pin_next
                else ""
            )
            embed.add_field(
                name="▶️ Next Turn",
                value=(
                    f"⚔️ Attacker: **{result.new_attacker_name}**{pin_hint}\n"
                    f"🛡️ Defender: **{result.new_defender_name}**"
                ),
                inline=False,
            )

    embed.set_footer(text=f"Slam Guru • Hand PvP • {mode.capitalize()} Match")
    return embed


def _build_final_embed(
    match: MatchState,
    winner_name: str,
    result_type: str,
    winner_gif: Optional[str] = None,
) -> discord.Embed:
    embed = discord.Embed(
        title="`🏆 MATCH OVER!`",
        color=COLOR_MATCH_OVER,
        timestamp=datetime.now(timezone.utc),
    )
    result_label = {
        "pin":      "by Pinfall",
        "stoppage": "by Referee Stoppage (Total Domination)",
        "forfeit":  "by Forfeit",
        "timeout":  "by Timeout",
    }.get(result_type, "")
    embed.add_field(
        name="🥇 Winner",
        value=f"**{winner_name}** wins {result_label}!",
        inline=False,
    )
    embed.add_field(
        name="📊 Final Scores",
        value=(
            f"**{match.attacker.name}**: {match.attacker.score} pts\n"
            f"**{match.defender.name}**: {match.defender.score} pts"
        ),
        inline=False,
    )
    embed.add_field(
        name="📈 Match Stats",
        value=f"Total Turns: **{match.total_turns}**",
        inline=False,
    )
    if winner_gif:
        embed.set_image(url=winner_gif)
    else:
        gif_key = "pin_win" if result_type == "pin" else "auto_win"
        gif_url = _misc_gif(gif_key)
        if gif_url:
            embed.set_image(url=gif_url)
    embed.set_footer(text="Slam Guru • Hand PvP • GG!")
    return embed


async def _get_winner_gif(winner_id: int, result_type: str) -> Optional[str]:
    """Return the user's custom winner GIF if set, else None (fall back to pool)."""
    try:
        doc = await db.users.find_one({"user_id": str(winner_id)}, {"hand_winner_gif": 1})
        if doc and isinstance(doc.get("hand_winner_gif"), str):
            return doc["hand_winner_gif"]
    except Exception:
        pass
    return None


async def _record_match_result(
    match: MatchState,
    winner_player: PlayerState,
    loser_player: PlayerState,
    result_type: str,
    is_tag: bool,
    hot_tags_by_winner: int,
    winner_moves: dict[str, int] | None = None,
    loser_moves: dict[str, int] | None = None,
) -> None:
    try:
        match_doc = {
            "match_id":    match.match_id,
            "mode":        match.mode,
            "channel_id":  match.channel_id,
            "guild_id":    match.guild_id,
            "winner_id":   str(winner_player.user_id),
            "winner_name": winner_player.name,
            "result_type": result_type,
            "turns":       match.total_turns,
            "timestamp":   datetime.now(timezone.utc),
            "env":         "dev_mode" if not hand_flag.should_persist_to_db() else "production",
            "players": [
                {"user_id": str(winner_player.user_id), "name": winner_player.name, "score": winner_player.score},
                {"user_id": str(loser_player.user_id),  "name": loser_player.name,  "score": loser_player.score},
            ],
        }

        winner_inc: dict = {"hand_stats.matches": 1, "hand_stats.wins": 1}
        if result_type == "pin":        winner_inc["hand_stats.pins"] = 1
        elif result_type == "stoppage": winner_inc["hand_stats.stoppages"] = 1
        elif result_type in ("forfeit", "timeout"): winner_inc["hand_stats.forfeits"] = 1
        if is_tag:              winner_inc["hand_stats.tag_matches"] = 1
        if hot_tags_by_winner:  winner_inc["hand_stats.hot_tags"] = hot_tags_by_winner
        for move, count in (winner_moves or {}).items():
            winner_inc[f"hand_stats.moves.{move.lower()}"] = count

        loser_inc: dict = {"hand_stats.matches": 1, "hand_stats.losses": 1}
        if is_tag: loser_inc["hand_stats.tag_matches"] = 1
        for move, count in (loser_moves or {}).items():
            loser_inc[f"hand_stats.moves.{move.lower()}"] = count

        await hand_flag.record_stats(
            winner_id=str(winner_player.user_id),
            loser_id=str(loser_player.user_id),
            winner_inc=winner_inc,
            loser_inc=loser_inc,
            match_doc=match_doc,
        )

    except Exception as e:
        logger.error(f"[Hand] Failed to record match result: {e}", exc_info=True)


class Hand(commands.Cog):
    """Hand-Based PvP Wrestling Gameplay."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.active_matches: dict[int, MatchState] = {}
        self.active_channels: set[int] = set()   # locked from command start → finally
        self.active_players: set[int] = set()    # every user in any match flow

    hand_group = app_commands.Group(
        name="hand",
        description="Hand-based PvP wrestling — pick numbers, deal moves, pin your opponent!",
    )

    async def _guard_hand_access(self, interaction: discord.Interaction) -> bool:
        channel = interaction.channel
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message(
                "This command can only be used in text channels.", ephemeral=True
            )
            return False

        if not await hand_flag.is_user_allowed(interaction.user.id):
            await interaction.response.send_message(
                "🚧 **Hand Match is currently unavailable.**\n"
                "This feature is under active development. "
                "Please use other available commands in the meantime.",
                ephemeral=True,
            )
            return False

        if channel.id in self.active_channels:
            await interaction.response.send_message(
                "There's already an active Hand Match in this channel! "
                "Finish it before starting a new one.",
                ephemeral=True,
            )
            return False

        if interaction.user.id in self.active_players:
            await interaction.response.send_message(
                "⚠️ You're already in an active match! Finish it before starting another.",
                ephemeral=True,
            )
            return False

        return True

    async def _can_dm(self, user: discord.User | discord.Member) -> bool:
        try:
            msg = await user.send("🔔 Checking DM access for Hand Match...")
            await msg.delete()
            return True
        except (discord.Forbidden, discord.HTTPException):
            return False

    @hand_group.command(name="singles", description="Start a 1v1 Hand PvP match.")
    @check_maintenance()
    @app_commands.describe(opponent="Challenge a specific user directly (optional).")
    async def hand_singles(
        self,
        interaction: discord.Interaction,
        opponent: Optional[discord.User] = None,
    ):
        if not await self._guard_hand_access(interaction):
            return

        channel = cast(discord.TextChannel, interaction.channel)
        host = interaction.user

        if opponent:
            if opponent.id == host.id:
                await interaction.response.send_message("You can't challenge yourself!", ephemeral=True)
                return
            if opponent.bot:
                await interaction.response.send_message("You can't challenge a bot!", ephemeral=True)
                return
            if opponent.id in self.active_players:
                await interaction.response.send_message(
                    f"⚠️ **{opponent.display_name}** is already in an active match!", ephemeral=True
                )
                return

            await interaction.response.defer(ephemeral=True)
            if not await self._can_dm(host):
                await interaction.followup.send(
                    "❌ **Your DMs are closed!**\n"
                    "Hand Match requires DMs to send you turn prompts.\n"
                    "Please enable **\"Allow direct messages from server members\"** in your Privacy Settings.",
                    ephemeral=True,
                )
                return

            self.active_channels.add(channel.id)
            self.active_players.add(host.id)
            joined_players: set[int] = {host.id}
            try:
                challenge_embed = discord.Embed(
                    title="`🤼 HAND MATCH — Challenge!`",
                    description=(
                        f"**{host.display_name}** has challenged **{opponent.display_name}** "
                        f"to a **Singles** Hand Match!\n\n"
                        f"**Rules:**\n"
                        f"> Each turn: both players DM a number **1–6**\n"
                        f"> Gap between numbers determines the move & points\n"
                        f"> First to **{AUTO_WIN_SCORE} pts** wins by Referee Stoppage\n"
                        f"> Or attempt a **Pin** (input `0`) at **{MIN_PIN_SCORE}+ pts**\n\n"
                        f"📩 *Both players must have DMs open to play.*\n\n"
                        f"{opponent.mention}, do you accept?"
                    ),
                    color=COLOR_LOBBY,
                )
                challenge_embed.set_thumbnail(url=host.display_avatar.url)
                challenge_embed.set_footer(text="Slam Guru • Hand PvP • 60s to respond")

                challenge_view = ChallengeAcceptView(
                    challenger_id=host.id,
                    opponent_id=opponent.id,
                    active_players=self.active_players,
                )
                msg = await interaction.followup.send(
                    content=opponent.mention, embed=challenge_embed, view=challenge_view, wait=True
                )
                challenge_view.message = msg
                await challenge_view.wait()

                if challenge_view.accepted is None:
                    challenge_embed.title = "`🤼 HAND MATCH — Challenge Expired`"
                    challenge_embed.color = 0x95A5A6
                    await msg.edit(embed=challenge_embed, view=None)
                    return

                if not challenge_view.accepted:
                    challenge_embed.title = "`🤼 HAND MATCH — Challenge Declined`"
                    challenge_embed.color = 0xE74C3C
                    await msg.edit(embed=challenge_embed, view=None)
                    return

                joined_players.add(opponent.id)
                self.active_players.add(opponent.id)

                player_a = PlayerState(user_id=host.id, name=host.display_name)
                player_b = PlayerState(user_id=opponent.id, name=opponent.display_name)

                await self._run_singles_match(channel=channel, player_a=player_a, player_b=player_b)
            finally:
                self.active_channels.discard(channel.id)
                for pid in joined_players:
                    self.active_players.discard(pid)
            return

        await interaction.response.defer(ephemeral=True)
        if not await self._can_dm(host):
            await interaction.followup.send(
                "❌ **Your DMs are closed!**\n"
                "Hand Match requires DMs to send you turn prompts.\n"
                "Please enable **\"Allow direct messages from server members\"** in your Privacy Settings.",
                ephemeral=True,
            )
            return

        self.active_channels.add(channel.id)
        self.active_players.add(host.id)
        joined_players: set[int] = {host.id}
        try:
            lobby_embed = _build_lobby_embed(host.display_name, host.display_avatar.url, "singles")
            view = JoinMatchView(host_id=host.id, active_players=self.active_players)
            msg = await interaction.followup.send(embed=lobby_embed, view=view, wait=True)
            view.message = msg

            await view.wait()

            if view.cancelled:
                lobby_embed.color = 0x95A5A6
                lobby_embed.title = "`🤼 HAND MATCH — Lobby Cancelled`"
                await msg.edit(embed=lobby_embed, view=None)
                return

            if not view.joined or view.joiner_id is None:
                lobby_embed.color = 0x95A5A6
                lobby_embed.title = "`🤼 HAND MATCH — Lobby Expired`"
                await msg.edit(embed=lobby_embed, view=None)
                return

            joined_players.add(view.joiner_id)
            self.active_players.add(view.joiner_id)

            player_a = PlayerState(user_id=host.id, name=host.display_name)
            player_b = PlayerState(user_id=view.joiner_id, name=view.joiner_name)

            await self._run_singles_match(channel=channel, player_a=player_a, player_b=player_b)
        finally:
            self.active_channels.discard(channel.id)
            for pid in joined_players:
                self.active_players.discard(pid)

    @hand_group.command(name="tag", description="Start a 2v2 Tag Team Hand PvP match.")
    @check_maintenance()
    @app_commands.describe(
        opponent="The other team's captain.",
        partner_a="Your partner (Team Red's second player).",
        partner_b="Opponent's partner (Team Blue's second player).",
    )
    async def hand_tag(
        self,
        interaction: discord.Interaction,
        opponent: discord.User,
        partner_a: Optional[discord.User] = None,
        partner_b: Optional[discord.User] = None,
    ):
        if not await self._guard_hand_access(interaction):
            return

        channel = cast(discord.TextChannel, interaction.channel)
        captain_a = interaction.user
        captain_b = opponent

        if captain_b.id == captain_a.id:
            await interaction.response.send_message("You can't be your own opponent!", ephemeral=True)
            return
        if captain_b.bot:
            await interaction.response.send_message("You can't challenge a bot!", ephemeral=True)
            return
        if captain_b.id in self.active_players:
            await interaction.response.send_message(
                f"⚠️ **{captain_b.display_name}** is already in an active match!", ephemeral=True
            )
            return

        if partner_a and partner_b:
            ids = {captain_a.id, captain_b.id, partner_a.id, partner_b.id}
            if len(ids) != 4:
                await interaction.response.send_message("All 4 players must be different users.", ephemeral=True)
                return
            for p in (partner_a, partner_b):
                if p.id in self.active_players:
                    await interaction.response.send_message(
                        f"⚠️ **{p.display_name}** is already in an active match!", ephemeral=True
                    )
                    return

        await interaction.response.defer(ephemeral=True)
        if not await self._can_dm(captain_a):
            await interaction.followup.send(
                "❌ **Your DMs are closed!**\n"
                "Hand Match requires DMs to send you turn prompts.\n"
                "Please enable **\"Allow direct messages from server members\"** in your Privacy Settings.",
                ephemeral=True,
            )
            return

        self.active_channels.add(channel.id)
        self.active_players.add(captain_a.id)
        joined_players: set[int] = {captain_a.id}
        try:
            if partner_a and partner_b:
                pa_id    = partner_a.id
                p_a_name = partner_a.display_name
                pb_id    = partner_b.id
                p_b_name = partner_b.display_name
                joined_players.update({captain_b.id, pa_id, pb_id})
                self.active_players.update({captain_b.id, pa_id, pb_id})
            else:
                lobby_embed = discord.Embed(
                    title="`🤼 TAG MATCH — Lobby Open!`",
                    description=(
                        f"🔴 **Captain A (Red):** {captain_a.display_name}\n"
                        f"🔵 **Captain B (Blue):** {captain_b.display_name}\n\n"
                        f"Partners: click your team's button to join!\n"
                        f"*(Captains cannot click their own team's button)*\n\n"
                        f"📩 *All players must have DMs open to play.*"
                    ),
                    color=COLOR_LOBBY,
                )
                tag_view = TagTeamLobbyView(
                    captain_a_id=captain_a.id,
                    captain_b_id=captain_b.id,
                    active_players=self.active_players,
                )
                msg = await interaction.followup.send(embed=lobby_embed, view=tag_view, wait=True)
                tag_view.message = msg
                await tag_view.wait()

                if tag_view.cancelled:
                    await msg.edit(content="Tag match lobby cancelled by a captain.", embed=None, view=None)
                    return

                if tag_view.partner_a_id is None or tag_view.partner_b_id is None:
                    await msg.edit(content="Tag match lobby expired — not all partners joined.", embed=None, view=None)
                    return

                pa_id    = tag_view.partner_a_id
                p_a_name = tag_view.partner_a_name
                pb_id    = tag_view.partner_b_id
                p_b_name = tag_view.partner_b_name
                joined_players.update({captain_b.id, pa_id, pb_id})
                self.active_players.update({captain_b.id, pa_id, pb_id})

            await self._run_tag_match(
                channel=channel,
                captain_a_id=captain_a.id,
                captain_a_name=captain_a.display_name,
                captain_b_id=captain_b.id,
                captain_b_name=captain_b.display_name,
                partner_a_id=pa_id,
                partner_a_name=p_a_name,
                partner_b_id=pb_id,
                partner_b_name=p_b_name,
            )
        finally:
            self.active_channels.discard(channel.id)
            for pid in joined_players:
                self.active_players.discard(pid)

    @hand_group.command(name="join", description="How to join a Hand PvP lobby.")
    async def hand_join(self, interaction: discord.Interaction):
        await interaction.response.send_message(
            "💡 Use the **⚔️ Join Match** button from the lobby embed to join a match!\n"
            "If no lobby is open, ask someone to run `/hand singles` or `/hand tag`.",
            ephemeral=True,
        )

    @hand_group.command(name="setwinnergif", description="Set your personal winner GIF shown when you win a Hand Match.")
    @check_maintenance()
    @app_commands.describe(url="Direct URL to a GIF (must end with .gif or be from tenor/giphy/tenor.com).")
    async def hand_set_winner_gif(self, interaction: discord.Interaction, url: str):
        url = url.strip()
        allowed = (
            url.lower().endswith(".gif")
            or "tenor.com" in url
            or "giphy.com" in url
            or "media.tenor.com" in url
            or "media.discordapp.net" in url
            or "cdn.discordapp.com" in url
        )
        if not allowed:
            await interaction.response.send_message(
                "❌ **Invalid URL.** Please provide a direct `.gif` link or a Tenor/Giphy URL.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        try:
            await db.users.update_one(
                {"user_id": str(interaction.user.id)},
                {"$set": {"hand_winner_gif": url}},
                upsert=True,
            )
        except Exception as e:
            logger.error(f"[Hand] setwinnergif error for {interaction.user.id}: {e}")
            await interaction.followup.send("❌ Failed to save your winner GIF. Try again later.", ephemeral=True)
            return

        embed = discord.Embed(
            title="`🏆 Winner GIF Set!`",
            description=(
                "Your personal winner GIF has been saved.\n"
                "It will be shown whenever you win a Hand Match!\n\n"
                "Use `/hand clearwinnergif` to remove it."
            ),
            color=COLOR_MATCH_OVER,
        )
        embed.set_image(url=url)
        embed.set_footer(text="Slam Guru • Hand PvP")
        await interaction.followup.send(embed=embed, ephemeral=True)

    @hand_group.command(name="clearwinnergif", description="Remove your custom winner GIF and revert to the default.")
    @check_maintenance()
    async def hand_clear_winner_gif(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        try:
            await db.users.update_one(
                {"user_id": str(interaction.user.id)},
                {"$unset": {"hand_winner_gif": ""}},
            )
        except Exception as e:
            logger.error(f"[Hand] clearwinnergif error for {interaction.user.id}: {e}")
            await interaction.followup.send("❌ Failed to clear your winner GIF.", ephemeral=True)
            return

        await interaction.followup.send(
            "✅ Your custom winner GIF has been removed. The default pool will be used.",
            ephemeral=True,
        )

    async def _run_toss(
        self,
        channel: discord.TextChannel,
        player_a: PlayerState,
        player_b: PlayerState,
    ) -> str:
        """
        DM both players asking for a 1-5 pick.
        Returns 'a' or 'b' — the attacker for the first turn.
        Re-runs automatically on tie.
        """
        toss_embed = discord.Embed(
            title="`🎲 TOSS TIME!`",
            description=(
                "Both players have been DM'd — pick a number **1-5**.\n"
                "Whoever is **closest** to the bot's secret roll goes first!"
            ),
            color=COLOR_TOSS,
        )
        gif_url = _misc_gif("toss")
        if gif_url:
            toss_embed.set_image(url=gif_url)
        await _safe_send(channel, embed=toss_embed)

        round_num = 0
        while True:
            round_num += 1
            prompt_a = (
                f"🎲 **Toss Time!** (Round {round_num})\n"
                f"Pick a number **1-5** — whoever is closest to my secret roll attacks first!\n"
                f"*(Reply with just the number)*"
            )
            prompt_b = prompt_a

            pick_a_task = asyncio.create_task(
                _dm_number(self.bot, player_a.user_id, prompt_a, set(range(1, 6)), TOSS_TIMEOUT)
            )
            pick_b_task = asyncio.create_task(
                _dm_number(self.bot, player_b.user_id, prompt_b, set(range(1, 6)), TOSS_TIMEOUT)
            )
            pick_a, pick_b = await asyncio.gather(pick_a_task, pick_b_task)

            # Handle timeouts
            if pick_a is None and pick_b is None:
                await _safe_send(
                    channel,
                    f"⌛ Both players failed to respond to the toss. **{player_a.name}** attacks first by default."
                )
                return "a"
            if pick_a is None:
                await _safe_send(
                    channel,
                    f"⌛ **{player_a.name}** didn't respond to the toss — **{player_b.name}** attacks first!"
                )
                return "b"
            if pick_b is None:
                await _safe_send(
                    channel,
                    f"⌛ **{player_b.name}** didn't respond to the toss — **{player_a.name}** attacks first!"
                )
                return "a"

            bot_roll = random.randint(1, 5)
            result = resolve_toss(pick_a, pick_b, bot_roll)

            winner_name = player_a.name if result == "a" else player_b.name
            toss_result_embed = discord.Embed(
                title="`🎉 Toss Result!`",
                description=(
                    f"Bot rolled **{bot_roll}**!\n"
                    f"**{player_a.name}** picked `{pick_a}` • "
                    f"**{player_b.name}** picked `{pick_b}`\n\n"
                    f"🥊 **{winner_name}** wins the toss and attacks first!"
                ),
                color=COLOR_TOSS,
            )
            gif_url = _misc_gif("toss")
            if gif_url:
                toss_result_embed.set_image(url=gif_url)
            await _safe_send(channel, embed=toss_result_embed)
            return result

    async def _run_singles_match(
        self,
        channel: discord.TextChannel,
        player_a: PlayerState,
        player_b: PlayerState,
    ) -> None:
        start_embed = discord.Embed(
            title="`⚔️ MATCH STARTING!`",
            description=(
                f"**{player_a.name}** vs **{player_b.name}**\n\n"
                f"Get ready! Both players will receive DMs for each turn.\n"
                f"📩 *Check your DMs — your toss prompt is on the way!*"
            ),
            color=COLOR_TOSS,
        )
        start_embed.set_footer(text="Slam Guru • Hand PvP • Singles Match")
        await _safe_send(channel, embed=start_embed)

        player_a.pin_lock_threshold = MIN_PIN_SCORE
        player_b.pin_lock_threshold = MIN_PIN_SCORE

        match = MatchState(
            mode="singles",
            match_id=str(uuid.uuid4()),
            channel_id=channel.id,
            guild_id=channel.guild.id,
            attacker=player_a,
            defender=player_b,
        )
        self.active_matches[channel.id] = match

        try:
            toss_winner = await self._run_toss(channel, player_a, player_b)
            if toss_winner == "b":
                match.attacker, match.defender = player_b, player_a
            await self._turn_loop(channel, match, "singles")
        finally:
            self.active_matches.pop(channel.id, None)

    async def _run_tag_match(
        self,
        channel: discord.TextChannel,
        captain_a_id: int,
        captain_a_name: str,
        captain_b_id: int,
        captain_b_name: str,
        partner_a_id: int,
        partner_a_name: str,
        partner_b_id: int,
        partner_b_name: str,
    ) -> None:

        captain_a  = PlayerState(user_id=captain_a_id,  name=captain_a_name,  pin_lock_threshold=MIN_PIN_SCORE)
        captain_b  = PlayerState(user_id=captain_b_id,  name=captain_b_name,  pin_lock_threshold=MIN_PIN_SCORE)
        partner_a  = PlayerState(user_id=partner_a_id,  name=partner_a_name,  pin_lock_threshold=MIN_PIN_SCORE)
        partner_b  = PlayerState(user_id=partner_b_id,  name=partner_b_name,  pin_lock_threshold=MIN_PIN_SCORE)

        team_a = TeamState(captain=captain_a, partner=partner_a)
        team_b = TeamState(captain=captain_b, partner=partner_b)

        # Announce match start with teams
        teams_embed = discord.Embed(
            title="`⚔️ TAG MATCH STARTING!`",
            description=(
                f"🔴 **Team Red**\n"
                f"Captain: **{captain_a_name}** │ Partner: **{partner_a_name}**\n\n"
                f"🔵 **Team Blue**\n"
                f"Captain: **{captain_b_name}** │ Partner: **{partner_b_name}**\n\n"
                f"*Captains start as Legal Men. Tags available via input `7` while attacking.*\n\n"
                f"📩 *Check your DMs — all players will receive prompts there!*"
            ),
            color=COLOR_LOBBY,
        )
        teams_embed.set_footer(text="Slam Guru • Hand PvP • Tag Match")
        await channel.send(embed=teams_embed)

        # ── Toss between captains ─────────────────────────────
        toss_winner = await self._run_toss(channel, captain_a, captain_b)

        if toss_winner == "a":
            match = MatchState(
                mode="tag",
                match_id=str(uuid.uuid4()),
                channel_id=channel.id,
                guild_id=channel.guild.id,
                attacker=team_a.active_player,
                defender=team_b.active_player,
                team_attacker=team_a,
                team_defender=team_b,
            )
        else:
            match = MatchState(
                mode="tag",
                match_id=str(uuid.uuid4()),
                channel_id=channel.id,
                guild_id=channel.guild.id,
                attacker=team_b.active_player,
                defender=team_a.active_player,
                team_attacker=team_b,
                team_defender=team_a,
            )

        self.active_matches[channel.id] = match

        try:
            await self._turn_loop(channel, match, "tag")
        finally:
            self.active_matches.pop(channel.id, None)

    async def _run_pin_sequence(
        self,
        channel: discord.TextChannel,
        match: MatchState,
        attacker_name: str,
        defender_name: str,
        mode: str,
    ) -> bool:
        """
        Interactive 3-count pin sequence.
        Both players DM numbers each count — same number = defender escapes.
        Mutates match state via finalize helpers.
        Returns True if pin succeeds (3-count), False if defender kicks out.
        """
        attacker = match.attacker
        defender = match.defender
        atk_max, def_max = get_pin_ranges(attacker.score)

        ann_embed = discord.Embed(
            title="`📌 PIN ATTEMPT!`",
            description=(
                f"**{attacker_name}** goes for the cover on **{defender_name}**!\n\n"
                f"Both players pick: `1-{atk_max}`\n"
                f"*Defender must match the attacker's number to escape!*"
            ),
            color=COLOR_TOSS,
        )
        gif = _misc_gif("pin_attempt")
        if gif:
            ann_embed.set_image(url=gif)
        ann_embed.set_footer(text=f"Slam Guru • Hand PvP • {mode.capitalize()} Match")
        await channel.send(embed=ann_embed)
        await asyncio.sleep(1.5)

        for count in range(1, 4):
            atk_prompt = (
                f"📌 **PIN COUNT {count}!** Pick a number **1-{atk_max}**\n"
                f"*(You have {TURN_TIMEOUT}s to reply)*"
            )
            def_prompt = (
                f"🛡️ **ESCAPE COUNT {count}!** Match the attacker's number to kick out!\n"
                f"Pick a number **1-{def_max}**\n"
                f"*(You have {TURN_TIMEOUT}s to reply)*"
            )

            atk_task = asyncio.create_task(
                _dm_number(self.bot, attacker.user_id, atk_prompt, set(range(1, atk_max + 1)), TURN_TIMEOUT)
            )
            def_task = asyncio.create_task(
                _dm_number(self.bot, defender.user_id, def_prompt, set(range(1, def_max + 1)), TURN_TIMEOUT)
            )
            atk_pick, def_pick = await asyncio.gather(atk_task, def_task)

            if atk_pick is None:
                atk_pick = random.randint(1, atk_max)
            if def_pick is None:
                def_pick = random.randint(1, def_max)

            escaped = atk_pick == def_pick

            if escaped:
                finalize_pin_failure(match)

                kickout_embed = discord.Embed(
                    title=f"`💥 KICKOUT AT COUNT {count}!`",
                    description=(
                        f"**{attacker_name}**: `{atk_pick}` vs **{defender_name}**: `{def_pick}`\n\n"
                        f"**{defender_name}** matches the number and kicks out! 💪"
                    ),
                    color=COLOR_DEFENDER_AHEAD,
                )
                kickout_embed.add_field(
                    name="📌 Pin Failed",
                    value=f"**{attacker_name}** needs **{match.defender.pin_lock_threshold} pts** to attempt another pin.",
                    inline=False,
                )
                kickout_embed.add_field(
                    name="▶️ Next Turn",
                    value=(
                        f"⚔️ Attacker: **{match.attacker.name}**\n"
                        f"🛡️ Defender: **{match.defender.name}**"
                    ),
                    inline=False,
                )
                gif = _misc_gif("kickout")
                if gif:
                    kickout_embed.set_image(url=gif)
                kickout_embed.set_footer(text=f"Slam Guru • Hand PvP • {mode.capitalize()} Match")
                await channel.send(embed=kickout_embed)
                return False

            if count < 3:
                count_label = "Can they survive?!" if count == 1 else "This could be it!!"
                count_embed = discord.Embed(
                    title=f"`📌 PIN COUNT: {count}{'!' * count}`",
                    description=(
                        f"**{attacker_name}**: `{atk_pick}` vs **{defender_name}**: `{def_pick}`\n\n"
                        f"{'📌 ' * count} *{count_label}*"
                    ),
                    color=COLOR_ATTACKER_AHEAD,
                )
                count_embed.set_footer(text=f"Slam Guru • Hand PvP • {mode.capitalize()} Match")
                await channel.send(embed=count_embed)
                await asyncio.sleep(2.0)
            else:
                finalize_pin_success(match)

                win_embed = discord.Embed(
                    title="`📌 1... 2... 3!!! IT'S OVER!`",
                    description=(
                        f"**{attacker_name}**: `{atk_pick}` vs **{defender_name}**: `{def_pick}`\n\n"
                        f"**{attacker_name}** WINS BY **PINFALL**! 🏆"
                    ),
                    color=COLOR_MATCH_OVER,
                )
                gif = _misc_gif("pin_win")
                if gif:
                    win_embed.set_image(url=gif)
                win_embed.set_footer(text=f"Slam Guru • Hand PvP • {mode.capitalize()} Match")
                await channel.send(embed=win_embed)
                return True

        return True

    async def _turn_loop(
        self,
        channel: discord.TextChannel,
        match: MatchState,
        mode: str,
    ) -> None:
        """
        Core game loop — alternates DM requests until match ends.
        """

        hot_tags_counter: dict[int, int] = {}
        move_counter: dict[int, dict[str, int]] = {}
        afk_warnings: dict[int, int] = {}
        bot = self.bot

        def _inc_move(uid: int, move: str) -> None:
            move_counter.setdefault(uid, {})
            move_counter[uid][move] = move_counter[uid].get(move, 0) + 1

        while not match.finished:
            attacker = match.attacker
            defender = match.defender

            cfg = await hand_config_mgr.get_config()
            engine_config = {
                "gap_table": {int(k): (v["name"], v["points"]) for k, v in cfg.get("gap_table", {}).items()},
                "min_pin_score": cfg.get("min_pin_score", 30),
                "auto_win_score": cfg.get("auto_win_score", 80),
                "max_recovery_uses": cfg.get("max_recovery_uses", 2),
                "recovery_debuff": cfg.get("recovery_debuff", 10),
            }
            max_afk: int = cfg.get("max_afk_warnings", MAX_AFK_WARNINGS)

            # ── Build prompts ─────────────────────────────────
            can_pin_this_turn = can_pin(attacker)
            pin_hint = " or `0` to **Pin**" if can_pin_this_turn else ""
            tag_hint = " or `7` to **Tag Out**" if mode == "tag" else ""

            attacker_score_info = (
                f"Your Score: **{attacker.score}** | Opponent: **{defender.score}**\n"
                f"{build_score_bar(attacker.score)} {attacker.score}/{AUTO_WIN_SCORE}"
            )
            if not can_pin_this_turn and attacker.score >= 20:
                attacker_score_info += (
                    f"\n*(Pin available at **{attacker.pin_lock_threshold} pts**)*"
                )

            attacker_prompt = (
                f"⚔️ **YOUR TURN — ATTACK!**\n"
                f"{attacker_score_info}\n\n"
                f"Pick a number **1-6**{pin_hint}{tag_hint}\n"
                f"*(You have {TURN_TIMEOUT}s to reply)*"
            )
            defender_prompt = (
                f"🛡️ **DEFEND YOURSELF!**\n"
                f"Your Score: **{defender.score}** | Opponent: **{attacker.score}**\n\n"
                f"Pick a number **1-6**\n"
                f"*(You have {TURN_TIMEOUT}s to reply)*"
            )

            # ── Determine valid attacker inputs ───────────────
            valid_atk: set[int] = set(range(0, 7)) if can_pin_this_turn else set(range(1, 7))
            if mode == "tag":
                valid_atk.add(7)

            # ── DM both players simultaneously ───────────────
            atk_task = asyncio.create_task(
                _dm_number(self.bot, attacker.user_id, attacker_prompt, valid_atk, TURN_TIMEOUT)
            )
            def_task = asyncio.create_task(
                _dm_number(self.bot, defender.user_id, defender_prompt, set(range(1, 7)), TURN_TIMEOUT)
            )
            atk_input, def_input = await asyncio.gather(atk_task, def_task)

            # ── AFK / Timeout handling ────────────────────────
            atk_afk = atk_input is None
            def_afk = def_input is None

            if atk_afk:
                afk_warnings[attacker.user_id] = afk_warnings.get(attacker.user_id, 0) + 1
            if def_afk:
                afk_warnings[defender.user_id] = afk_warnings.get(defender.user_id, 0) + 1

            atk_strikes = afk_warnings.get(attacker.user_id, 0)
            def_strikes = afk_warnings.get(defender.user_id, 0)

            # Both hit the limit simultaneously → cancel, no result
            if atk_afk and def_afk and atk_strikes >= max_afk and def_strikes >= max_afk:
                await channel.send(
                    f"⚠️ **Both players went AFK!** Match has been **cancelled** — no result recorded."
                )
                match.finished = True
                return

            # Attacker hit the limit → forfeit
            if atk_afk and atk_strikes >= max_afk:
                match.finished = True
                match.winner_id = defender.user_id
                match.winner_name = defender.name
                match.result_type = "forfeit"
                await channel.send(
                    f"☠️ **{attacker.name}** went AFK {atk_strikes} times — "
                    f"**{defender.name}** wins by forfeit!"
                )
                final_embed = _build_final_embed(match, defender.name, "forfeit")
                gif_url = _misc_gif("timeout_forfeit")
                if gif_url:
                    final_embed.set_image(url=gif_url)
                await channel.send(embed=final_embed)
                await _record_match_result(
                    match, defender, attacker, "forfeit",
                    mode == "tag", hot_tags_counter.get(defender.user_id, 0)
                )
                return

            # Defender hit the limit → forfeit (attacker wins)
            if def_afk and def_strikes >= max_afk:
                match.finished = True
                match.winner_id = attacker.user_id
                match.winner_name = attacker.name
                match.result_type = "forfeit"
                await channel.send(
                    f"☠️ **{defender.name}** went AFK {def_strikes} times — "
                    f"**{attacker.name}** wins by forfeit!"
                )
                final_embed = _build_final_embed(match, attacker.name, "forfeit")
                gif_url = _misc_gif("timeout_forfeit")
                if gif_url:
                    final_embed.set_image(url=gif_url)
                await channel.send(embed=final_embed)
                await _record_match_result(
                    match, attacker, defender, "forfeit",
                    mode == "tag", hot_tags_counter.get(attacker.user_id, 0)
                )
                return

            # AFK warning(s) — auto-pick and announce
            if atk_afk:
                atk_input = random.randint(1, 6)
                if can_pin_this_turn and atk_input == 0:
                    atk_input = random.randint(1, 6)
                await channel.send(
                    f"⚠️ **{attacker.name}** didn't respond! "
                    f"(AFK Warning **{atk_strikes}/{max_afk}**) — auto-picked `{atk_input}`."
                )
                try:
                    auser = bot.get_user(attacker.user_id) or await bot.fetch_user(attacker.user_id)
                    await auser.send(
                        f"⚠️ **AFK Warning {atk_strikes}/{max_afk}** — "
                        f"you didn't respond in time! "
                        f"{'One more AFK and you forfeit!' if atk_strikes >= max_afk else 'Respond next turn!'}"
                    )
                except Exception:
                    pass

            if def_afk:
                def_input = random.randint(1, 6)
                await channel.send(
                    f"⚠️ **{defender.name}** didn't respond! "
                    f"(AFK Warning **{def_strikes}/{max_afk}**) — auto-picked `{def_input}`."
                )
                try:
                    duser = bot.get_user(defender.user_id) or await bot.fetch_user(defender.user_id)
                    await duser.send(
                        f"⚠️ **AFK Warning {def_strikes}/{max_afk}** — "
                        f"you didn't respond in time! "
                        f"{'One more AFK and you forfeit!' if def_strikes >= max_afk else 'Respond next turn!'}"
                    )
                except Exception:
                    pass

            # Capture UIDs and names before engine mutates match state
            atk_uid_before  = attacker.user_id
            def_uid_before  = defender.user_id
            atk_name_before = attacker.name
            def_name_before = defender.name

            assert atk_input is not None and def_input is not None
            result = process_turn(match, atk_input, def_input, engine_config)

            # ── Pin attempted below threshold → retry attacker input ──────
            if result.pin_attempted and result.pin_invalid:
                await channel.send(
                    f"❌ **{atk_name_before}**, you need **{match.attacker.pin_lock_threshold} pts** to attempt a Pin! "
                    f"Re-entering your turn — pick `1-6`."
                )
                retry_prompt = (
                    f"⚠️ **Pin rejected!** You need {match.attacker.pin_lock_threshold} pts first.\n"
                    f"Pick a number **1–6** for this turn:"
                )
                atk_input = await _dm_number(
                    self.bot, attacker.user_id, retry_prompt, set(range(1, 7)), TURN_TIMEOUT
                )
                if atk_input is None:
                    atk_input = random.randint(1, 6)
                result = process_turn(match, atk_input, def_input, engine_config)

            # ── Interactive pin sequence ─────────────────────────
            if result.pin_attempted and not result.pin_invalid:
                pin_success = await self._run_pin_sequence(
                    channel, match, atk_name_before, def_name_before, mode,
                )
                if not pin_success:
                    await asyncio.sleep(1.5)
                    continue
                # Pin succeeded — match.finished is True, fall through
            else:
                if result.hot_tag:
                    hot_tags_counter[atk_uid_before] = hot_tags_counter.get(atk_uid_before, 0) + 1

                if not result.pin_attempted and not result.tag_happened:
                    if result.move_name == "Blocked":
                        _inc_move(def_uid_before, "Blocked")
                    elif result.move_name:
                        _inc_move(atk_uid_before, result.move_name)

                # ── Post turn embed ───────────────────────────────
                turn_embed = _build_turn_embed(
                    result=result,
                    match=match,
                    turn_number=match.turn_number,
                    attacker_name=atk_name_before,
                    defender_name=def_name_before,
                    mode=mode,
                )
                await channel.send(embed=turn_embed)
                await asyncio.sleep(1.5)

            # ── Match over? ───────────────────────────────────
            if match.finished:
                winner_player = match.attacker if match.winner_id == match.attacker.user_id else match.defender
                loser_player  = match.defender if match.winner_id == match.attacker.user_id else match.attacker

                winner_moves = move_counter.get(winner_player.user_id, {})
                loser_moves  = move_counter.get(loser_player.user_id, {})

                winner_gif = await _get_winner_gif(winner_player.user_id, match.result_type or "unknown")
                final_embed = _build_final_embed(
                    match,
                    match.winner_name or "Unknown",
                    match.result_type or "unknown",
                    winner_gif=winner_gif,
                )
                await channel.send(embed=final_embed)

                def _raw_line(p: PlayerState, mv: dict, is_winner: bool) -> str:
                    vals = ", ".join(str(v) for v in [
                        1,
                        1 if is_winner else 0,
                        0 if is_winner else 1,
                        mv.get("Blocked",  0),
                        mv.get("Punch",    0),
                        mv.get("Kick",     0),
                        mv.get("Grapple",  0),
                        mv.get("RKO",      0),
                        mv.get("Finisher", 0),
                    ])
                    return f"{p.user_id}, {vals}"

                await channel.send(
                    "**Raw Match Statistics**\n"
                    "```\n"
                    f"{_raw_line(winner_player, winner_moves, True)}\n"
                    f"{_raw_line(loser_player,  loser_moves,  False)}\n"
                    "```"
                )

                await _record_match_result(
                    match,
                    winner_player,
                    loser_player,
                    match.result_type or "unknown",
                    mode == "tag",
                    hot_tags_counter.get(winner_player.user_id, 0),
                    winner_moves=winner_moves,
                    loser_moves=loser_moves,
                )
                return


async def setup(bot: commands.Bot):
    await bot.add_cog(Hand(bot))
    logger.info("Hand cog loaded successfully")
