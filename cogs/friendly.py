import discord
from discord.ext import commands
from discord import app_commands
import logging
import asyncio
from typing import cast
from datetime import datetime, timezone, timedelta

from db import db
from config import check_rate_limit, HOME_GUILD_ID, SUPPORT_SERVER_LINK
from utilss.checks import check_maintenance
from .gameplay_pve import RingBattleHandler
from .gameplay_utils import CardSelectView

logger = logging.getLogger(__name__)

# 30-minute cooldown (same as /ring), but NO daily match limit
FRIENDLY_COOLDOWN_SECONDS = 1800


class Friendly(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    # ── Helper: highest OVR card ──────────────────────────────────────
    def get_highest_ovr_card(self, cards):
        if not cards:
            return None
        return max(cards, key=lambda c: c.get('ovr', 0))

    # ── Helper: progress bar (duplicated from Ring to keep cogs independent) ─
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

    # ── Helper: display battle logs (adapted from Ring) ───────────────
    async def display_friendly_battle_logs(
        self,
        interaction: discord.Interaction,
        round_logs,
        fighter1_name,
        fighter2_name,
        handler,
    ):
        """Display battle logs with enhanced visual formatting, branded for friendly matches."""
        current_round_data = {
            "round_num": 0,
            "actions": [],
            "lockup": None,
            "damage": [],
            "status": None,
        }

        rounds_data = []

        for log in round_logs:
            if log.startswith("**Initial Status:**"):
                current_round_data["status"] = log
                rounds_data.append(current_round_data.copy())
                current_round_data = {"round_num": 0, "actions": [], "lockup": None, "damage": [], "status": None}
            elif log.startswith("**Round"):
                if current_round_data["round_num"] > 0:
                    rounds_data.append(current_round_data.copy())
                round_num = int(log.split("**Round ")[1].split("**")[0])
                current_round_data = {"round_num": round_num, "actions": [], "lockup": None, "damage": [], "status": None}
            elif "chooses" in log:
                current_round_data["actions"].append(log)
            elif "lock-up" in log or "Collision" in log:
                current_round_data["lockup"] = log
            elif "uses" in log and "damage" in log:
                current_round_data["damage"].append(log)
            elif log.startswith("**Status after"):
                current_round_data["status"] = log
            elif "WINNER" in log or "TIME LIMIT" in log:
                current_round_data["status"] = log

        if current_round_data["round_num"] > 0 or current_round_data.get("status"):
            rounds_data.append(current_round_data)

        batch_size = 3
        for i in range(0, len(rounds_data), batch_size):
            batch = rounds_data[i : i + batch_size]

            try:
                batch_message = None

                for round_index, round_data in enumerate(batch):
                    embed = discord.Embed(
                        title=f"`🤝 Friendly Match: {fighter1_name} vs. {fighter2_name}`",
                        color=discord.Color.from_rgb(0, 206, 209),
                        timestamp=datetime.now(timezone.utc),
                    )

                    for idx in range(round_index + 1):
                        current_round = batch[idx]
                        field_name = ""
                        field_value = ""

                        if current_round["round_num"] == 0 and "Initial Status" in str(current_round.get("status", "")):
                            status_lines = current_round["status"].split("\n")
                            if len(status_lines) >= 3:
                                f1_stats, f2_stats = status_lines[1], status_lines[2]
                                f1_hp = int(f1_stats.split("HP ")[1].split(",")[0])
                                f1_stamina = int(f1_stats.split("Stamina ")[1].split(",")[0])
                                f1_momentum = int(f1_stats.split("Momentum ")[1])
                                f2_hp = int(f2_stats.split("HP ")[1].split(",")[0])
                                f2_stamina = int(f2_stats.split("Stamina ")[1].split(",")[0])
                                f2_momentum = int(f2_stats.split("Momentum ")[1])

                                hp_bar_1 = self.create_progress_bar(f1_hp, 1000, 10)
                                stamina_bar_1 = self.create_progress_bar(f1_stamina, 100, 8)
                                hp_bar_2 = self.create_progress_bar(f2_hp, 1000, 10)
                                stamina_bar_2 = self.create_progress_bar(f2_stamina, 100, 8)

                                field_name = "`⚔️ Initial Status`"
                                field_value = (
                                    f"**{fighter1_name}**\n`❤️ HP: {f1_hp}/1000 {hp_bar_1}`\n`⚡ Stamina: {f1_stamina}/100 {stamina_bar_1}`\n`🔥 Momentum: {f1_momentum}`\n\n"
                                    f"**{fighter2_name}**\n`❤️ HP: {f2_hp}/1000 {hp_bar_2}`\n`⚡ Stamina: {f2_stamina}/100 {stamina_bar_2}`\n`🔥 Momentum: {f2_momentum}`"
                                )

                        elif current_round["round_num"] > 0:
                            round_text = "\n"
                            if current_round["actions"]:
                                for action in current_round["actions"]:
                                    round_text += f"{action.replace('`', '**').replace('chooses', '➜')}\n"

                            if current_round["lockup"]:
                                lockup = (
                                    "✅ " + current_round["lockup"]
                                    if "wins" in current_round["lockup"]
                                    else "💥 " + current_round["lockup"]
                                )
                                round_text += f"\n{lockup}\n"

                            if current_round["damage"]:
                                round_text += "\n" + "\n".join([f"💢 {dmg}" for dmg in current_round["damage"]]) + "\n"

                            if current_round["status"] and "Status after" in current_round["status"]:
                                status_lines = current_round["status"].split("\n")
                                if len(status_lines) >= 3:
                                    f1_stats, f2_stats = status_lines[1], status_lines[2]
                                    try:
                                        f1_hp = int(f1_stats.split("HP ")[1].split(",")[0])
                                        f1_stamina = int(f1_stats.split("Stamina ")[1].split(",")[0])
                                        f1_momentum = int(f1_stats.split("Momentum ")[1])
                                        f2_hp = int(f2_stats.split("HP ")[1].split(",")[0])
                                        f2_stamina = int(f2_stats.split("Stamina ")[1].split(",")[0])
                                        f2_momentum = int(f2_stats.split("Momentum ")[1])

                                        hp_bar_1 = self.create_progress_bar(f1_hp, 1000, 10)
                                        hp_bar_2 = self.create_progress_bar(f2_hp, 1000, 10)

                                        round_text += (
                                            f"\n`📊 Status:`\n"
                                            f"`{fighter1_name}: ❤️:{f1_hp} {hp_bar_1}|⚡:{f1_stamina}|🔥:{f1_momentum}`\n"
                                            f"`{fighter2_name}: ❤️:{f2_hp} {hp_bar_2}|⚡:{f2_stamina}|🔥:{f2_momentum}`\n"
                                        )
                                        if "WINNER" not in str(current_round.get("status", "")) and "TIME LIMIT" not in str(current_round.get("status", "")):
                                            round_text += "`----------------------------------------------`"
                                    except (IndexError, ValueError):
                                        pass

                            field_name = f"`🔔 Round {current_round['round_num']}`"
                            field_value = round_text

                        if field_name and field_value:
                            embed.add_field(name=field_name, value=field_value, inline=False)

                        if current_round.get("status") and ("WINNER" in current_round["status"] or "TIME LIMIT" in current_round["status"]):
                            winner_text = current_round["status"]
                            if "WINNER" in winner_text:
                                winner_name = winner_text.split("WINNER: ")[1].replace("**", "")
                                embed.add_field(
                                    name="`🏆 Match Result`",
                                    value=f"**{winner_name}** has won the match!",
                                    inline=False,
                                )
                            else:
                                embed.add_field(
                                    name="`⏰ Match Result`",
                                    value="The match has ended due to time limit!",
                                    inline=False,
                                )

                    if batch[0]["round_num"] == 0:
                        embed.set_footer(text="Friendly Match • Opening Bell • No stats affected")
                    else:
                        embed.set_footer(text=f"Friendly Match • Round {batch[0]['round_num']} • No stats affected")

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
                logger.error(
                    f"Error displaying friendly battle logs for batch starting at round {batch[0]['round_num']}: {e}",
                    exc_info=True,
                )
                try:
                    channel = cast(discord.TextChannel, interaction.channel)
                    await channel.send("An error occurred while displaying match results.")
                except discord.HTTPException:
                    pass

    # ── The /friendly command ─────────────────────────────────────────
    @app_commands.command(
        name="friendly",
        description="Challenge another player to a casual, non-ranked friendly match!",
    )
    @app_commands.describe(opponent="The player you want to challenge")
    @check_maintenance()
    async def friendly(self, interaction: discord.Interaction, opponent: discord.Member):
        if not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message(
                "This command can only be used in text channels.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(thinking=True)
        user_id = str(interaction.user.id)
        opponent_id = str(opponent.id)

        # ── Basic validations ─────────────────────────────────────────
        if opponent.id == interaction.user.id:
            await interaction.followup.send(
                "You can't challenge yourself to a friendly match!",
                ephemeral=True,
            )
            return

        if opponent.bot:
            await interaction.followup.send(
                "You can't challenge a bot to a friendly match!",
                ephemeral=True,
            )
            return

        # ── Rate limit (in-memory, 30 min window) ────────────────────
        if not await check_rate_limit(user_id, "friendly", 1, FRIENDLY_COOLDOWN_SECONDS):
            await interaction.followup.send(
                "You're on cooldown for friendly matches! Please wait before trying again.",
                ephemeral=True,
            )
            return

        try:
            # ── Fetch both users from DB ──────────────────────────────
            user_data = await db.users.find_one({"user_id": user_id})
            opponent_data = await db.users.find_one({"user_id": opponent_id})

            if not user_data:
                await interaction.followup.send(
                    "You don't have an account yet. Use `/reset` to start your journey!",
                    ephemeral=True,
                )
                return

            if not opponent_data:
                await interaction.followup.send(
                    f"{opponent.mention} doesn't have an account yet. They need to use `/reset` first!",
                    ephemeral=True,
                )
                return

            # ── Card checks ───────────────────────────────────────────
            user_cards = user_data.get("cards", []) if isinstance(user_data, dict) else []
            opponent_cards = opponent_data.get("cards", []) if isinstance(opponent_data, dict) else []

            if len(user_cards) < 3:
                await interaction.followup.send(
                    f"You need at least 3 cards in your inventory to play a friendly match. You currently have {len(user_cards)}.",
                    ephemeral=True,
                )
                return

            if len(opponent_cards) < 3:
                await interaction.followup.send(
                    f"{opponent.mention} needs at least 3 cards in their inventory. They currently have {len(opponent_cards)}.",
                    ephemeral=True,
                )
                return

            # ── Opponent's champion: highest OVR (auto-selected) ──────
            opponent_card = self.get_highest_ovr_card(opponent_cards)
            if not opponent_card:
                await interaction.followup.send(
                    f"Could not find a valid card for {opponent.mention}.",
                    ephemeral=True,
                )
                return

            opponent_moves_count = sum(1 for move in opponent_card.get("moves", []) if move)
            if opponent_moves_count < 3:
                await interaction.followup.send(
                    f"{opponent.mention}'s best card (**{opponent_card['player_name']}**) doesn't have enough trained moves (needs at least 3). They should use `/train`!",
                    ephemeral=True,
                )
                return

            # ── Invoker picks their card ──────────────────────────────
            card_select_view = CardSelectView(user_cards, user_id)
            select_msg = await interaction.followup.send(
                f"{interaction.user.mention}, select your champion for the friendly match against {opponent.mention}'s **{opponent_card['player_name']}** (OVR {opponent_card.get('ovr', 0)}):",
                view=card_select_view,
            )
            if select_msg is None:
                await interaction.followup.send(
                    "Failed to send card selection message. Please try again.",
                    ephemeral=True,
                )
                return
            card_select_view.message = select_msg
            await card_select_view.wait()
            user_card = card_select_view.selected_card

            if not user_card:
                await interaction.edit_original_response(
                    content="Friendly match canceled — you did not select a wrestler.",
                    view=None,
                )
                return

            # ── Validate invoker's card moves ─────────────────────────
            moves_count = sum(1 for move in user_card.get("moves", []) if move)
            if moves_count < 3:
                await interaction.followup.send(
                    embed=discord.Embed(
                        title="`❌ Not Enough Moves`",
                        description=(
                            f"Your champion **{user_card['player_name']}** needs at least 3 trained moves to compete. "
                            f"Use `/train` to prepare them!"
                        ),
                        color=discord.Color.from_rgb(119, 136, 153),
                    ),
                )
                return

            # ── Show selection confirmation & pre-match card ──────────
            try:
                selection_embed = discord.Embed(
                    title="`🤝 Champion Selected!`",
                    description=f"You have chosen **{user_card['player_name']}** for the friendly match!",
                    color=discord.Color.from_rgb(0, 206, 209),
                )
                selection_embed.set_thumbnail(url=user_card.get("card_image_url"))
                selection_embed.add_field(name="OVR", value=user_card.get("ovr", 0), inline=True)
                selection_embed.add_field(name="Style", value=user_card.get("style", "N/A"), inline=True)
                selection_embed.set_footer(text="Setting up the friendly match...")
                await interaction.edit_original_response(content=None, embed=selection_embed, view=None)
            except (discord.HTTPException, discord.NotFound) as e:
                logger.warning(f"Could not edit original response for friendly match (user {user_id}): {e}")

            # ── Pre-match embed ───────────────────────────────────────
            pre_match_embed = discord.Embed(
                title="`🤝 Friendly Match Starting!`",
                color=discord.Color.from_rgb(0, 206, 209),
            )
            pre_match_embed.add_field(
                name="Your Champion",
                value=f"{interaction.user.mention}\n`{user_card['player_name']} [OVR: {user_card['ovr']}]`",
                inline=True,
            )
            pre_match_embed.add_field(
                name="Opponent's Champion",
                value=f"{opponent.mention}\n`{opponent_card['player_name']} [OVR: {opponent_card['ovr']}]`",
                inline=True,
            )
            pre_match_embed.set_footer(text="Friendly Match • No stats affected • The bell is about to ring!")

            await interaction.followup.send(embed=pre_match_embed)

            await asyncio.sleep(2)

            # ── Run simulation ────────────────────────────────────────
            handler = RingBattleHandler(
                self.bot,
                interaction,
                interaction.user,
                user_card,
                opponent_card,
                opponent.display_name,
            )

            round_logs = await handler.run_simulation()

            # ── Display battle logs ───────────────────────────────────
            await self.display_friendly_battle_logs(
                interaction,
                round_logs,
                user_card["player_name"],
                opponent_card["player_name"],
                handler,
            )

            # ── Determine winner ──────────────────────────────────────
            if handler.fighter1.health > 0 and handler.fighter2.health <= 0:
                is_win = True
            elif handler.fighter2.health > 0 and handler.fighter1.health <= 0:
                is_win = False
            else:
                is_win = handler.fighter1.health > handler.fighter2.health

            # ── Result embed (no trophies, no stats) ──────────────────
            if is_win:
                result_embed = discord.Embed(
                    title="`🤝 Friendly Match Result`",
                    description=(
                        f"**{user_card['player_name']}** defeated **{opponent_card['player_name']}** "
                        f"in a friendly match! Great battle, {interaction.user.mention}! 🎉"
                    ),
                    color=discord.Color.from_rgb(0, 206, 209),
                )
            else:
                result_embed = discord.Embed(
                    title="`🤝 Friendly Match Result`",
                    description=(
                        f"**{opponent_card['player_name']}** defeated **{user_card['player_name']}** "
                        f"in a friendly match. Better luck next time, {interaction.user.mention}!"
                    ),
                    color=discord.Color.from_rgb(119, 136, 153),
                )

            result_embed.set_footer(
                text="Friendly Match • No stats affected",
                icon_url=interaction.user.display_avatar.url,
            )

            await interaction.followup.send(embed=result_embed)

            # Promote support server if outside home guild
            if interaction.guild_id != HOME_GUILD_ID:
                await interaction.followup.send(
                    f"🎮 For help & support, join our server: {SUPPORT_SERVER_LINK}"
                )

        except Exception as e:
            logger.error(f"Error in /friendly command for user {user_id}: {e}", exc_info=True)
            if not interaction.response.is_done():
                await interaction.followup.send(
                    "An unexpected error occurred while processing your friendly match. Please try again later.",
                    ephemeral=True,
                )
            else:
                try:
                    await interaction.edit_original_response(
                        content="An unexpected error occurred. The friendly match could not be completed.",
                        embed=None,
                        view=None,
                    )
                except discord.HTTPException:
                    pass


async def setup(bot):
    await bot.add_cog(Friendly(bot))
    logger.info("Friendly cog loaded successfully")
