import discord
from discord.ext import commands
from discord import app_commands
from db import db
from config import HOME_GUILD_ID, SUPPORT_SERVER_LINK
from functools import wraps
import logging
import traceback
from datetime import datetime, timezone
import os
import asyncio, random
from typing import Optional, Union

logger = logging.getLogger(__name__)

from .gameplay_utils import (
    ConfirmBattleView, CardSelectView, OpenChallengeView, STYLE_EMOJIS, Fighter,
    WIN_REWARD, LOSS_REWARD, TeamConfirmView
)
from .gameplay_1v1 import BattleRoundHandler
from .gameplay_royal import BattleRoyalHandler
from .gameplay_team import TeamBattleHandler
from utilss.history import log_battle_result
from utilss.checks import check_maintenance
from .gameplay_utils import TeamSetupView

# Decorator for database operation retries
def with_database_retry(max_retries=3, retry_delay=1.0):
    def decorator(func):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            for attempt in range(max_retries):
                try:
                    return await func(*args, **kwargs)
                except Exception as e:
                    if attempt < max_retries - 1:
                        logger.warning(f"Database operation failed, retrying ({attempt + 1}/{max_retries}): {e}")
                        await asyncio.sleep(retry_delay)
                    else:
                        logger.error(f"Database operation failed after {max_retries} attempts: {e}")
                        logger.error(traceback.format_exc())
                        raise
        return wrapper
    return decorator

# Database service class
class GameplayDatabaseService:
    @staticmethod
    @with_database_retry()
    async def get_user_data(user_id): # type: ignore
        """Get user data with retry mechanism"""
        return await db.users.find_one({"user_id": str(user_id)})

    @staticmethod
    @with_database_retry()
    async def update_battle_stats(user_id, is_winner, coins_reward):
        """Update user battle stats with retry mechanism"""
        if is_winner:
            update_query = {
                "$inc": {
                    "battles_won": 1,
                    "balance": coins_reward,
                    "battle_streak": 1
                }
            }
        else:
            update_query = {
                "$inc": {
                    "battles_lost": 1,
                    "balance": coins_reward
                },
                "$set": {"battle_streak": 0}
            }

        await db.users.update_one(
            {"user_id": str(user_id)},
            update_query,
            upsert=True
        )

    @staticmethod
    @with_database_retry()
    async def apply_inactivity_penalty(user_id, penalty_amount: int):
        """Apply a coin penalty (negative balance increment) for inactivity.""" # type: ignore
        await db.users.update_one(
            {"user_id": str(user_id)},
            {"$inc": {"balance": -abs(penalty_amount)}}
        )

