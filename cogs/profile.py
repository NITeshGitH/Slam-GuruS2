import discord
from discord.ext import commands
from discord import app_commands
from cogs.leaderboard import LeaderboardDatabaseService
from db import db
from utilss.bot_utils import with_database_retry, safe_send, check_rate_and_reply, stamped_embed
from utilss.checks import check_maintenance
import logging
import traceback
from typing import Optional
from cogs.ring import get_league_info
from utilss.activity import get_title, get_next_title
from datetime import datetime, timezone
from views.hand_views import HandStatsView

logger = logging.getLogger(__name__)
COMMAND_COOLDOWN = 3

class ProfileDatabaseService:
    @staticmethod
    @with_database_retry()
    async def get_user_data(user_id):
        return await db.users.find_one({"user_id": user_id})

class Profile(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="profile", description="View your player profile, including stats, rank, and team value.")
    @check_maintenance()
    @app_commands.describe(user="Optional: The user whose profile you want to view (defaults to yourself)")
    async def profile(self, interaction: discord.Interaction, user: Optional[discord.User] = None):
        user_id = str(interaction.user.id)
        target_user = user or interaction.user
        if not await check_rate_and_reply(interaction, user_id, "profile", 1, COMMAND_COOLDOWN):
            return
        try:
            await interaction.response.defer(thinking=True)

            target_user_id = str(target_user.id)
            user_data = await ProfileDatabaseService.get_user_data(target_user_id)
            if not user_data:
                message = (f"{target_user.display_name} doesn't have an account yet."
                           if user else "You don't have an account yet. Use `/reset` to create one.")
                await interaction.followup.send(message, ephemeral=True)
                return

            selected_cards = user_data.get("selected_cards", []) if isinstance(user_data, dict) else []
            team_value = sum(card.get("sale_value", 0) for card in selected_cards)
            team_ovr = int(sum(card.get("ovr", 0) for card in selected_cards) / 3) if selected_cards else 0
            balance = user_data.get("balance", 0) if isinstance(user_data, dict) else 0
            win_streak = user_data.get("battle_streak", 0) if isinstance(user_data, dict) else 0
            # Use the efficient ranking function from the Leaderboard service
            trophies = user_data.get("trophies", 0) if isinstance(user_data, dict) else 0
            league_info = get_league_info(trophies)
            global_ranking, _ = await LeaderboardDatabaseService.get_user_rank_by_team_value(target_user_id)

            # Activity stats
            activity = user_data.get("activity", {}) if isinstance(user_data, dict) else {}

            # Atlas stats
            atlas_games = activity.get("atlas_games", 0)
            atlas_wins = activity.get("atlas_wins", 0)
            atlas_wr = round((atlas_wins / atlas_games * 100), 1) if atlas_games > 0 else 0

            # Trivia stats
            trivia_correct = user_data.get("trivia_correct", 0) if isinstance(user_data, dict) else 0
            trivia_total = user_data.get("trivia_total", 0) if isinstance(user_data, dict) else 0
            trivia_acc = round((trivia_correct / trivia_total * 100), 1) if trivia_total > 0 else 0

            # Ring activity stats
            ring_matches = activity.get("ring_matches", 0)
            ring_wins = activity.get("ring_wins", 0)
            ring_losses = activity.get("ring_losses", 0)
            ring_wr = round((ring_wins / ring_matches * 100), 1) if ring_matches > 0 else 0

            # Title based on ring wins
            current_title = get_title(ring_wins)
            next_title = get_next_title(ring_wins)

            # Recent Form — last 3 ring matches as ❎/✅
            ring_history = user_data.get("ring_history", []) if isinstance(user_data, dict) else []
            recent_results = ring_history[-3:] if ring_history else []
            if recent_results:
                form_str = " ".join("`✅`" if m.get("result") == "win" else "`❎`" for m in recent_results)
            else:
                form_str = "No matches yet"

            embed = stamped_embed(color=discord.Color.gold())
            embed.description = (
                f"**{current_title['name']}**"
                + (
                    f" → *{next_title['ring_wins'] - ring_wins} wins to {next_title['name']}*"
                    if next_title else ""
                )
            )
            embed.set_author(
                name=f"{target_user.display_name}'s Slam Guru Profile",
                icon_url=target_user.display_avatar.url,
            )

            # ── Row 1: Identity ──────────────────────────────────────────────
            embed.add_field(name="`🌍` Global Rank",  value=f"*#{global_ranking}*",           inline=True)
            embed.add_field(name="`💰` Purse",         value=f"*{balance:,}* <:wcoin:1345744175068352543>", inline=True)
            embed.add_field(name="`🔥` Win Streak",    value=f"*{win_streak}*",                inline=True)

            # ── Row 2: Team ──────────────────────────────────────────────────
            embed.add_field(name="`⚔️` Team OVR",     value=f"*{team_ovr}*",                  inline=True)
            embed.add_field(name="`💎` Team Value",    value=f"*{team_value:,}* <:wcoin:1345744175068352543>", inline=True)
            embed.add_field(name="\u200b",           value="\u200b",                           inline=True)

            # ── Row 3: Ring ──────────────────────────────────────────────────
            embed.add_field(
                name="`🥊` Ring Match",
                value=f"W *{ring_wins}* · L *{ring_losses}* · WR *{ring_wr}%*",
                inline=True,
            )
            embed.add_field(
                name="`🏆` League",
                value=f"{league_info['name']} · *{trophies}* `🏆`",
                inline=True,
            )
            embed.add_field(name="`📈` Recent Form",  value=form_str or "No matches yet",        inline=True)

            # ── Row 4: Activities ────────────────────────────────────────────
            embed.add_field(
                name="`🌐` Atlas",
                value=f"G *{atlas_games}* · W *{atlas_wins}* · WR *{atlas_wr}%*",
                inline=True,
            )
            embed.add_field(
                name="`🧠` Trivia",
                value=f"*{trivia_correct}* / *{trivia_total}* correct · *{trivia_acc}%*",
                inline=True,
            )
            embed.add_field(name="\u200b", value="\u200b", inline=True)

            creation_date = user_data.get("created_at") if isinstance(user_data, dict) else None
            footer_text = f"Slam Guru • {target_user.display_name}"
            if creation_date and isinstance(creation_date, datetime):
                footer_text += f" · Joined {creation_date.strftime('%b %d, %Y')}"
            embed.set_footer(text=footer_text, icon_url=target_user.display_avatar.url)

            hand_view = HandStatsView(target_user=target_user)
            await interaction.followup.send(embed=embed, view=hand_view)
            logger.info(f"Profile displayed for {target_user_id} by {user_id}")

        except Exception as e:
            logger.error(f"Error in profile command: {e}\n{traceback.format_exc()}")
            await safe_send(interaction, "An error occurred. Please try again later.", ephemeral=True)

async def setup(bot):
    await bot.add_cog(Profile(bot))
    logger.info("Profile cog loaded successfully")