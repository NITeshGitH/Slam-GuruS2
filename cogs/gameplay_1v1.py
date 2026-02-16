import discord
import asyncio
import random
from functools import wraps
import logging
import traceback
from typing import Optional
from db import db
from .gameplay_utils import (
    CommentaryEngine, Fighter, Team, Match, MoveSelectView, StrategySelectView, ChainMoveSelectView, get_chain_probability,
    STYLE_EMOJIS, TYPE_EMOJIS, STYLE_ADVANTAGE, INACTIVITY_PENALTY, is_high_risk_move, STRATEGIES, INITIAL_MOVE_TIMEOUT,
    PIN_TIMEOUT
)

def create_progress_bar(current, max_val, length=10, filled_emoji="🟩", empty_emoji="⬜"):
    """Creates a text-based progress bar."""
    if max_val <= 0: max_val = 1
    percent = max(0.0, min(1.0, current / max_val))
    filled_length = int(length * percent)
    return filled_emoji * filled_length + empty_emoji * (length - filled_length)

logger = logging.getLogger(__name__)

# Approach Lock-up rules
LOCKUP_RULES = {"Strike": "Grapple", "Grapple": "Rest/Counter", "Rest/Counter": "Strike"}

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

class GameplayDatabaseService:
    @staticmethod
    @with_database_retry()
    async def get_user_data(user_id): # type: ignore
        return await db.users.find_one({"user_id": str(user_id)})

    @staticmethod
    @with_database_retry()
    async def update_battle_stats(user_id, is_winner, coins_reward):
        """Update user battle stats using the root-level fields."""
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
            {"user_id": str(user_id)}, update_query, upsert=True
        )

    @staticmethod
    @with_database_retry()
    async def apply_inactivity_penalty(user_id, penalty_amount: int):
        await db.users.update_one(
            {"user_id": str(user_id)},
            {"$inc": {"balance": -abs(penalty_amount)}}
        )


class PinView(discord.ui.View):
    def __init__(self, handler: 'BattleRoundHandler', attacker_id: int, defender_id: int):
        super().__init__(timeout=PIN_TIMEOUT + 10.0)  # Slightly longer than the sleep to avoid premature timeout
        self.handler = handler
        self.attacker_id = attacker_id
        self.defender_id = defender_id
        self.last_click = {}
        self.message: discord.Message | None = None

    async def _update_button_labels(self, interaction: discord.Interaction):
        """Update button labels with current click counts."""
        for item in self.children:
            if isinstance(item, discord.ui.Button):
                if item.custom_id == "cover_btn":
                    item.label = f"Cover ({self.handler.pin_attacker_inputs})"
                elif item.custom_id == "kickout_btn":
                    item.label = f"Kick Out ({self.handler.pin_defender_inputs})"
        try:
            await interaction.response.edit_message(view=self)
        except discord.HTTPException:
            await interaction.response.defer()

    @discord.ui.button(label="Cover (0)", style=discord.ButtonStyle.green, custom_id="cover_btn")
    async def cover_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id == self.attacker_id:
            # Rate Limit: Max 10 clicks per second (approx)
            now = asyncio.get_event_loop().time()
            last = self.last_click.get(interaction.user.id, 0)
            if now - last < 0.1: 
                await interaction.response.defer()
                return
            self.last_click[interaction.user.id] = now
            
            self.handler.pin_attacker_inputs += 1
            await self._update_button_labels(interaction)
        else:
            await interaction.response.send_message("Only the attacker can cover!", ephemeral=True)

    @discord.ui.button(label="Kick Out (0)", style=discord.ButtonStyle.red, custom_id="kickout_btn")
    async def kickout_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id == self.defender_id:
            # Rate Limit
            now = asyncio.get_event_loop().time()
            last = self.last_click.get(interaction.user.id, 0)
            if now - last < 0.1: 
                await interaction.response.defer()
                return
            self.last_click[interaction.user.id] = now

            self.handler.pin_defender_inputs += 1
            await self._update_button_labels(interaction)
        else:
            await interaction.response.send_message("Only the defender can kick out!", ephemeral=True)