class GamePlay(commands.Cog):
    battle_group = app_commands.Group(name="battle", description="Wrestling battle commands")

    def __init__(self, bot):
        self.bot = bot
        self.active_battles = {}
        logger.info("GamePlay cog initialized")

    async def _get_battle_participants(self, interaction: discord.Interaction, opponent: Optional[Union[discord.User, discord.Member]]):
        """Handles participant validation and the challenge process (direct vs. open)."""
        challenger: Union[discord.User, discord.Member] = interaction.user

        # Validate opponent if it's a direct challenge
        if opponent:
            if opponent.id == challenger.id:
                await interaction.followup.send("You can't battle yourself!", ephemeral=True)
                return None, None, None, None
            if opponent.bot:
                await interaction.followup.send("You can't battle a bot!", ephemeral=True)
                return None, None, None, None

        # Fetch and validate challenger's data
        challenger_data = await GameplayDatabaseService.get_user_data(challenger.id)
        if not challenger_data or not (challenger_data.get("selected_cards") if isinstance(challenger_data, dict) else None):
            await interaction.followup.send("You need to set up your team first! Use the `/select` command.", ephemeral=True)
            return None, None, None, None

        # Handle direct challenge
        if opponent:
            opponent_data = await GameplayDatabaseService.get_user_data(opponent.id)
            if not opponent_data or not (opponent_data.get("selected_cards") if isinstance(opponent_data, dict) else None):
                await interaction.followup.send(f"{opponent.display_name} hasn't set up their team yet!", ephemeral=True)
                return None, None, None, None

            confirm_view = ConfirmBattleView(str(challenger.id), str(opponent.id))
            challenge_embed = discord.Embed(
                title="`💥 BATTLE TIME 💥`",
                description=f"{challenger.display_name} challenges {opponent.display_name} to a wrestling match!",
                color=discord.Color.gold()
            ).set_footer(text="Challenge expires in 60 seconds")
            
            msg = await interaction.followup.send(f"{opponent.mention}, you've been challenged!", embed=challenge_embed, view=confirm_view)
            confirm_view.message = msg
            await confirm_view.wait()

            if not confirm_view.accepted:
                logger.info(f"Battle challenge from {challenger.id} to {opponent.id} was not accepted.")
                return None, None, None, None
            
            return challenger, opponent, challenger_data, opponent_data

        # Handle open challenge
        else:
            open_view = OpenChallengeView(self.bot, str(challenger.id), interaction)
            challenge_embed = discord.Embed(
                title="`🔥 OPEN CHALLENGE 🔥`",
                description=f"{challenger.mention} has issued an open challenge!",
                color=discord.Color.gold()
            ).set_footer(text="Challenge expires in 60 seconds")

            msg = await interaction.followup.send(embed=challenge_embed, view=open_view)
            open_view.message = msg
            await open_view.wait()

            if not open_view.accepted_by:
                logger.info(f"Open challenge by {challenger.id} expired.")
                return None, None, None, None

            opponent = open_view.accepted_by_user
            opponent_data = open_view.opponent_data
            return challenger, opponent, challenger_data, opponent_data

    async def _select_wrestlers(self, interaction: discord.Interaction, challenger: Union[discord.User, discord.Member], opponent: Union[discord.User, discord.Member], challenger_data: dict, opponent_data: dict):
        """Handles the card selection process for both players."""
        final_opponent = opponent
        challenger_team = challenger_data.get("selected_cards", []) if isinstance(challenger_data, dict) else []
        challenger_select_view = CardSelectView(challenger_team, str(challenger.id)) # This view is sent via DM in the original code
        try:
            challenger_msg = await challenger.send(f"Select your wrestler for the battle against {opponent.display_name}:", view=challenger_select_view)
        except discord.Forbidden:
            await interaction.followup.send(f"Could not send a DM to {challenger.mention}. Please check your privacy settings.", ephemeral=True)
            return None, None
        challenger_select_view.message = challenger_msg
        await challenger_select_view.wait()
        challenger_card = challenger_select_view.selected_card

        if not challenger_card:
            await interaction.followup.send("Challenge canceled - challenger did not select a wrestler.", ephemeral=True)
            return None, None

        moves_count = sum(1 for move in challenger_card.get('moves', []) if move is not None)
        if moves_count < 5:
            await interaction.followup.send(f"**Battle Canceled!**\n{challenger.mention}, your selected wrestler **{challenger_card['player_name']}** needs all 5 moves trained to be eligible for battle. You can train them using the `/train` command.", ephemeral=True)
            return None, None

        # Opponent selection
        opponent_team = opponent_data.get("selected_cards", []) if isinstance(opponent_data, dict) else []
        opponent_select_view = CardSelectView(opponent_team, str(opponent.id)) # This view is sent via DM
        try:
            opponent_msg = await opponent.send(f"Select your wrestler for the battle against {challenger.display_name}:", view=opponent_select_view)
        except discord.Forbidden:
            await interaction.followup.send(f"Could not send a DM to {opponent.mention}. Please check your privacy settings.", ephemeral=True)
            return None, None
        opponent_select_view.message = opponent_msg
        await opponent_select_view.wait()
        opponent_card = opponent_select_view.selected_card

        if not opponent_card:
            await interaction.followup.send("Challenge canceled - opponent did not select a wrestler.", ephemeral=True)
            return None, None

        moves_count = sum(1 for move in opponent_card.get('moves', []) if move is not None)
        if moves_count < 5:
            await interaction.followup.send(f"**Battle Canceled!**\n{final_opponent.mention}, your selected wrestler **{opponent_card['player_name']}** needs all 5 moves trained to be eligible for battle. You can train them using the `/train` command.", ephemeral=True)
            return None, None

        # Display selected cards
        for user, card, color in [(challenger, challenger_card, discord.Color.blue()), (opponent, opponent_card, discord.Color.red())]:
            embed = discord.Embed(
                title=f"`{user.display_name}'s Wrestler`",
                description=f"`{card['player_name']}` enters the ring!",
                color=color
            )
            embed.add_field(name="Wrestler Stats", value=f"```\nLevel: {card.get('level', 0)}\nRating: {card.get('ovr', 0)}\nStyle: {card.get('style', 'Unknown')} {STYLE_EMOJIS.get(card.get('style', ''), '')}\n```", inline=True)
            moves_list = [f"- {m['name']}" for m in card.get('moves', []) if m] or ["- No moves trained"]
            moves_text = "```yaml\n" + "\n".join(moves_list) + "\n```"
            embed.add_field(name="Moves", value=moves_text, inline=False)
            if card.get('card_image_url'):
                embed.set_thumbnail(url=card['card_image_url'])
            await interaction.followup.send(embed=embed)

        return challenger_card, opponent_card

    @battle_group.command(name="1v1", description="Challenge another player to a 1v1 match")
    @check_maintenance()
    async def battle_1v1(self, interaction: discord.Interaction, user: Optional[discord.User] = None):
        # Guild-only check - silently ignore DM usage
        if not interaction.guild:
            return
        
        try:
            if interaction.channel_id in self.active_battles:
                await interaction.response.send_message("There's already a battle in progress in this channel!", ephemeral=True)
                return
            
            try:
                await interaction.response.defer(thinking=True)

                _steps = [
                    ("🔍 Verifying teams...", 0.5),
                    ("🥊 Matchmaking...", 0.6),
                    ("⚡ Ready to rumble!", 0.4),
                ]
                _loading = discord.Embed(color=discord.Color.gold())
                for _msg, _delay in _steps:
                    _loading.description = _msg
                    await interaction.edit_original_response(embed=_loading)
                    await asyncio.sleep(_delay)

                # Step 1: Handle challenges and get participants
                challenger, final_opponent, challenger_data, opponent_data = await self._get_battle_participants(interaction, user)
                if not challenger or not final_opponent:
                    return
                
                assert challenger_data is not None
                assert opponent_data is not None

                # Add type checks to satisfy Pylance and ensure data integrity
                if not isinstance(challenger_data, dict) or not isinstance(opponent_data, dict):
                    logger.error("Battle setup failed: user_data is not a dictionary.")
                    await interaction.followup.send("An error occurred while fetching player data. Please try again.", ephemeral=True)
                    return

                # Step 2: Handle wrestler selection for both players
                challenger_card, opponent_card = await self._select_wrestlers(interaction, challenger, final_opponent, challenger_data, opponent_data)
                if not challenger_card or not opponent_card:
                    return

                # Step 3: Run the battle
                logger.info(f"Starting battle: {challenger.id} vs {final_opponent.id} in channel {interaction.channel_id}")
                handler = BattleRoundHandler(self.bot, interaction, challenger, final_opponent, challenger_card, opponent_card)
                self.active_battles[interaction.channel_id] = handler # Store handler
                await handler.run()

                # Step 4: Handle results
                await self.handle_battle_results(interaction, challenger_card, opponent_card, str(challenger.id), str(final_opponent.id), handler)
            
            except Exception as e:
                logger.error(f"Error in battle setup: {e}")
                logger.error(traceback.format_exc())
                await interaction.followup.send("An error occurred while setting up the battle. Please try again.")
            finally:
                # Ensure the active battle flag is always cleared
                self.active_battles.pop(interaction.channel_id, None)
                logger.info(f"Cleared active battle flag for channel {interaction.channel_id}")

        except Exception as e:
            logger.error(f"Unhandled error in battle command: {e}")
            logger.error(traceback.format_exc())
            try:
                await interaction.followup.send("An unexpected error occurred. Please try again later.")
            except:
                try:
                    await interaction.response.send_message("An unexpected error occurred. Please try again later.",
                                                            ephemeral=True)
                except:
                    pass  # Last resort if all else fails

    def _calculate_rewards(self):
        """Calculates fixed base rewards for the winner and loser."""
        # Return fixed rewards and an empty bonus dictionary
        return WIN_REWARD, LOSS_REWARD, {}

    async def handle_battle_results(self, interaction, challenger_card, opponent_card, challenger_id, opponent_id, handler):
        """Handle battle results and award prizes"""
        try:
            if getattr(handler, "inactivity_outcome", False):
                try:
                    # Create base embed
                    inactivity_embed = discord.Embed(
                        title="`⏳ MATCH TERMINATED`",
                        color=discord.Color.dark_gray()
                    )
                    inactivity_embed.timestamp = datetime.now(timezone.utc)
                    
                    # Handle winner/loser cases
                    if getattr(handler, "forced_winner", None) is not None:
                        winner_user = handler.forced_winner
                        loser_user = interaction.user if winner_user.id == int(opponent_id) else interaction.guild.get_member(int(opponent_id))
                        
                        inactivity_embed.description = (
                            f"**{winner_user.mention} wins by default!**\n\n"
                            f"The match has been concluded due to opponent inactivity.\n"
                            f"Victory goes to the active participant."
                        )
                        inactivity_embed.add_field(
                            name="Ruling",
                            value="Winner declared due to opponent's absence from combat.",
                            inline=False
                        )
                        await GameplayDatabaseService.update_battle_stats(
                            str(winner_user.id), True, 3000
                        )
                        await GameplayDatabaseService.update_battle_stats(
                            str(loser_user.id), False, 0
                        )

                        inactivity_embed.add_field(
                            name="Rewards",
                            value=f"• {winner_user.mention}: +3,000 <:wcoin:1345744175068352543>\n• {loser_user.mention}: +0 <:wcoin:1345744175068352543>",
                            inline=False
                        )
                    else:
                        inactivity_embed.description = (
                            "**Match Canceled**\n\n"
                            f"{handler.inactivity_reason or 'The match ended due to inactivity from both competitors.'}"
                        )

                    # Add inactive players list
                    if getattr(handler, "inactive_players", None):
                        mentions = []
                        for uid in handler.inactive_players:
                            member = interaction.guild.get_member(int(uid))
                            if member:
                                mentions.append(member.mention)
                        if mentions:
                            inactivity_embed.add_field(
                                name="Inactive Participants",
                                value=", ".join(mentions),
                                inline=False
                            )
                    
                    # Log battle results for inactivity
                    if getattr(handler, "forced_winner", None) is not None:
                        winner_user = handler.forced_winner
                        loser_user = handler.user1 if winner_user.id == handler.user2.id else handler.user2
                        await log_battle_result(str(winner_user.id), loser_user.display_name, "win")
                        await log_battle_result(str(loser_user.id), winner_user.display_name, "loss (forfeit)")
                    else: # Both forfeited
                        user1 = handler.user1
                        user2 = handler.user2
                        await log_battle_result(str(user1.id), user2.display_name, "draw (forfeit)")
                        await log_battle_result(str(user2.id), user1.display_name, "draw (forfeit)")

                    await interaction.followup.send(embed=inactivity_embed)
                except Exception:
                    await interaction.followup.send(handler.inactivity_reason or "Match ended due to inactivity.")
                return

            # Get final HP from the battle handler
            challenger_final_hp = handler.fighter1.health
            opponent_final_hp = handler.fighter2.health

            # Determine winner
            if challenger_final_hp <= 0 and opponent_final_hp <= 0:
                # Both knocked out - determine winner by OVR or random
                if challenger_card.get('ovr', 0) > opponent_card.get('ovr', 0):
                    winner = interaction.user
                    winner_card = challenger_card
                    win_reason = "OVR advantage in double knockout"
                    is_challenger_winner = True
                elif opponent_card.get('ovr', 0) > challenger_card.get('ovr', 0):
                    winner = interaction.guild.get_member(int(opponent_id))
                    winner_card = opponent_card
                    win_reason = "OVR advantage in double knockout"
                    is_challenger_winner = False
                else:
                    # Random winner if OVR equal
                    winner = random.choice([interaction.user, interaction.guild.get_member(int(opponent_id))])
                    winner_card = challenger_card if winner == interaction.user else opponent_card
                    win_reason = "Referee's decision"
                    is_challenger_winner = (winner == interaction.user)
            elif challenger_final_hp <= 0:
                winner = interaction.guild.get_member(int(opponent_id))
                winner_card = opponent_card
                win_reason = "Victory by Knockout"
                is_challenger_winner = False
            else:
                winner = interaction.user
                winner_card = challenger_card
                win_reason = "Victory by Knockout"
                is_challenger_winner = True

            # Identify the winner and loser Fighter objects
            if is_challenger_winner:
                winner_fighter = handler.fighter1
                loser_fighter = handler.fighter2
            else:
                winner_fighter = handler.fighter2
                loser_fighter = handler.fighter1

            # Calculate rewards using the helper method
            loser_card = opponent_card if is_challenger_winner else challenger_card
            total_winner_reward, total_loser_reward, _ = self._calculate_rewards()

            # Update database with results
            try:
                if is_challenger_winner:
                    await GameplayDatabaseService.update_battle_stats(
                        challenger_id, True, total_winner_reward
                    )
                    await GameplayDatabaseService.update_battle_stats(
                        opponent_id, False, total_loser_reward
                    )
                    loser = interaction.guild.get_member(int(opponent_id))
                    await log_battle_result(challenger_id, loser.display_name, "win")
                    await log_battle_result(opponent_id, winner.display_name, "loss")
                else:
                    await GameplayDatabaseService.update_battle_stats(
                        opponent_id, True, total_winner_reward
                    )
                    await GameplayDatabaseService.update_battle_stats(
                        challenger_id, False, total_loser_reward
                    )
                    loser = interaction.user
                    await log_battle_result(opponent_id, loser.display_name, "win")
                    await log_battle_result(challenger_id, winner.display_name, "loss")

                # Get updated winner data for streak display
                winner_data = await GameplayDatabaseService.get_user_data(str(winner.id))
                if isinstance(winner_data, dict):
                    # If winner, streak would have been incremented. If they lost before, it was 0.
                    winner_streak = winner_data.get("battle_streak", 0)
                else:
                    winner_streak = 1

                # Create final result embed
                final_embed = discord.Embed(
                    title="`🏆 MATCH RESULTS 🏆`",
                    description=f"{winner.mention}'s `{winner_card['player_name']}` emerges victorious! 🎊\n"
                    f"*An absolutely spectacular display of wrestling prowess!*",
                    color=discord.Color.gold()
                )
                final_embed.timestamp = datetime.now(timezone.utc)

                final_embed.add_field(
                    name="`🎯 Victory Condition`",
                    value=f"`{win_reason}`",
                    inline=False
                )

                # Add detailed rewards breakdown
                rewards_text = f"• {winner.mention}: {total_winner_reward:,} <:wcoin:1345744175068352543>\n"
                rewards_text += f"• {loser.mention}: {total_loser_reward:,} <:wcoin:1345744175068352543>"

                final_embed.add_field(
                    name="`💰 Rewards Breakdown`",
                    value=rewards_text,
                    inline=False
                )

                final_embed.add_field(
                    name="`🔥 Win Streak`",
                    value=f"{winner.mention} is on a `{winner_streak}` win streak!",
                    inline=False
                )

                # Add battle statistics
                rounds_fought = max(handler.fighter1.rounds_fought, handler.fighter2.rounds_fought)
                
                stats_lines = []

                # Add weapon and booster usage info
                equipment_used = []
                if handler.fighter1.weapon['uses'] < 3:
                    equipment_used.append(f"{handler.fighter1.name} used {handler.fighter1.weapon['name']}")
                if handler.fighter2.weapon['uses'] < 3:
                    equipment_used.append(f"{handler.fighter2.name} used {handler.fighter2.weapon['name']}")
                if handler.fighter1.booster_used:
                    equipment_used.append(f"{handler.fighter1.name} used {handler.fighter1.booster['name']}")
                if handler.fighter2.booster_used:
                    equipment_used.append(f"{handler.fighter2.name} used {handler.fighter2.booster['name']}")

                if equipment_used:
                    stats_lines.append("Equipment Used:" + "\n".join(equipment_used))

                final_embed.add_field(
                    name="`📊 Battle Statistics`",
                    value="```\n" + "\n".join(stats_lines) + "\n```",
                    inline=False
                )

                # Add footer with timestamp
                final_embed.set_footer(text=f"Battle completed")

                await interaction.followup.send(embed=final_embed)

                # Send celebratory message
                celebration_messages = [
                    "What a slobberknocker! The roof just blew off this arena!",
                    "The crowd is going absolutely wild for that finish!",
                    "That was one for the history books, folks!",
                    "An epic battle that will be remembered for ages!",
                    "The ring is still shaking from that incredible match!",
                    "This is what professional wrestling is all about!"
                ]
                
                await interaction.followup.send(f"> {random.choice(celebration_messages)}")

                # Promote support server if outside home guild
                if interaction.guild_id != HOME_GUILD_ID:
                    await interaction.followup.send(f"🎮 For help & support, join our server: {SUPPORT_SERVER_LINK}")

                logger.info(f"Battle finished. Winner: {winner.id}, Loser: {loser.id}, Reason: {win_reason}, Rounds: {rounds_fought}")

            except Exception as e:
                logger.error(f"Error updating battle stats: {e}")
                logger.error(traceback.format_exc())
                error_embed = discord.Embed(
                    title="`⚠️ Reward Error`",
                    description="There was an error awarding prizes. Please contact an administrator.",
                    color=discord.Color.red()
                )
                await interaction.followup.send(embed=error_embed)

        except Exception as e:
            logger.error(f"Error handling battle results: {e}")
            logger.error(traceback.format_exc())
            await interaction.followup.send("An error occurred while determining the battle results. Please contact an administrator.")

    @battle_group.command(name="stats", description="View your battle statistics")
    @check_maintenance()
    async def battle_stats(self, interaction: discord.Interaction):
        """Show user's battle statistics"""
        user_id = str(interaction.user.id)
        
        try:
            user_data = await GameplayDatabaseService.get_user_data(user_id)
            
            if not user_data:
                await interaction.response.send_message("You don't have an account yet!", ephemeral=True)
                return
            
            battles_won = user_data.get("battles_won", 0) if isinstance(user_data, dict) else 0
            battles_lost = user_data.get("battles_lost", 0) if isinstance(user_data, dict) else 0
            battle_streak = user_data.get("battle_streak", 0) if isinstance(user_data, dict) else 0
            total_battles = battles_won + battles_lost
            balance = user_data.get("balance", 0) if isinstance(user_data, dict) else 0
            win_rate = (battles_won / total_battles * 100) if total_battles > 0 else 0
            
            embed = discord.Embed(
                title=f"`Battle Statistics: {interaction.user.display_name}`",
                color=discord.Color.blue()
            )
            
            embed.set_thumbnail(url=interaction.user.display_avatar.url)
            
            embed.add_field(
                name="📊 Record",
                value=f"**Wins**: {battles_won}\n"
                      f"**Losses**: {battles_lost}\n"
                      f"**Total**: {total_battles}",
                inline=True
            )

            embed.add_field(
                name="📈 Performance",
                value=f"**Win Rate**: {win_rate:.1f}%\n"
                      f"**Streak**: {battle_streak} wins",
                inline=True
            )
            
            embed.set_footer(text=f"Purse: {balance:,} wcoins")
            await interaction.response.send_message(embed=embed)
            
        except Exception as e:
            logger.error(f"Error getting battle stats: {e}")
            logger.error(traceback.format_exc())
            try:
                await interaction.response.send_message("An error occurred while fetching your battle statistics.", ephemeral=True)
            except:
                try:
                    await interaction.followup.send("An error occurred while fetching your battle statistics.", ephemeral=True)
                except:
                    pass

    @battle_group.command(name="guide", description="Learn how to win battles with our guide on the momentum system")
    @check_maintenance()
    async def battle_guide(self, interaction: discord.Interaction):
        """Show battle system guide"""
        approaches = (
            "🔥 **Strike**: Beats Grapple. Standard offense.\n"
            "🤼 **Grapple**: Beats Rest/Counter. High stamina cost, but great for momentum.\n"
            "💤 **Rest/Counter**: Beats Strike. Recovers stamina and can reverse opponent's moves."
        )

        momentum_system = (
            "• **Build Momentum (0-5)** by winning lock-ups and dealing damage.\n"
            "• **Push the Pace**: Spend extra stamina on a move to gain more momentum.\n"
            "• **Chain Moves**: High-speed wrestlers can perform a follow-up move after winning a lock-up.\n"
            "• **Finisher**: At 5 momentum, you can attempt a match-ending Finisher!"
        )

        strategies = (
            "• **Chain Wrestler**: Gain bonus momentum on successful chains.\n"
            "• **Aggressor**: Your moves cost less stamina.\n"
            "• **Daredevil**: Gain bonus momentum on high-risk moves, but they cost more stamina.\n"
            "• **Powerhouse**: Your moves cannot be reversed."
        )

        style_advantages = (
            "• High Flyer ▲ > Brawler ▼\n"
            "• Brawler ▼ > Technician ◀\n"
            "• Technician ◀ > Heavyweight ▶\n"
            "• Heavyweight ▶ > High Flyer ▲\n"
            "• Winning a lock-up with style advantage grants bonus momentum."
        )

        embed = discord.Embed(
            title="`🎮 Battle System Guide 🎮`",
            description="Welcome to the ring! Victory is about outsmarting your opponent by managing **Momentum** and **Stamina**.",
            color=discord.Color.green()
        )
        embed.add_field(name="The Lock-Up: Rock, Paper, Scissors", value=approaches, inline=False)
        embed.add_field(name="The Momentum System", value=momentum_system, inline=False)
        embed.add_field(name="Match Strategies (Secretly Chosen)", value=strategies, inline=False)
        embed.add_field(name="Style Advantages", value=style_advantages, inline=False)

        embed.add_field(
            name="Other Battle Types",
            value="• **PvE (`/ring`)**: A simulated match against an AI to earn trophies.\n"
                  "• **1v1 (`/battle 1v1`)**: The classic one-on-one showdown.\n"
                  "• **2v2 (`/battle 2v2`)**: Tag team battle!\n"
                  "• **3v3 (`/battle 3v3`)**: 3v3 team warfare!\n"
                  "• **Battle Royal (`/battle royal`)**: A 4-player free-for-all!",
            inline=False
        )

        embed.set_footer(text=f"Requested by: {interaction.user.display_name}", icon_url=interaction.user.display_avatar.url)
        
        await interaction.response.send_message(embed=embed)

    @battle_group.command(name="2v2", description="Start a 2v2 tag team battle")
    @check_maintenance()
    async def battle_2v2(self, interaction: discord.Interaction, team1_player2: discord.User, team2_player1: discord.User, team2_player2: discord.User):
        """Start a 2v2 tag team battle"""
        await self._start_team_battle(interaction, "2v2", [team1_player2], [team2_player1, team2_player2])

    @battle_group.command(name="3v3", description="Start a 3v3 team battle")
    @check_maintenance()
    async def battle_3v3(self, interaction: discord.Interaction, team1_player2: discord.User, team1_player3: discord.User, team2_player1: discord.User, team2_player2: discord.User, team2_player3: discord.User):
        """Start a 3v3 team battle"""
        await self._start_team_battle(interaction, "3v3", [team1_player2, team1_player3], [team2_player1, team2_player2, team2_player3])

    @battle_group.command(name="royal", description="Start a 4-player battle royal elimination match")
    @check_maintenance()
    async def battle_royal(self, interaction: discord.Interaction, player2: discord.User, player3: discord.User, player4: discord.User):
        """Start a 4-player battle royal elimination match"""
        await self._start_team_battle(interaction, "battle_royal", [player2, player3, player4], [])

    async def _start_team_battle(self, interaction: discord.Interaction, match_type: str, team1_players: list, team2_players: list):
        """Generic method to handle team battles"""
        if interaction.channel_id in self.active_battles:
            await interaction.response.send_message("There's already a battle in progress in this channel!", ephemeral=True)
            return

        try:
            # Validate players
            all_players = [interaction.user] + team1_players + team2_players
            unique_players = list(set(all_players))
            
            if len(unique_players) != len(all_players):
                await interaction.response.send_message("Each player can only participate once!", ephemeral=True)
                return

            # Check for bots
            for player in all_players:
                if player.bot:
                    await interaction.response.send_message(f"{player.display_name} is a bot and cannot participate!", ephemeral=True)
                    return

            await interaction.response.defer(thinking=True)

            _steps = [
                ("🔍 Verifying all players...", 0.5),
                ("🏟️ Preparing the arena...", 0.6),
                ("⚡ Get ready to rumble!", 0.4),
            ]
            _loading = discord.Embed(color=discord.Color.dark_gold())
            for _msg, _delay in _steps:
                _loading.description = _msg
                await interaction.edit_original_response(embed=_loading)
                await asyncio.sleep(_delay)

            # Validate all players have accounts and teams
            player_data_dict = {}
            for player in all_players:
                player_data = await GameplayDatabaseService.get_user_data(str(player.id))
                if not player_data:
                    await interaction.followup.send(f"{player.display_name} doesn't have an account yet!")
                    return
                
                player_team = player_data.get("selected_cards", []) if isinstance(player_data, dict) else []
                if not player_team:
                    await interaction.followup.send(f"{player.display_name} hasn't set up their team yet! Use `/select` first.")
                    return
                
                player_data_dict[player] = player_data

            # --- Confirmation step: ask invited players to accept ---
            invited_players = [p for p in all_players if p.id != interaction.user.id]
            confirm_view = TeamConfirmView(interaction.user, invited_players, match_type)
            confirm_embed = confirm_view._build_embed()
            mentions = " ".join(p.mention for p in invited_players)
            msg = await interaction.followup.send(content=mentions, embed=confirm_embed, view=confirm_view)
            confirm_view.message = msg
            await confirm_view.wait()

            if not confirm_view.all_confirmed:
                # Either someone declined or it timed out (embed already updated by the view)
                return

            # Let each player select their wrestler
            selected_cards = {}
            for player in all_players:
                player_team = player_data_dict[player]["selected_cards"]
                
                card_select_view = CardSelectView(player_team, str(player.id))
                
                try:
                    card_msg = await player.send(f"Select a wrestler from your team for the {match_type} battle:", view=card_select_view)
                except discord.Forbidden:
                    await interaction.followup.send(f"Could not send a DM to {player.mention} to select a wrestler. The battle cannot proceed.", ephemeral=True)
                    return

                card_select_view.message = card_msg
                
                await card_select_view.wait()
                selected_card = card_select_view.selected_card
                
                if not selected_card:
                    await interaction.followup.send(f"Battle canceled - {player.display_name} did not select a wrestler.")
                    return
                
                card_moves = selected_card.get('moves', [])
                if not any(card_moves):
                    await interaction.followup.send(f"Battle canceled - {selected_card['player_name']} doesn't know any moves! Use `/train` first.")
                    return
                
                selected_cards[player] = selected_card

            # Prepare teams data and run the appropriate handler
            if match_type == "battle_royal":
                teams_data = [(player, selected_cards[player]) for player in all_players]
                handler = BattleRoyalHandler(self.bot, interaction, teams_data, match_type, participants={p.id for p in all_players})
                self.active_battles[interaction.channel_id] = handler # Store handler
                await handler.run()
            else:
                team1_data = [(interaction.user, selected_cards[interaction.user])] + [(p, selected_cards[p]) for p in team1_players]
                team2_data = [(p, selected_cards[p]) for p in team2_players]

                # These views are for setting up the team order before the battle starts
                # The actual battle handler is created after this setup
                team1_setup_view = TeamSetupView([interaction.user] + team1_players, [selected_cards[p] for p in [interaction.user] + team1_players], "Team 1", match_type)
                team2_setup_view = TeamSetupView(team2_players, [selected_cards[p] for p in team2_players], "Team 2", match_type)

                await interaction.followup.send("Team 1, establish your order:", view=team1_setup_view)
                await interaction.followup.send("Team 2, establish your order:", view=team2_setup_view)

                await asyncio.gather(team1_setup_view.wait(), team2_setup_view.wait())

                team_orders = [team1_setup_view.team_order, team2_setup_view.team_order]
                handler = TeamBattleHandler(self.bot, interaction, [team1_data, team2_data], match_type, team_orders=team_orders, participants={p.id for p in all_players})
                self.active_battles[interaction.channel_id] = handler # Store handler
                await handler.run()

            # Step: Handle results
            if match_type == "battle_royal" and isinstance(handler, BattleRoyalHandler):
                await self.handle_royal_results(interaction, handler, all_players)
            elif isinstance(handler, TeamBattleHandler):
                await self.handle_team_battle_results(interaction, handler, all_players)

        except Exception as e:
            logger.error(f"Error in team battle setup: {e}")
            logger.error(traceback.format_exc())
            await interaction.followup.send("An error occurred while setting up the team battle. Please try again.")
        finally:
            self.active_battles.pop(interaction.channel_id, None)

    async def handle_team_battle_results(self, interaction: discord.Interaction, handler: TeamBattleHandler, all_players: list):
        """Handle team battle results and award prizes."""
        channel = interaction.channel
        if not isinstance(channel, discord.TextChannel):
            return
        try:
            if getattr(handler, 'inactivity_outcome', False):
                inactivity_embed = discord.Embed(
                    title="`⏳ MATCH TERMINATED`",
                    description=handler.inactivity_reason or "Match ended due to inactivity.",
                    color=discord.Color.dark_gray()
                )
                await channel.send(embed=inactivity_embed)
                return

            winning_idx = handler.winning_team_index
            if winning_idx is None:
                await channel.send(embed=discord.Embed(
                    title="`🤝 DRAW`", description="No clear winner could be determined!", color=discord.Color.greyple()
                ))
                return

            winning_team = handler.teams[winning_idx]
            losing_idx = 1 - winning_idx
            losing_team = handler.teams[losing_idx]

            total_winner_reward, total_loser_reward, _ = self._calculate_rewards()

            # Update stats for all players
            for fighter in winning_team.fighters:
                await GameplayDatabaseService.update_battle_stats(str(fighter.user.id), True, total_winner_reward)
                await log_battle_result(str(fighter.user.id), f"Team {losing_idx + 1}", "win")

            for fighter in losing_team.fighters:
                await GameplayDatabaseService.update_battle_stats(str(fighter.user.id), False, total_loser_reward)
                await log_battle_result(str(fighter.user.id), f"Team {winning_idx + 1}", "loss")

            # Result embed
            winner_names = " & ".join([f"{f.user.mention}" for f in winning_team.fighters])
            loser_names = " & ".join([f"{f.user.mention}" for f in losing_team.fighters])

            final_embed = discord.Embed(
                title="`🏆 TEAM BATTLE RESULTS 🏆`",
                description=f"**Team {winning_idx + 1}** ({winner_names}) wins! 🎊\n"
                f"*A dominant team performance!*",
                color=discord.Color.gold()
            )
            final_embed.add_field(
                name="`💰 Rewards`",
                value=f"• Winners: {total_winner_reward:,} <:wcoin:1345744175068352543> each\n"
                      f"• Losers: {total_loser_reward:,} <:wcoin:1345744175068352543> each",
                inline=False
            )
            final_embed.set_footer(text=f"Battle completed • {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
            await channel.send(embed=final_embed)

            celebration = random.choice([
                "What a slobberknocker! The roof just blew off this arena!",
                "The crowd is going absolutely wild for that finish!",
                "That was a team effort for the ages!",
                "Teamwork makes the dream work — what a battle!",
            ])
            await channel.send(f"> {celebration}")

            # Promote support server if outside home guild
            if interaction.guild_id != HOME_GUILD_ID:
                await channel.send(f"🎮 For help & support, join our server: {SUPPORT_SERVER_LINK}")

        except Exception as e:
            logger.error(f"Error handling team battle results: {e}")
            logger.error(traceback.format_exc())
            await channel.send("An error occurred while determining the battle results.")

    async def handle_royal_results(self, interaction: discord.Interaction, handler, all_players: list):
        """Handle Battle Royal results and award prizes."""
        channel = interaction.channel
        if not isinstance(channel, discord.TextChannel):
            return
        try:
            if getattr(handler, 'inactivity_outcome', False):
                inactivity_embed = discord.Embed(
                    title="`⏳ BATTLE ROYAL TERMINATED`",
                    description=handler.inactivity_reason or "Battle Royal ended due to inactivity.",
                    color=discord.Color.dark_gray()
                )
                await channel.send(embed=inactivity_embed)
                return

            winner_user = handler.winner_user
            if not winner_user:
                await channel.send(embed=discord.Embed(
                    title="`🤝 NO WINNER`", description="No clear winner could be determined!", color=discord.Color.greyple()
                ))
                return

            total_winner_reward, total_loser_reward, _ = self._calculate_rewards()

            # Winner gets full reward
            await GameplayDatabaseService.update_battle_stats(str(winner_user.id), True, total_winner_reward)
            await log_battle_result(str(winner_user.id), "Battle Royal", "win")

            # Everyone else gets loser reward
            for player in all_players:
                if player.id != winner_user.id:
                    await GameplayDatabaseService.update_battle_stats(str(player.id), False, total_loser_reward)
                    await log_battle_result(str(player.id), "Battle Royal", "loss")

            # Get winner streak
            winner_data = await GameplayDatabaseService.get_user_data(str(winner_user.id))
            winner_streak = winner_data.get("battle_streak", 1) if isinstance(winner_data, dict) else 1

            final_embed = discord.Embed(
                title="`👑 BATTLE ROYAL FINAL RESULTS 👑`",
                description=f"{winner_user.mention} is the **LAST WRESTLER STANDING!** 🎊",
                color=discord.Color.gold()
            )

            rewards_text = f"• **Champion** {winner_user.mention}: {total_winner_reward:,} <:wcoin:1345744175068352543>\n"
            for player in all_players:
                if player.id != winner_user.id:
                    rewards_text += f"• {player.mention}: {total_loser_reward:,} <:wcoin:1345744175068352543>\n"

            final_embed.add_field(name="`💰 Rewards`", value=rewards_text, inline=False)
            final_embed.add_field(
                name="`🔥 Win Streak`",
                value=f"{winner_user.mention} is on a `{winner_streak}` win streak!",
                inline=False
            )
            final_embed.set_footer(text=f"Battle Royal completed • {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
            await channel.send(embed=final_embed)

            celebration = random.choice([
                "The Battle Royal champion has been crowned!",
                "What a free-for-all! The champion stands tall!",
                "An incredible display of survival and strategy!",
                "The last one standing takes it all!",
            ])
            await channel.send(f"> {celebration}")

            # Promote support server if outside home guild
            if interaction.guild_id != HOME_GUILD_ID:
                await channel.send(f"🎮 For help & support, join our server: {SUPPORT_SERVER_LINK}")

        except Exception as e:
            logger.error(f"Error handling royal results: {e}")
            logger.error(traceback.format_exc())
            await channel.send("An error occurred while determining the Battle Royal results.")

async def setup(bot):
    await bot.add_cog(GamePlay(bot))