class BattleRoundHandler:
    def __init__(self, bot, interaction, user1, user2, card1, card2, match_type="1v1"):
        self.bot = bot
        self.ctx = interaction
        self.user1 = user1
        self.user2 = user2
        self.participants = {user1.id, user2.id}  # Track participants for maintenance mode
        self.fighter1 = Fighter(user1, card1)
        self.fighter2 = Fighter(user2, card2)
        self.commentary = CommentaryEngine()
        self.round_num = 1
        self.match_type = match_type
        self.visual_effects = []
        self.match = Match([Team([self.fighter1]), Team([self.fighter2])], self.match_type)
        self.inactivity_outcome = False
        self.inactivity_reason = None
        self.inactive_players = []
        self.forced_winner = None
        self._active_views = {}
        # New attributes for the redesigned logic
        self.pin_mini_game_active = False
        self.pin_attacker_inputs = 0
        self.pin_defender_inputs = 0

    async def _send_channel_message(self, content=None, embed=None, view=None):
        """Helper to send messages to the channel instead of as a followup."""
        try:
            return await self.ctx.channel.send(content=content, embed=embed, view=view)
        except Exception as e:
            logger.error(f"Failed to send channel message: {e}")

    async def _check_dm_accessibility(self):
        """Checks if both players can receive DMs before starting."""
        async def check_user(user):
            try:
                await user.send(embed=discord.Embed(description="Checking connection for battle...", color=discord.Color.green()), delete_after=1.0)
                return True
            except discord.Forbidden:
                return False
            except Exception:
                return True # Assume okay if other error (e.g. network), let it fail later if needed

        can_dm1, can_dm2 = await asyncio.gather(check_user(self.user1), check_user(self.user2))

        if not can_dm1:
            await self._send_channel_message(content=f"🚫 **Battle Canceled:** I cannot send DMs to {self.user1.mention}. Please enable DMs from server members.")
            return False
        if not can_dm2:
            await self._send_channel_message(content=f"🚫 **Battle Canceled:** I cannot send DMs to {self.user2.mention}. Please enable DMs from server members.")
            return False
        
        return True

    async def _setup_strategies(self):
        """Sends DMs to players to select their match strategy."""
        async def get_strategy(user):
            view = StrategySelectView(user.id)
            try:
                try:
                    msg = await user.send("Choose your secret match strategy for this battle:", view=view)
                except discord.Forbidden:
                    await self.ctx.channel.send(f"{user.mention}, I can't send you a DM. Please check your privacy settings.")
                    return None # Indicate failure
                view.message = msg
                await view.wait()
                return view.strategy
            except discord.Forbidden:
                logger.warning(f"Cannot DM {user.display_name} for strategy selection. Assigning random.")
                return random.choice(["Chain Wrestler", "Aggressor", "Daredevil", "Powerhouse"])

        strategy1, strategy2 = await asyncio.gather(
            get_strategy(self.user1),
            get_strategy(self.user2)
        )
        if not strategy1:
            await self._send_channel_message(content=f"Could not send a DM to {self.user1.mention} for strategy selection. A random strategy has been assigned.")
        if not strategy2:
            await self._send_channel_message(content=f"Could not send a DM to {self.user2.mention} for strategy selection. A random strategy has been assigned.")
        self.fighter1.match_strategy = strategy1
        self.fighter2.match_strategy = strategy2

        # Announce that strategies have been chosen, but not what they are
        await self._send_channel_message(
            embed=discord.Embed(
                title="`🤫 Strategies Locked In`",
                description="Both competitors have secretly chosen their game plan for the match!",
                color=discord.Color.purple()
            )
        )

    async def _run_pin_mini_game(self, attacker: Fighter, defender: Fighter):
        """Manages the new pin/submission mini-game."""
        self.pin_mini_game_active = True
        self.pin_attacker_inputs = 0
        self.pin_defender_inputs = 0

        embed = discord.Embed(
            title="`🚨 PIN ATTEMPT! 🚨`",
            description=(
                f"### {attacker.name} is going for the pin on {defender.name}!\n\n"
                f"**{attacker.user.mention}**\n👉 Spam the `Cover` button to secure the win!\n\n"
                f"**{defender.user.mention}**\n👉 Spam the `Kick Out` button to escape!\n\n"
                f"ℹ️ **How it works:**\n"
                f"Spam your button as fast as you can! Higher stamina + more clicks = **VICTORY!**"
            ),
            color=discord.Color.from_rgb(220, 20, 60)
        )
        embed.set_footer(text=f"You have {int(PIN_TIMEOUT)} seconds! SPAM THOSE BUTTONS!")
        
        view = PinView(self, attacker.user.id, defender.user.id)
        ping_msg = f"{attacker.user.mention} {defender.user.mention}"
        msg = await self._send_channel_message(content=ping_msg, embed=embed, view=view)
        view.message = msg
        await asyncio.sleep(PIN_TIMEOUT)

        self.pin_mini_game_active = False

        # Resolve the pin
        attacker_power = self.pin_attacker_inputs + (attacker.stamina / 10)
        defender_power = self.pin_defender_inputs + (defender.stamina / 10)

        if attacker_power > defender_power:
            defender.health = 0
            if msg:
                await msg.edit(content=f"**1... 2... 3! IT'S OVER!** {attacker.name} wins by pinfall!", view=None)
        else:
            # Kickout Logic
            penalty = int(defender.health * 0.10)
            defender.health = max(1, defender.health - penalty)
            
            # Reset Momentum
            attacker.momentum = 1
            defender.momentum = 1
            
            if msg:
                await msg.edit(content=f"**A KICK OUT!** {defender.name} just barely escapes! The match continues! (-{penalty} HP)", view=None)
        
        # Show status after pin attempt
        status_title = "`🔔 FINAL STATUS`" if defender.health <= 0 else f"`🔔 MATCH CONTINUES`"
        try:
            await self._send_channel_message(embed=self.status_embed_new(self.match.rounds, title=status_title))
        except Exception:
            pass

    async def run(self):
        if not await self._check_dm_accessibility():
            self.inactivity_outcome = True
            self.inactivity_reason = "Battle canceled due to DM settings."
            return

        await self._setup_strategies()
        if self.inactivity_outcome:
            return

        await self.send_battle_start()
        try:
            await self._send_channel_message(embed=self.status_embed_new(1, title="`🔔 INITIAL STATUS`"))
        except Exception:
            pass

        self.match.apply_environment_effects(self.fighter1)
        self.match.apply_environment_effects(self.fighter2)
        round_num = 1
        while self.fighter1.health > 0 and self.fighter2.health > 0:
            if self.inactivity_outcome:
                break
            await self.battle_round_new(round_num)
            round_num += 1
            self.match.rounds = round_num - 1

        # Determine Winner
        winner = None
        loser = None
        if self.fighter1.health > 0 and self.fighter2.health <= 0:
            winner = self.fighter1
            loser = self.fighter2
        elif self.fighter2.health > 0 and self.fighter1.health <= 0:
            winner = self.fighter2
            loser = self.fighter1
        elif self.fighter1.health <= 0 and self.fighter2.health <= 0:
            # Double KO / Draw
            await self._send_channel_message(embed=discord.Embed(title="💀 DOUBLE KO!", description="Both fighters have fallen! It's a DRAW!", color=discord.Color.dark_grey()))
            return

        if winner and loser:
            pass # Rewards are handled in gameplay.py

        await self.send_battle_end_dms()

    async def send_battle_end_dms(self):
        """Notifies both players via DM that the battle has concluded."""
        end_message = (
            f"**⚔️ Battle End! ⚔️**\n\n"
            f"The battle between `{self.fighter1.name}` and `{self.fighter2.name}` has ended.\n"
            f"Check the results in the {self.ctx.channel.mention} channel!"
        )
        try:
            await self.user1.send(end_message)
        except discord.Forbidden:
            logger.warning(f"Could not send battle end DM to {self.user1.name} ({self.user1.id}). They may have DMs disabled.")
            try:
                await self.ctx.channel.send(f"Could not send a DM to {self.user1.mention}. Please check your privacy settings to allow DMs from server members.", ephemeral=True)
            except Exception as e:
                logger.error(f"Failed to send DM failure notice to channel for user {self.user1.id}: {e}")
        try:
            await self.user2.send(end_message)
        except discord.Forbidden:
            logger.warning(f"Could not send battle end DM to {self.user2.name} ({self.user2.id}). They may have DMs disabled.")
            try:
                await self.ctx.channel.send(f"Could not send a DM to {self.user2.mention}. Please check your privacy settings to allow DMs from server members.", ephemeral=True)
            except Exception as e:
                logger.error(f"Failed to send DM failure notice to channel for user {self.user2.id}: {e}")

    async def send_battle_start(self):
        embed = discord.Embed(
            title="`💥 BATTLE BEGIN! 💥`",
            description=f"The bell rings! It's {self.user1.mention}'s **{self.fighter1.name}** vs {self.user2.mention}'s **{self.fighter2.name}**!",
            color=discord.Color.dark_red()
        )
        
        # Fighter 1 Info
        f1_info = (
            f"**Style:** {self.fighter1.card.get('style', 'Unknown')} {STYLE_EMOJIS.get(self.fighter1.card.get('style', ''), '')}\n"
            f"**Type:** {TYPE_EMOJIS.get(self.fighter1.card.get('card_type', 'Base'), '🅑')}\n"
            f"**Weapon:** {self.fighter1.weapon['name']} {self.fighter1.weapon['emoji']}\n"
            f"**Booster:** {self.fighter1.booster['name']} {self.fighter1.booster['emoji']}"
        )
        embed.add_field(name=f"🤼 {self.fighter1.name}", value=f1_info, inline=True)

        # Fighter 2 Info
        f2_info = (
            f"**Style:** {self.fighter2.card.get('style', 'Unknown')} {STYLE_EMOJIS.get(self.fighter2.card.get('style', ''), '')}\n"
            f"**Type:** {TYPE_EMOJIS.get(self.fighter2.card.get('card_type', 'Base'), '🅑')}\n"
            f"**Weapon:** {self.fighter2.weapon['name']} {self.fighter2.weapon['emoji']}\n"
            f"**Booster:** {self.fighter2.booster['name']} {self.fighter2.booster['emoji']}"
        )
        embed.add_field(name=f"🤼 {self.fighter2.name}", value=f2_info, inline=True)

        # Environment
        env_info = f"{self.match.environment['name']} {self.match.environment['emoji']}\n*{self.match.environment['effect'].replace('_', ' ').title()} Effect Active*"
        embed.add_field(name="🏟️ Arena", value=env_info, inline=False)
        try:
            await self._send_channel_message(embed=embed)
        except Exception as e:
            logger.error(f"Failed to send battle start message: {e}")

    async def battle_round_new(self, round_num):
        booster_messages = []
        if round_num in (2, 3):
            if not self.fighter1.booster_used:
                msg, ok = self.fighter1.use_booster()
                if ok: booster_messages.append(msg)
            if not self.fighter2.booster_used:
                msg, ok = self.fighter2.use_booster()
                if ok: booster_messages.append(msg)
        # 1. Create views for both players
        view1 = MoveSelectView(self.fighter1, self.fighter1.user.id)
        view2 = MoveSelectView(self.fighter2, self.fighter2.user.id)

        async def send_and_wait(fighter, view):
            try:
                # Aesthetic Embed Design
                embed = discord.Embed(
                    title=f"`⚔️ TACTICAL DECISION: ROUND {round_num}`",
                    description="*The arena is loud. Your opponent is ready. Make your call.*",
                    color=discord.Color.from_rgb(255, 215, 0) # Championship Gold
                )
                
                # Visual Guide for Mechanics
                embed.add_field(
                    name="🔥 Strike", 
                    value="> **Beats Grapple**\n> *Fast & Direct*", 
                    inline=True
                )
                embed.add_field(
                    name="🤼 Grapple", 
                    value="> **Beats Rest**\n> *Powerful Throws*", 
                    inline=True
                )
                embed.add_field(
                    name="💤 Rest/Counter", 
                    value="> **Beats Strike**\n> *Regain Energy*", 
                    inline=True
                )
                
                embed.add_field(
                    name="🗣️ Taunt", 
                    value="**Risk/Reward:** Gain Momentum if safe, take extra damage if hit.", 
                    inline=False
                )
                
                embed.set_footer(text=f"Select your approach below... | ⏳ {int(INITIAL_MOVE_TIMEOUT)}s Time Limit | ⚠️ Inactivity Penalty: -25% HP")

                try:
                    msg = await fighter.user.send(embed=embed, view=view)
                except discord.Forbidden:
                    await self.ctx.channel.send(f"{fighter.user.mention}, I can't send you a DM to select a move. Please check your privacy settings.", ephemeral=True)
                    raise
                view.message = msg
                await view.wait()
                return view
            except discord.Forbidden:
                logger.warning(f"Cannot DM {fighter.user.display_name}, treating as AFK.")
                view.selected_move_index = -1
                return view

        # 2. Run both players' turns concurrently
        view1, view2 = await asyncio.gather(
            send_and_wait(self.fighter1, view1),
            send_and_wait(self.fighter2, view2)
        )

        # 3. Process results, starting with AFK checks
        # A player is timed out if the view explicitly timed out
        p1_timed_out = view1.timed_out
        p2_timed_out = view2.timed_out

        if p1_timed_out: self.fighter1.afk_counter += 1
        else: self.fighter1.afk_counter = 0

        if p2_timed_out: self.fighter2.afk_counter += 1
        else: self.fighter2.afk_counter = 0
            
        p1_forfeit = self.fighter1.afk_counter >= 2
        p2_forfeit = self.fighter2.afk_counter >= 2

        if p1_forfeit or p2_forfeit:
            self.inactivity_outcome = True
            if p1_forfeit and not p2_forfeit:
                self.forced_winner = self.user2
                await GameplayDatabaseService.apply_inactivity_penalty(str(self.user1.id), INACTIVITY_PENALTY)
                self.inactivity_reason = f"{self.user1.mention} forfeited due to inactivity."
                self.inactive_players.append(self.user1.id)
            elif p2_forfeit and not p1_forfeit:
                self.forced_winner = self.user1
                await GameplayDatabaseService.apply_inactivity_penalty(str(self.user2.id), INACTIVITY_PENALTY)
                self.inactivity_reason = f"{self.user2.mention} forfeited due to inactivity."
                self.inactive_players.append(self.user2.id)
            else:
                await GameplayDatabaseService.apply_inactivity_penalty(str(self.user1.id), INACTIVITY_PENALTY)
                await GameplayDatabaseService.apply_inactivity_penalty(str(self.user2.id), INACTIVITY_PENALTY)
                self.inactivity_reason = "Match canceled due to inactivity from both competitors."
                self.inactive_players.extend([self.user1.id, self.user2.id])
            return

        # Apply health penalty for non-forfeit timeouts
        if p1_timed_out and not p1_forfeit:
            penalty = int(self.fighter1.max_health * 0.25)
            self.fighter1.health -= penalty
            self.fighter1.penalize_for_inactivity()
            try: await self._send_channel_message(embed=discord.Embed(description=f"⚠️ **{self.fighter1.user.mention}** ran out of time! **-25% HP Penalty** applied!", color=discord.Color.red()))
            except: pass
        
        if p2_timed_out and not p2_forfeit:
            penalty = int(self.fighter2.max_health * 0.25)
            self.fighter2.health -= penalty
            self.fighter2.penalize_for_inactivity()
            try: await self._send_channel_message(embed=discord.Embed(description=f"⚠️ **{self.fighter2.user.mention}** ran out of time! **-25% HP Penalty** applied!", color=discord.Color.red()))
            except: pass
        
        self.fighter1.current_approach = getattr(view1, 'selected_approach', None)
        self.fighter1.is_taunting = (self.fighter1.current_approach == "Taunt")
        self.fighter1.selected_finisher = getattr(view1, 'selected_finisher', False)
        self.fighter1.selected_move_index = getattr(view1, 'selected_move_index', -1)

        self.fighter2.current_approach = getattr(view2, 'selected_approach', None)
        self.fighter2.is_taunting = (self.fighter2.current_approach == "Taunt")
        self.fighter2.selected_finisher = getattr(view2, 'selected_finisher', False)
        self.fighter2.selected_move_index = getattr(view2, 'selected_move_index', -1)

        # 4. Resolve the round
        if self.fighter1.momentum >= 5 and self.fighter1.selected_finisher:
            # Execute Finisher Move First
            finisher_move = self.fighter1.card.get("moves", [])[4]
            f_damage, f_crit, _, _, _ = self.fighter1.attack(4, finisher_move, self.fighter2, self.match.environment, is_guarded=False)
            self.fighter2.health -= f_damage
            
            # Show Finisher Embed
            action_desc = self.commentary.get_move_commentary(self.fighter1, self.fighter2, finisher_move, f_damage, f_crit, "win")
            await self._send_channel_message(embed=discord.Embed(description=f"💥 {action_desc}", color=discord.Color.dark_red()))
            
            await self._send_channel_message(embed=discord.Embed(description=f"💥 **{self.fighter1.name}** goes for the finish!", color=discord.Color.dark_red()))
            await self._run_pin_mini_game(self.fighter1, self.fighter2)
            return

        if self.fighter2.momentum >= 5 and self.fighter2.selected_finisher:
            # Execute Finisher Move First
            finisher_move = self.fighter2.card.get("moves", [])[4]
            f_damage, f_crit, _, _, _ = self.fighter2.attack(4, finisher_move, self.fighter1, self.match.environment, is_guarded=False)
            self.fighter1.health -= f_damage
            
            # Show Finisher Embed
            action_desc = self.commentary.get_move_commentary(self.fighter2, self.fighter1, finisher_move, f_damage, f_crit, "win")
            await self._send_channel_message(embed=discord.Embed(description=f"💥 {action_desc}", color=discord.Color.dark_red()))

            await self._send_channel_message(embed=discord.Embed(description=f"💥 **{self.fighter2.name}** goes for the finish!", color=discord.Color.dark_red()))
            await self._run_pin_mini_game(self.fighter2, self.fighter1)
            return

        p1_approach = self.fighter1.current_approach
        p2_approach = self.fighter2.current_approach

        lockup_winner: Optional[Fighter] = None
        lockup_loser: Optional[Fighter] = None
        is_collision = False
        chain_m1, chain_d1, chain_crit1 = None, 0, False
        chain_m2, chain_d2, chain_crit2 = None, 0, False

        lockup_message = ""

        # Determine lock-up winner
        if not p1_approach or not p2_approach:
            lockup_message = "A fumbled lock-up due to inactivity!"
        elif p1_approach == p2_approach:
            is_collision = True
            lockup_message = f"**Collision!** Both chose {p1_approach}!"
        elif LOCKUP_RULES.get(p1_approach) == p2_approach:
            lockup_winner = self.fighter1
            lockup_loser = self.fighter2
            lockup_message = f"**{self.fighter1.name}'s {p1_approach}** beats **{self.fighter2.name}'s {p2_approach}**!"
        elif LOCKUP_RULES.get(p2_approach) == p1_approach:
            lockup_winner = self.fighter2
            lockup_loser = self.fighter1
            lockup_message = f"**{self.fighter2.name}'s {p2_approach}** beats **{self.fighter1.name}'s {p1_approach}**!"
        else:
            lockup_message = "A strange lock-up, no clear winner!"

        await self._send_channel_message(embed=discord.Embed(description=lockup_message, color=discord.Color.light_grey()))

        if lockup_winner and lockup_loser:
            lockup_winner.adjust_momentum(1)
            winner_style = lockup_winner.card.get('style')
            loser_style = lockup_loser.card.get('style')
            if winner_style and STYLE_ADVANTAGE.get(winner_style) == loser_style:
                lockup_winner.adjust_momentum(1)
                await self._send_channel_message(embed=discord.Embed(description=f"✨ **{lockup_winner.name}** gains extra momentum due to **Style Advantage!**", color=discord.Color.gold()))
            
            powerhouse_strategy = STRATEGIES.get("Powerhouse", {})

            if lockup_winner.current_approach == "Rest/Counter":
                if lockup_loser.current_approach == "Strike":
                    lockup_winner.recover_stamina()
                    lockup_winner.adjust_momentum(1)
                    await self._send_channel_message(embed=discord.Embed(description=f"💤 **{lockup_winner.name}** dodges the attack and recovers stamina!", color=discord.Color.green()))
                    if lockup_loser.match_strategy == "Powerhouse" and powerhouse_strategy.get("cannot_be_reversed"):
                        ph_move_idx = lockup_loser.selected_move_index
                        if isinstance(ph_move_idx, int) and ph_move_idx != -1:
                            ph_move_data = lockup_loser.card.get("moves", [])[ph_move_idx]
                            ph_damage, _, _, _, _ = lockup_loser.attack(ph_move_idx, ph_move_data, lockup_winner, self.match.environment, is_guarded=True)
                            ph_damage = int(ph_damage * 0.25)
                            lockup_winner.health -= ph_damage
                            await self._send_channel_message(embed=discord.Embed(description=f"💪 **{lockup_loser.name}** (Powerhouse) powers through, dealing a small {ph_damage} damage!", color=discord.Color.orange()))

                elif lockup_loser.current_approach == "Grapple":
                    counter_damage = random.randint(50, 100)
                    if lockup_loser.match_strategy == "Powerhouse" and powerhouse_strategy.get("counter_damage_reduction"):
                        counter_damage = int(counter_damage * (1 - powerhouse_strategy.get("counter_damage_reduction", 0)))
                        ph_move_idx = lockup_loser.selected_move_index
                        if isinstance(ph_move_idx, int) and ph_move_idx != -1:
                            ph_move_data = lockup_loser.card.get("moves", [])[ph_move_idx]
                            ph_damage, _, _, _, _ = lockup_loser.attack(ph_move_idx, ph_move_data, lockup_winner, self.match.environment, is_guarded=True)
                            ph_damage = int(ph_damage * 0.5)
                            lockup_winner.health -= ph_damage
                            await self._send_channel_message(embed=discord.Embed(description=f"💪 **{lockup_loser.name}** (Powerhouse) resists the counter, dealing {ph_damage} damage back!", color=discord.Color.orange()))

                    lockup_loser.health -= counter_damage
                    lockup_winner.adjust_momentum(1)
                    lockup_loser.adjust_momentum(-1)
                    await self._send_channel_message(embed=discord.Embed(description=f"🔄 **{lockup_winner.name}** counters with a devastating move, dealing {counter_damage} damage and stealing momentum!", color=discord.Color.blue()))

            winner_spd = lockup_winner.card.get('spd', 0)
            loser_spd = lockup_loser.card.get('spd', 0)
            
            chain_chance = get_chain_probability(winner_spd, loser_spd)
            if random.random() < chain_chance:
                await self._send_channel_message(embed=discord.Embed(description=f"⚡ **{lockup_winner.name}** is too fast and gets a chance to chain a follow-up move!", color=discord.Color.blue()))
                
                chain_view = ChainMoveSelectView(lockup_winner, lockup_winner.user.id)
                try:
                    chain_embed = discord.Embed(
                        title="⚡ Chain Opportunity!",
                        description="Quick! Choose a follow-up move to chain into your attack!",
                        color=discord.Color.blue()
                    )
                    chain_msg = await lockup_winner.user.send(embed=chain_embed, view=chain_view)
                    chain_view.message = chain_msg
                    await chain_view.wait()
                except discord.Forbidden:
                    await self._send_channel_message(content=f"Could not DM {lockup_winner.user.mention}, chain opportunity missed.")
                    chain_view.selected_move_index = -1

                if chain_view.selected_move_index != -1:
                    chain_move_idx = chain_view.selected_move_index
                    chain_move_data = lockup_winner.card.get("moves", [])[chain_move_idx]
                    
                    await self._send_channel_message(embed=discord.Embed(description=f"⛓️ **{lockup_winner.name}** follows up with a **{chain_move_data['name']}**!", color=discord.Color.blue()))

                    chain_damage, chain_crit, _, _, _ = lockup_winner.attack(
                        chain_move_idx, chain_move_data, lockup_loser, self.match.environment, is_guarded=False, damage_scale=0.6
                    )
                    
                    chain_momentum_mod = 1.0 + (lockup_winner.momentum * 0.05)
                    chain_damage = int(chain_damage * chain_momentum_mod)
                    
                    ovr_diff_chain = lockup_winner.card.get('ovr', 70) - lockup_loser.card.get('ovr', 70)
                    ovr_mod_chain = max(min(ovr_diff_chain * 0.0075, 0.20), -0.20)
                    chain_damage = int(chain_damage * (1 + ovr_mod_chain))

                    lockup_loser.health -= chain_damage
                    if lockup_winner == self.fighter1:
                        chain_m1, chain_d1, chain_crit1 = chain_move_data, chain_damage, chain_crit
                    else:
                        chain_m2, chain_d2, chain_crit2 = chain_move_data, chain_damage, chain_crit
                    lockup_winner.adjust_momentum(1)
                    
                    await self._send_channel_message(embed=discord.Embed(description=f"💥 The chained **{chain_move_data['name']}** deals an extra **{chain_damage}** damage!", color=discord.Color.red()))


                # Strategy Bonus: Chain Wrestler
                chain_strategy = STRATEGIES.get("Chain Wrestler", {})
                if lockup_winner.match_strategy == "Chain Wrestler" and chain_view.selected_move_index != -1 and chain_strategy.get("chain_momentum_bonus"):
                    lockup_winner.adjust_momentum(chain_strategy.get("chain_momentum_bonus", 0))
                    await self._send_channel_message(embed=discord.Embed(description=f"🔗 **{lockup_winner.name}** ({lockup_winner.match_strategy}) gains extra momentum from the chain!", color=discord.Color.gold()))

        elif is_collision:
            pass

        d1, crit1, weapon1, stam1_loss, reflect1, guard_used1, finisher1 = 0, False, False, 0, 0, False, False
        d2, crit2, weapon2, stam2_loss, reflect2, guard_used2, finisher2 = 0, False, False, 0, 0, False, False
        m1, m2 = {"name": "Inactive"}, {"name": "Inactive"}
        attack_order = []
        if lockup_winner == self.fighter1:
            attack_order = [(self.fighter1, self.fighter2), (self.fighter2, self.fighter1)]
        elif lockup_winner == self.fighter2:
            attack_order = [(self.fighter2, self.fighter1), (self.fighter1, self.fighter2)]
        else:
            # Randomize order on collision or neutral lockup
            attack_order = [(self.fighter1, self.fighter2), (self.fighter2, self.fighter1)]
            random.shuffle(attack_order)

        for attacker, defender in attack_order:
            if attacker.health <= 0 or defender.health <= 0: continue

            selected_move_idx = attacker.selected_move_index
            
            # Allow Taunt to proceed even with index -1
            if selected_move_idx == -1 and attacker.current_approach != "Taunt": continue
            if selected_move_idx == "tag": continue

            moves_list = attacker.card.get("moves", [])
            
            if attacker.current_approach == "Taunt":
                move_data = {"name": "Taunt", "category": "Taunt", "stamina_cost": 0}
            else:
                move_data = moves_list[selected_move_idx] if isinstance(selected_move_idx, int) and 0 <= selected_move_idx < len(moves_list) else {"name": "Inactive"}
            
            move = move_data.get("name", "")

            base_stamina_loss_for_move = random.randint(8, 15)
            if isinstance(selected_move_idx, int) and selected_move_idx == 4: base_stamina_loss_for_move += random.randint(5, 10)

            actual_stamina_cost = base_stamina_loss_for_move
            
            if attacker.match_strategy:
                strategy_details = STRATEGIES.get(attacker.match_strategy, {})
                if attacker.match_strategy == "Aggressor":
                    actual_stamina_cost = max(1, actual_stamina_cost - strategy_details.get("stamina_cost_reduction", 0))
                # Strategy Bonus: Daredevil
                elif attacker.match_strategy == "Daredevil" and is_high_risk_move(move):
                    actual_stamina_cost += strategy_details.get("stamina_penalty", 0)
                    attacker.adjust_momentum(strategy_details.get("high_risk_momentum", 0))
                    await self._send_channel_message(embed=discord.Embed(description=f"😈 **{attacker.name}** (Daredevil) takes a high risk, gaining momentum but costing more stamina!", color=discord.Color.red()))

            # Taunt Logic
            if move == "Taunt":
                if defender.momentum > attacker.momentum:
                    actual_stamina_cost = 0
                    attacker.health -= 50
                    attacker.adjust_momentum(-1)
                    await self._send_channel_message(embed=discord.Embed(description=f"😲 **{attacker.name}** tries to taunt but gets caught off guard by **{defender.name}**! **CRITICAL MISTAKE!**", color=discord.Color.red()))
                else:
                    actual_stamina_cost = 0
                    attacker.adjust_momentum(1)
                    attacker.stamina = min(100, attacker.stamina + 10)
                    attacker.crowd_excitement += 15
                    await self._send_channel_message(embed=discord.Embed(description=f"🗣️ **{attacker.name}** plays to the crowd! The fans are going wild! (+1 Momentum, +Stamina)", color=discord.Color.gold()))
                    return

            attacker.stamina = max(0, attacker.stamina - actual_stamina_cost)

            move_idx_for_attack = selected_move_idx if isinstance(selected_move_idx, int) else -1
            damage, crit, weapon_used, reflected, is_finisher = attacker.attack(
                move_idx_for_attack, move_data, defender, self.match.environment, is_guarded=(defender.current_approach == "Rest/Counter")
            )
            
            # Apply Environment Effects (Random Chance)
            environment = self.match.environment
            if random.random() < 0.15:
                if environment["effect"] == "chaos_mode":
                    damage = int(damage * random.uniform(0.8, environment.get("multiplier", 1.4)))
                    await self._send_channel_message(embed=discord.Embed(description=f"💥 **CHAOS!** The unpredictable environment alters the impact of the move!", color=discord.Color.orange()))
                elif environment["effect"] == "weapon_damage" and weapon_used:
                    damage = int(damage * environment.get("multiplier", 1.25))
                    await self._send_channel_message(embed=discord.Embed(description=f"⛓️ The **{environment['name']}** makes that weapon attack even more brutal!", color=discord.Color.dark_grey()))

            momentum_damage_mod = 1.0 + (attacker.momentum * 0.05)
            damage = int(damage * momentum_damage_mod)

            ovr_attacker = attacker.card.get('ovr', 70)
            ovr_defender = defender.card.get('ovr', 70)
            ovr_diff = ovr_attacker - ovr_defender
            ovr_modifier = max(min(ovr_diff * 0.0075, 0.20), -0.20)
            damage = int(damage * (1 + ovr_modifier))

            if reflected > 0: attacker.health -= reflected
            defender.health -= damage

            move_momentum_gain = move_data.get("momentum_gain", 0)
            damage_momentum_gain = damage // 100
            total_momentum_gain = int(move_momentum_gain or 0) + damage_momentum_gain
            attacker.adjust_momentum(total_momentum_gain)
            
            if attacker == self.fighter1:
                d1, crit1, weapon1, stam1_loss, reflect1, finisher1 = damage, crit, weapon_used, actual_stamina_cost, reflected, is_finisher
                m1 = move_data
            else:
                d2, crit2, weapon2, stam2_loss, reflect2, finisher2 = damage, crit, weapon_used, actual_stamina_cost, reflected, is_finisher
                m2 = move_data

            if isinstance(selected_move_idx, int) and selected_move_idx >= 0:
                attacker.used_moves.append(selected_move_idx)
                if len(attacker.used_moves) > 2: attacker.used_moves.pop(0)


        rec1 = self.fighter1.recover_stamina()
        rec2 = self.fighter2.recover_stamina()

        # Momentum Decay for losing side
        if self.fighter1.health < self.fighter2.health and self.fighter1.momentum > 0:
            self.fighter1.adjust_momentum(-1)
            await self._send_channel_message(embed=discord.Embed(description=f"📉 **{self.fighter1.name}** loses 1 momentum due to being behind!", color=discord.Color.dark_grey()))
        if self.fighter2.health < self.fighter1.health and self.fighter2.momentum > 0:
            self.fighter2.adjust_momentum(-1)
            await self._send_channel_message(embed=discord.Embed(description=f"📉 **{self.fighter2.name}** loses 1 momentum due to being behind!", color=discord.Color.dark_grey()))


        if crit1 or finisher1: self.fighter1.build_crowd_excitement(15)
        if crit2 or finisher2: self.fighter2.build_crowd_excitement(15)

        # Crowd Reaction (Random)
        if random.random() < 0.1:
            if self.fighter1.momentum > self.fighter2.momentum:
                self.fighter1.adjust_momentum(1)
                await self._send_channel_message(embed=discord.Embed(description=f"📣 The crowd erupts for **{self.fighter1.name}**! They gain bonus momentum!", color=discord.Color.gold()))
            elif self.fighter2.momentum > self.fighter1.momentum:
                self.fighter2.adjust_momentum(1)
                await self._send_channel_message(embed=discord.Embed(description=f"📣 The crowd is on their feet for **{self.fighter2.name}**! They gain bonus momentum!", color=discord.Color.gold()))

        self.match.update_crowd_level(15 if finisher1 or finisher2 else (5 if crit1 or crit2 else 2))

        # Send Result Embed
        try:
            await self._send_channel_message(embed=self.result_embed(
                round_num, d1, d2, m1, m2, "", "", crit1, crit2, weapon1, weapon2, booster_messages, chain_m1, chain_d1, chain_crit1, chain_m2, chain_d2, chain_crit2,
                reflect1, reflect2, guard_used1, guard_used2, stam1_loss, stam2_loss, rec1, rec2, finisher1, finisher2
            ))
        except Exception as e:
            logger.error(f"Error sending result embed: {e}")
            pass

        # Send Status Embed at the end of the round
        try:
            status_title = f"`🔔 ROUND {round_num} STATUS`"
            if self.fighter1.health <= 0 or self.fighter2.health <= 0:
                status_title = "`🔔 FINAL STATUS`"
            await self._send_channel_message(embed=self.status_embed_new(round_num, title=status_title))
        except Exception:
            pass

    def status_embed_new(self, r, title=None):
        """New status embed including Momentum and Progress Bars."""
        embed_title = title if title else f"`🔔 ROUND {r} STATUS`"
        e = discord.Embed(title=embed_title, color=discord.Color.brand_green())
        
        # Fighter 1 Status
        hp_bar1 = create_progress_bar(max(0, self.fighter1.health), self.fighter1.max_health, length=10, filled_emoji="🟩", empty_emoji="⬛")
        st_bar1 = create_progress_bar(self.fighter1.stamina, 100, length=8, filled_emoji="⚡", empty_emoji="⚫")
        mom_bar1 = "🔥" * self.fighter1.momentum + "⚪" * (5 - self.fighter1.momentum)
        
        f1_val = (
            f"**HP:** `{hp_bar1} {max(0, self.fighter1.health)}/{self.fighter1.max_health}`\n"
            f"**STM:** `{st_bar1} {self.fighter1.stamina}/100`\n"
            f"**MOM:** `{mom_bar1}`"
        )
        e.add_field(name=f"`🔵 {self.fighter1.name}`", value=f1_val, inline=True)

        # Fighter 2 Status
        hp_bar2 = create_progress_bar(max(0, self.fighter2.health), self.fighter2.max_health, length=10, filled_emoji="🟩", empty_emoji="⬛")
        st_bar2 = create_progress_bar(self.fighter2.stamina, 100, length=8, filled_emoji="⚡", empty_emoji="⚫")
        mom_bar2 = "🔥" * self.fighter2.momentum + "⚪" * (5 - self.fighter2.momentum)

        f2_val = (
            f"**HP:** `{hp_bar2} {max(0, self.fighter2.health)}/{self.fighter2.max_health}`\n"
            f"**STM:** `{st_bar2} {self.fighter2.stamina}/100`\n"
            f"**MOM:** `{mom_bar2}`"
        )
        e.add_field(name=f"`🔴 {self.fighter2.name}`", value=f2_val, inline=True)
        
        e.set_footer(text=f"Strategy: {self.fighter1.match_strategy} vs {self.fighter2.match_strategy}")
        return e

    def result_embed(self, r, d1, d2, m1, m2, style_msg1, style_msg2, crit1, crit2, weapon1, weapon2, booster_messages, chain_m1, chain_d1, chain_crit1, chain_m2, chain_d2, chain_crit2, reflect1, reflect2, guard_used1, guard_used2, stam1_loss, stam2_loss, rec1, rec2, finisher1, finisher2): # type: ignore
        e = discord.Embed(title=f"`🥊ROUND {r} RESULTS`", color=discord.Color.blue())
        
        p1_lockup_res = "loss"
        p2_lockup_res = "loss"
        if self.fighter1.current_approach and self.fighter2.current_approach:
            p1_lockup_res = "win" if LOCKUP_RULES.get(self.fighter1.current_approach) == self.fighter2.current_approach else "loss"
            p2_lockup_res = "win" if LOCKUP_RULES.get(self.fighter2.current_approach) == self.fighter1.current_approach else "loss"
            if self.fighter1.current_approach == self.fighter2.current_approach:
                p1_lockup_res = "collision"
                p2_lockup_res = "collision"
        
        if self.fighter1.current_approach == "Rest/Counter" and p1_lockup_res == "win":
            p1_lockup_res = "counter"
        if self.fighter2.current_approach == "Rest/Counter" and p2_lockup_res == "win":
            p2_lockup_res = "counter"

        s1 = self.commentary.get_move_commentary(self.fighter1, self.fighter2, m1, d1, crit1, p1_lockup_res)
        s2 = self.commentary.get_move_commentary(self.fighter2, self.fighter1, m2, d2, crit2, p2_lockup_res)

        action_text = ""
        
        # Fighter 1 Action
        prefix1 = "💥" if crit1 else "👊"
        if finisher1: prefix1 = "☠️"
        action_text += f"{prefix1} **{self.fighter1.name}**: {s1}\n"
        if chain_m1:
            chain_s1 = self.commentary.get_move_commentary(self.fighter1, self.fighter2, chain_m1, chain_d1, chain_crit1, 'win', is_chain=True)
            action_text += f"  ↪️ **CHAIN!** {chain_s1}\n"

        action_text += "\n"

        # Fighter 2 Action
        prefix2 = "💥" if crit2 else "👊"
        if finisher2: prefix2 = "☠️"
        action_text += f"{prefix2} **{self.fighter2.name}**: {s2}\n"
        if chain_m2:
            chain_s2 = self.commentary.get_move_commentary(self.fighter2, self.fighter1, chain_m2, chain_d2, chain_crit2, 'win', is_chain=True)
            action_text += f"  ↪️ **CHAIN!** {chain_s2}\n"

        e.description = action_text

        equipment_lines = []
        if weapon1: 
            equipment_lines.append(f"⚔️ **{self.fighter1.name}** used {self.fighter1.weapon['name']}!")
        if weapon2: 
            equipment_lines.append(f"⚔️ **{self.fighter2.name}** used {self.fighter2.weapon['name']}!")
        if booster_messages:
            for booster_msg in booster_messages:
                formatted_msg = "🧪 " + booster_msg.replace("**", "")
                equipment_lines.append(formatted_msg)
        
        if equipment_lines:
            e.add_field(name="⚙️ **Equipment & Boosters**", value="\n".join(equipment_lines), inline=False)

        footer_text = (
            f"{self.fighter1.name}: -{stam1_loss}/+{rec1} STM ({self.fighter1.stamina}) | "
            f"{self.fighter2.name}: -{stam2_loss}/+{rec2} STM ({self.fighter2.stamina})"
        )
        e.set_footer(text=footer_text)
        return e