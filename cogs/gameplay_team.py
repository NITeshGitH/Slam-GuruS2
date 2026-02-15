import discord
import asyncio
import random
import logging
from typing import Optional, List, Tuple
from functools import wraps
from .gameplay_utils import (
    CommentaryEngine,
    Fighter,
    Match,
    Team,
    STYLE_ADVANTAGE,
    STYLE_EMOJIS,
    TYPE_EMOJIS,
    MoveSelectView,
    StrategySelectView,
    ChainMoveSelectView,
    get_chain_probability,
    is_high_risk_move,
    STRATEGIES,
    INACTIVITY_PENALTY,
    INITIAL_MOVE_TIMEOUT,
)
from .gameplay_1v1 import GameplayDatabaseService

logger = logging.getLogger(__name__)

# --- Duplicated utilities (to avoid touching gameplay_1v1.py) ---
LOCKUP_RULES = {"Strike": "Grapple", "Grapple": "Rest/Counter", "Rest/Counter": "Strike"}

def create_progress_bar(current, max_val, length=10, filled_emoji="🟩", empty_emoji="⬜"):
    if max_val <= 0: max_val = 1
    percent = max(0.0, min(1.0, current / max_val))
    filled_length = int(length * percent)
    return filled_emoji * filled_length + empty_emoji * (length - filled_length)


class TeamBattleHandler:
    def __init__(self, bot, interaction, teams_data, match_type, team_orders=None, participants: Optional[set] = None):
        self.bot = bot
        self.ctx = interaction
        self.teams_data = teams_data
        self.match_type = match_type
        self.commentary = CommentaryEngine()
        self.team_orders = team_orders
        self.participants = participants or set()
        self._active_views = {}
        self.all_participants: List = []

        # --- Result attributes (read by gameplay.py) ---
        self.inactivity_outcome = False
        self.inactivity_reason: Optional[str] = None
        self.inactive_players: List[int] = []
        self.forced_winner = None  # Set to a User obj if one side forfeits
        self.winning_team_index: Optional[int] = None

        # --- Build teams ---
        self.teams: List[Team] = []
        for i, team_data in enumerate(self.teams_data):
            fighters = []
            if self.team_orders and i < len(self.team_orders):
                ordered_team_data = [team_data[j] for j in self.team_orders[i]]
            else:
                ordered_team_data = team_data

            for user, card in ordered_team_data:
                self.all_participants.append(user)
                fighters.append(Fighter(user, card))
            self.teams.append(Team(fighters))

        self.match = Match(self.teams, self.match_type)

    # ──────────────────── Messaging helpers ────────────────────
    async def _send_channel_message(self, content=None, embed=None, view=None):
        """Send messages to the channel directly (not as followup)."""
        try:
            return await self.ctx.channel.send(content=content, embed=embed, view=view)
        except Exception as e:
            logger.error(f"Failed to send channel message: {e}")

    # ──────────────────── DM accessibility ────────────────────
    async def _check_dm_accessibility(self) -> bool:
        async def check_user(user):
            try:
                await user.send(
                    embed=discord.Embed(description="Checking connection for battle...", color=discord.Color.green()),
                    delete_after=1.0,
                )
                return True
            except discord.Forbidden:
                return False
            except Exception:
                return True

        results = await asyncio.gather(*[check_user(u) for u in self.all_participants])
        for user, ok in zip(self.all_participants, results):
            if not ok:
                await self._send_channel_message(
                    content=f"🚫 **Battle Canceled:** I cannot send DMs to {user.mention}. Please enable DMs from server members."
                )
                return False
        return True

    # ──────────────────── Strategy selection ────────────────────
    async def _setup_strategies(self):
        async def get_strategy(user):
            view = StrategySelectView(user.id)
            try:
                msg = await user.send("Choose your secret match strategy for this battle:", view=view)
                view.message = msg
                await view.wait()
                return view.strategy
            except discord.Forbidden:
                logger.warning(f"Cannot DM {user.display_name} for strategy. Assigning random.")
                return random.choice(["Chain Wrestler", "Aggressor", "Daredevil", "Powerhouse"])

        strategies = await asyncio.gather(*[get_strategy(u) for u in self.all_participants])
        idx = 0
        for team in self.teams:
            for fighter in team.fighters:
                fighter.match_strategy = strategies[idx]
                idx += 1

        await self._send_channel_message(
            embed=discord.Embed(
                title="`🤫 Strategies Locked In`",
                description="All competitors have secretly chosen their game plan!",
                color=discord.Color.purple(),
            )
        )

    # ──────────────────── Main run loop ────────────────────
    async def run(self):
        if not await self._check_dm_accessibility():
            self.inactivity_outcome = True
            self.inactivity_reason = "Battle canceled due to DM settings."
            return

        await self._setup_strategies()
        if self.inactivity_outcome:
            return

        await self.send_battle_start()

        # Apply environment effects to everyone
        for team in self.teams:
            for fighter in team.fighters:
                self.match.apply_environment_effects(fighter)

        # Initial status
        try:
            await self._send_channel_message(embed=self._status_embed(1, title="`🔔 INITIAL STATUS`"))
        except Exception:
            pass

        round_num = 1
        while not self.match.is_over():
            if self.inactivity_outcome:
                break
            await self._battle_round(round_num)
            round_num += 1
            self.match.rounds = round_num - 1

        # Determine winning team
        if not self.inactivity_outcome:
            for i, team in enumerate(self.teams):
                if team.is_alive():
                    self.winning_team_index = i
                    break

        await self.send_battle_end_dms()

    # ──────────────────── Battle start embed ────────────────────
    async def send_battle_start(self):
        embed = discord.Embed(
            title=f"`💥 {self.match_type.upper()} TAG TEAM BATTLE! 💥`",
            description="The bell rings! Teams, get ready!",
            color=discord.Color.dark_red(),
        )

        for i, team in enumerate(self.teams):
            team_lines = []
            for fighter in team.fighters:
                style = fighter.card.get("style", "Unknown")
                style_e = STYLE_EMOJIS.get(style, "")
                card_type = fighter.card.get("card_type", "Base")
                type_e = TYPE_EMOJIS.get(card_type, "🅑")
                team_lines.append(
                    f"**{fighter.name}** ({fighter.user.display_name})\n"
                    f"> Style: {style} {style_e} | Type: {type_e}\n"
                    f"> Weapon: {fighter.weapon['name']} {fighter.weapon['emoji']}\n"
                    f"> Booster: {fighter.booster['name']} {fighter.booster['emoji']}"
                )
            embed.add_field(
                name=f"{'🔵' if i == 0 else '🔴'} Team {i + 1}",
                value="\n".join(team_lines),
                inline=True,
            )

        env = self.match.environment
        embed.add_field(
            name="🏟️ Arena",
            value=f"{env['name']} {env['emoji']}\n*{env['effect'].replace('_', ' ').title()} Effect Active*",
            inline=False,
        )
        try:
            await self._send_channel_message(embed=embed)
        except Exception as e:
            logger.error(f"Failed to send battle start message: {e}")

    # ──────────────────── Battle end DMs ────────────────────
    async def send_battle_end_dms(self):
        team1_names = " & ".join([f"`{f.name}`" for f in self.teams[0].fighters])
        team2_names = " & ".join([f"`{f.name}`" for f in self.teams[1].fighters])

        end_message = (
            f"**⚔️ {self.match_type.upper()} Battle End! ⚔️**\n\n"
            f"The match between Team 1 ({team1_names}) and Team 2 ({team2_names}) has ended.\n"
            f"Check the results in the {self.ctx.channel.mention} channel!"
        )
        for user in self.all_participants:
            try:
                await user.send(end_message)
            except discord.Forbidden:
                logger.warning(f"Could not send battle end DM to {user.name} ({user.id}).")

    # ──────────────────── Single round ────────────────────
    async def _battle_round(self, round_num):
        # --- Boosters in rounds 2-3 ---
        booster_messages = []
        if round_num in (2, 3):
            for team in self.teams:
                for fighter in team.fighters:
                    if fighter.health > 0 and not fighter.booster_used:
                        msg, ok = fighter.use_booster()
                        if ok:
                            booster_messages.append(msg)

        # --- Gather active fighters (one per team) ---
        active_fighters: List[Fighter] = []
        for team in self.teams:
            af = team.active_fighter()
            if af and af.health > 0:
                active_fighters.append(af)

        if len(active_fighters) < 2:
            return  # match is over

        fighter1 = active_fighters[0]
        fighter2 = active_fighters[1]

        # --- Send move selection DMs concurrently ---
        can_tag_1 = len(self.teams[0].get_benched_fighters()) > 0
        can_tag_2 = len(self.teams[1].get_benched_fighters()) > 0

        view1 = MoveSelectView(fighter1, fighter1.user.id, can_tag=can_tag_1)
        view2 = MoveSelectView(fighter2, fighter2.user.id, can_tag=can_tag_2)

        async def send_and_wait(fighter, view, rn):
            try:
                embed = discord.Embed(
                    title=f"`⚔️ TACTICAL DECISION: ROUND {rn}`",
                    description="*The arena is loud. Your opponent is ready. Make your call.*",
                    color=discord.Color.from_rgb(255, 215, 0),
                )
                embed.add_field(name="🔥 Strike", value="> **Beats Grapple**\n> *Fast & Direct*", inline=True)
                embed.add_field(name="🤼 Grapple", value="> **Beats Rest**\n> *Powerful Throws*", inline=True)
                embed.add_field(name="💤 Rest/Counter", value="> **Beats Strike**\n> *Regain Energy*", inline=True)
                embed.add_field(name="🗣️ Taunt", value="**Risk/Reward:** Gain Momentum if safe, take extra damage if hit.", inline=False)
                embed.set_footer(text=f"Select your approach below... | ⏳ {int(INITIAL_MOVE_TIMEOUT)}s Time Limit | ⚠️ Inactivity Penalty: -25% HP")

                try:
                    msg = await fighter.user.send(embed=embed, view=view)
                except discord.Forbidden:
                    await self.ctx.channel.send(f"{fighter.user.mention}, I can't send you a DM. Please check your privacy settings.")
                    raise
                view.message = msg
                await view.wait()
                return view
            except discord.Forbidden:
                logger.warning(f"Cannot DM {fighter.user.display_name}, treating as AFK.")
                view.selected_move_index = -1
                return view

        view1, view2 = await asyncio.gather(
            send_and_wait(fighter1, view1, round_num),
            send_and_wait(fighter2, view2, round_num),
        )

        # --- AFK / inactivity ---
        p1_timed_out = view1.timed_out
        p2_timed_out = view2.timed_out

        if p1_timed_out: fighter1.afk_counter += 1
        else: fighter1.afk_counter = 0
        if p2_timed_out: fighter2.afk_counter += 1
        else: fighter2.afk_counter = 0

        p1_forfeit = fighter1.afk_counter >= 2
        p2_forfeit = fighter2.afk_counter >= 2

        if p1_forfeit or p2_forfeit:
            if p1_forfeit:
                fighter1.health = 0
                await GameplayDatabaseService.apply_inactivity_penalty(str(fighter1.user.id), INACTIVITY_PENALTY)
                await self._send_channel_message(embed=discord.Embed(
                    description=f"⏳ **{fighter1.name}** forfeited due to inactivity!", color=discord.Color.red()
                ))
            if p2_forfeit:
                fighter2.health = 0
                await GameplayDatabaseService.apply_inactivity_penalty(str(fighter2.user.id), INACTIVITY_PENALTY)
                await self._send_channel_message(embed=discord.Embed(
                    description=f"⏳ **{fighter2.name}** forfeited due to inactivity!", color=discord.Color.red()
                ))
            # Check if entire team is eliminated
            for team in self.teams:
                if not team.is_alive():
                    pass  # match.is_over() will pick this up
            return

        # --- Apply HP penalty for single timeout (not yet forfeit) ---
        if p1_timed_out and not p1_forfeit:
            penalty = int(fighter1.max_health * 0.25)
            fighter1.health -= penalty
            fighter1.penalize_for_inactivity()
            try:
                await self._send_channel_message(embed=discord.Embed(
                    description=f"⚠️ **{fighter1.user.mention}** ran out of time! **-25% HP Penalty** applied!", color=discord.Color.red()
                ))
            except Exception:
                pass

        if p2_timed_out and not p2_forfeit:
            penalty = int(fighter2.max_health * 0.25)
            fighter2.health -= penalty
            fighter2.penalize_for_inactivity()
            try:
                await self._send_channel_message(embed=discord.Embed(
                    description=f"⚠️ **{fighter2.user.mention}** ran out of time! **-25% HP Penalty** applied!", color=discord.Color.red()
                ))
            except Exception:
                pass

        # --- Extract approach selections ---
        fighter1.current_approach = getattr(view1, "selected_approach", None)
        fighter1.is_taunting = fighter1.current_approach == "Taunt"
        fighter1.selected_finisher = getattr(view1, "selected_finisher", False)
        fighter1.selected_move_index = getattr(view1, "selected_move_index", -1)

        fighter2.current_approach = getattr(view2, "selected_approach", None)
        fighter2.is_taunting = fighter2.current_approach == "Taunt"
        fighter2.selected_finisher = getattr(view2, "selected_finisher", False)
        fighter2.selected_move_index = getattr(view2, "selected_move_index", -1)

        # --- Handle tag-outs ---
        tag_messages = []
        for view, fighter_obj, team_idx in [(view1, fighter1, 0), (view2, fighter2, 1)]:
            if getattr(view, "selected_move_index", None) == "tag":
                team = self.teams[team_idx]
                benched = team.get_benched_fighters()
                if benched:
                    old_name = fighter_obj.name
                    new_fighter = random.choice(benched)
                    new_idx = team.fighters.index(new_fighter)
                    team.active_fighter_index = new_idx
                    tag_messages.append(f"🔄 **{old_name}** tags out! **{new_fighter.name}** enters the ring!")
                    # Re-assign active fighter ref
                    if team_idx == 0:
                        fighter1 = new_fighter
                    else:
                        fighter2 = new_fighter

        for tm in tag_messages:
            await self._send_channel_message(embed=discord.Embed(description=tm, color=discord.Color.teal()))

        # --- Simplified finisher (auto-resolve, no pin mini-game) ---
        if fighter1.momentum >= 5 and fighter1.selected_finisher:
            result = await self._resolve_finisher(fighter1, fighter2)
            if result:
                await self._send_round_end(round_num, booster_messages)
                return

        if fighter2.momentum >= 5 and fighter2.selected_finisher:
            result = await self._resolve_finisher(fighter2, fighter1)
            if result:
                await self._send_round_end(round_num, booster_messages)
                return

        # --- Lockup resolution ---
        p1_approach = fighter1.current_approach
        p2_approach = fighter2.current_approach

        lockup_winner: Optional[Fighter] = None
        lockup_loser: Optional[Fighter] = None
        is_collision = False
        chain_m1, chain_d1, chain_crit1 = None, 0, False
        chain_m2, chain_d2, chain_crit2 = None, 0, False
        lockup_message = ""

        if not p1_approach or not p2_approach:
            lockup_message = "A fumbled lock-up due to inactivity!"
        elif p1_approach == p2_approach:
            is_collision = True
            lockup_message = f"**Collision!** Both chose {p1_approach}!"
        elif LOCKUP_RULES.get(p1_approach) == p2_approach:
            lockup_winner = fighter1
            lockup_loser = fighter2
            lockup_message = f"**{fighter1.name}'s {p1_approach}** beats **{fighter2.name}'s {p2_approach}**!"
        elif LOCKUP_RULES.get(p2_approach) == p1_approach:
            lockup_winner = fighter2
            lockup_loser = fighter1
            lockup_message = f"**{fighter2.name}'s {p2_approach}** beats **{fighter1.name}'s {p1_approach}**!"
        else:
            lockup_message = "A strange lock-up, no clear winner!"

        await self._send_channel_message(embed=discord.Embed(description=lockup_message, color=discord.Color.light_grey()))

        if lockup_winner and lockup_loser:
            lockup_winner.adjust_momentum(1)

            # Style advantage bonus
            winner_style = lockup_winner.card.get("style")
            loser_style = lockup_loser.card.get("style")
            if winner_style and STYLE_ADVANTAGE.get(winner_style) == loser_style:
                lockup_winner.adjust_momentum(1)
                await self._send_channel_message(embed=discord.Embed(
                    description=f"✨ **{lockup_winner.name}** gains extra momentum due to **Style Advantage!**", color=discord.Color.gold()
                ))

            # Rest/Counter special logic
            powerhouse_strategy = STRATEGIES.get("Powerhouse", {})
            if lockup_winner.current_approach == "Rest/Counter":
                if lockup_loser.current_approach == "Strike":
                    lockup_winner.recover_stamina()
                    lockup_winner.adjust_momentum(1)
                    await self._send_channel_message(embed=discord.Embed(
                        description=f"💤 **{lockup_winner.name}** dodges the attack and recovers stamina!", color=discord.Color.green()
                    ))
                    # Powerhouse partial through
                    if lockup_loser.match_strategy == "Powerhouse" and powerhouse_strategy.get("cannot_be_reversed"):
                        ph_idx = lockup_loser.selected_move_index
                        if isinstance(ph_idx, int) and ph_idx != -1:
                            ph_move = lockup_loser.card.get("moves", [])[ph_idx]
                            ph_dmg, _, _, _, _ = lockup_loser.attack(ph_idx, ph_move, lockup_winner, self.match.environment, is_guarded=True)
                            ph_dmg = int(ph_dmg * 0.25)
                            lockup_winner.health -= ph_dmg
                            await self._send_channel_message(embed=discord.Embed(
                                description=f"💪 **{lockup_loser.name}** (Powerhouse) powers through for {ph_dmg} damage!", color=discord.Color.orange()
                            ))

                elif lockup_loser.current_approach == "Grapple":
                    counter_damage = random.randint(50, 100)
                    if lockup_loser.match_strategy == "Powerhouse" and powerhouse_strategy.get("counter_damage_reduction"):
                        counter_damage = int(counter_damage * (1 - powerhouse_strategy.get("counter_damage_reduction", 0)))
                    lockup_loser.health -= counter_damage
                    lockup_winner.adjust_momentum(1)
                    lockup_loser.adjust_momentum(-1)
                    await self._send_channel_message(embed=discord.Embed(
                        description=f"🔄 **{lockup_winner.name}** counters with a devastating move, dealing {counter_damage} damage!", color=discord.Color.blue()
                    ))

            # --- Chain move opportunity ---
            winner_spd = lockup_winner.card.get("spd", 0)
            loser_spd = lockup_loser.card.get("spd", 0)
            chain_chance = get_chain_probability(winner_spd, loser_spd)

            if random.random() < chain_chance:
                await self._send_channel_message(embed=discord.Embed(
                    description=f"⚡ **{lockup_winner.name}** is too fast and gets a chance to chain a follow-up move!", color=discord.Color.blue()
                ))

                chain_view = ChainMoveSelectView(lockup_winner, lockup_winner.user.id)
                try:
                    chain_embed = discord.Embed(
                        title="⚡ Chain Opportunity!",
                        description="Quick! Choose a follow-up move to chain into your attack!",
                        color=discord.Color.blue(),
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

                    await self._send_channel_message(embed=discord.Embed(
                        description=f"⛓️ **{lockup_winner.name}** follows up with a **{chain_move_data['name']}**!", color=discord.Color.blue()
                    ))

                    chain_damage, chain_crit, _, _, _ = lockup_winner.attack(
                        chain_move_idx, chain_move_data, lockup_loser, self.match.environment, is_guarded=False, damage_scale=0.6
                    )
                    chain_momentum_mod = 1.0 + (lockup_winner.momentum * 0.05)
                    chain_damage = int(chain_damage * chain_momentum_mod)

                    ovr_diff_chain = lockup_winner.card.get("ovr", 70) - lockup_loser.card.get("ovr", 70)
                    ovr_mod_chain = max(min(ovr_diff_chain * 0.0075, 0.20), -0.20)
                    chain_damage = int(chain_damage * (1 + ovr_mod_chain))

                    lockup_loser.health -= chain_damage
                    if lockup_winner == fighter1:
                        chain_m1, chain_d1, chain_crit1 = chain_move_data, chain_damage, chain_crit
                    else:
                        chain_m2, chain_d2, chain_crit2 = chain_move_data, chain_damage, chain_crit
                    lockup_winner.adjust_momentum(1)

                    await self._send_channel_message(embed=discord.Embed(
                        description=f"💥 The chained **{chain_move_data['name']}** deals an extra **{chain_damage}** damage!", color=discord.Color.red()
                    ))

                # Chain Wrestler strategy bonus
                chain_strategy = STRATEGIES.get("Chain Wrestler", {})
                if lockup_winner.match_strategy == "Chain Wrestler" and chain_view.selected_move_index != -1 and chain_strategy.get("chain_momentum_bonus"):
                    lockup_winner.adjust_momentum(chain_strategy.get("chain_momentum_bonus", 0))
                    await self._send_channel_message(embed=discord.Embed(
                        description=f"🔗 **{lockup_winner.name}** ({lockup_winner.match_strategy}) gains extra momentum from the chain!", color=discord.Color.gold()
                    ))

        elif is_collision:
            pass  # No advantage

        # --- Execute main attacks ---
        d1, crit1, weapon1, stam1_loss, reflect1, finisher1 = 0, False, False, 0, 0, False
        d2, crit2, weapon2, stam2_loss, reflect2, finisher2 = 0, False, False, 0, 0, False
        m1, m2 = {"name": "Inactive"}, {"name": "Inactive"}

        # Determine attack order
        if lockup_winner == fighter1:
            attack_order = [(fighter1, fighter2), (fighter2, fighter1)]
        elif lockup_winner == fighter2:
            attack_order = [(fighter2, fighter1), (fighter1, fighter2)]
        else:
            attack_order = [(fighter1, fighter2), (fighter2, fighter1)]
            random.shuffle(attack_order)

        for attacker, defender in attack_order:
            if attacker.health <= 0 or defender.health <= 0:
                continue

            selected_move_idx = attacker.selected_move_index
            if selected_move_idx == -1 and attacker.current_approach != "Taunt":
                continue
            if selected_move_idx == "tag":
                continue

            moves_list = attacker.card.get("moves", [])

            if attacker.current_approach == "Taunt":
                move_data = {"name": "Taunt", "category": "Taunt", "stamina_cost": 0}
            else:
                move_data = moves_list[selected_move_idx] if isinstance(selected_move_idx, int) and 0 <= selected_move_idx < len(moves_list) else {"name": "Inactive"}

            move = move_data.get("name", "")
            base_stamina_loss = random.randint(8, 15)
            if isinstance(selected_move_idx, int) and selected_move_idx == 4:
                base_stamina_loss += random.randint(5, 10)
            actual_stamina_cost = base_stamina_loss

            # Strategy stamina modifiers
            if attacker.match_strategy:
                strategy_details = STRATEGIES.get(attacker.match_strategy, {})
                if attacker.match_strategy == "Aggressor":
                    actual_stamina_cost = max(1, actual_stamina_cost - strategy_details.get("stamina_cost_reduction", 0))
                elif attacker.match_strategy == "Daredevil" and is_high_risk_move(move):
                    actual_stamina_cost += strategy_details.get("stamina_penalty", 0)
                    attacker.adjust_momentum(strategy_details.get("high_risk_momentum", 0))
                    await self._send_channel_message(embed=discord.Embed(
                        description=f"😈 **{attacker.name}** (Daredevil) takes a high risk, gaining momentum!", color=discord.Color.red()
                    ))

            # Taunt logic
            if move == "Taunt":
                if defender.momentum > attacker.momentum:
                    attacker.health -= 50
                    attacker.adjust_momentum(-1)
                    await self._send_channel_message(embed=discord.Embed(
                        description=f"😲 **{attacker.name}** tries to taunt but gets caught! **CRITICAL MISTAKE!**", color=discord.Color.red()
                    ))
                else:
                    attacker.adjust_momentum(1)
                    attacker.stamina = min(100, attacker.stamina + 10)
                    attacker.crowd_excitement += 15
                    await self._send_channel_message(embed=discord.Embed(
                        description=f"🗣️ **{attacker.name}** plays to the crowd! (+1 Momentum, +Stamina)", color=discord.Color.gold()
                    ))
                    return  # Taunt ends the round

            attacker.stamina = max(0, attacker.stamina - actual_stamina_cost)

            move_idx = selected_move_idx if isinstance(selected_move_idx, int) else -1
            damage, crit, weapon_used, reflected, is_finisher = attacker.attack(
                move_idx, move_data, defender, self.match.environment, is_guarded=(defender.current_approach == "Rest/Counter")
            )

            # Environment effects (random)
            environment = self.match.environment
            if random.random() < 0.15:
                if environment["effect"] == "chaos_mode":
                    damage = int(damage * random.uniform(0.8, environment.get("multiplier", 1.4)))
                    await self._send_channel_message(embed=discord.Embed(
                        description="💥 **CHAOS!** The environment alters the impact!", color=discord.Color.orange()
                    ))
                elif environment["effect"] == "weapon_damage" and weapon_used:
                    damage = int(damage * environment.get("multiplier", 1.25))
                    await self._send_channel_message(embed=discord.Embed(
                        description=f"⛓️ The **{environment['name']}** makes that weapon attack even more brutal!", color=discord.Color.dark_grey()
                    ))

            # Momentum damage scaling
            momentum_mod = 1.0 + (attacker.momentum * 0.05)
            damage = int(damage * momentum_mod)

            # OVR advantage
            ovr_diff = attacker.card.get("ovr", 70) - defender.card.get("ovr", 70)
            ovr_modifier = max(min(ovr_diff * 0.0075, 0.20), -0.20)
            damage = int(damage * (1 + ovr_modifier))

            if reflected > 0:
                attacker.health -= reflected
            defender.health -= damage

            # Momentum gain
            move_momentum_gain = move_data.get("momentum_gain", 0)
            total_momentum_gain = int(move_momentum_gain or 0) + (damage // 100)
            attacker.adjust_momentum(total_momentum_gain)

            if attacker == fighter1:
                d1, crit1, weapon1, stam1_loss, reflect1, finisher1 = damage, crit, weapon_used, actual_stamina_cost, reflected, is_finisher
                m1 = move_data
            else:
                d2, crit2, weapon2, stam2_loss, reflect2, finisher2 = damage, crit, weapon_used, actual_stamina_cost, reflected, is_finisher
                m2 = move_data

            if isinstance(selected_move_idx, int) and selected_move_idx >= 0:
                attacker.used_moves.append(selected_move_idx)
                if len(attacker.used_moves) > 2:
                    attacker.used_moves.pop(0)

        # --- End-of-round recovery and momentum decay ---
        rec1 = fighter1.recover_stamina()
        rec2 = fighter2.recover_stamina()

        if fighter1.health < fighter2.health and fighter1.momentum > 0:
            fighter1.adjust_momentum(-1)
        if fighter2.health < fighter1.health and fighter2.momentum > 0:
            fighter2.adjust_momentum(-1)

        if crit1 or finisher1: fighter1.build_crowd_excitement(15)
        if crit2 or finisher2: fighter2.build_crowd_excitement(15)

        # Crowd reaction
        if random.random() < 0.1:
            if fighter1.momentum > fighter2.momentum:
                fighter1.adjust_momentum(1)
                await self._send_channel_message(embed=discord.Embed(
                    description=f"📣 The crowd erupts for **{fighter1.name}**!", color=discord.Color.gold()
                ))
            elif fighter2.momentum > fighter1.momentum:
                fighter2.adjust_momentum(1)
                await self._send_channel_message(embed=discord.Embed(
                    description=f"📣 The crowd is on their feet for **{fighter2.name}**!", color=discord.Color.gold()
                ))

        self.match.update_crowd_level(15 if finisher1 or finisher2 else (5 if crit1 or crit2 else 2))

        # --- Elimination check ---
        for team in self.teams:
            af = team.active_fighter()
            if af and af.health <= 0:
                await self._send_channel_message(embed=discord.Embed(
                    title="💀 ELIMINATION!",
                    description=f"**{af.name}** has been eliminated from the match!",
                    color=discord.Color.dark_red(),
                ))

        # --- Result embed ---
        try:
            await self._send_channel_message(embed=self._result_embed(
                round_num, fighter1, fighter2, d1, d2, m1, m2, crit1, crit2, weapon1, weapon2,
                booster_messages, chain_m1, chain_d1, chain_crit1, chain_m2, chain_d2, chain_crit2,
                reflect1, reflect2, stam1_loss, stam2_loss, rec1, rec2, finisher1, finisher2
            ))
        except Exception as e:
            logger.error(f"Error sending result embed: {e}")

        # --- Status embed ---
        await self._send_round_end(round_num, booster_messages)

    async def _send_round_end(self, round_num, booster_messages=None):
        """Send the status embed at the end of a round."""
        try:
            any_ko = any(
                (af := team.active_fighter()) is not None and af.health <= 0
                for team in self.teams
            )
            title = "`🔔 FINAL STATUS`" if self.match.is_over() else f"`🔔 ROUND {round_num} STATUS`"
            await self._send_channel_message(embed=self._status_embed(round_num, title=title))
        except Exception:
            pass

    # ──────────────────── Simplified finisher ────────────────────
    async def _resolve_finisher(self, attacker: Fighter, defender: Fighter) -> bool:
        """Auto-resolve finisher without pin mini-game. Returns True if match-ending."""
        finisher_moves = attacker.card.get("moves", [])
        if len(finisher_moves) < 5:
            return False
        finisher_move = finisher_moves[4]

        f_damage, f_crit, _, _, _ = attacker.attack(
            4, finisher_move, defender, self.match.environment, is_guarded=False
        )
        
        # Momentum + OVR scaling
        momentum_mod = 1.0 + (attacker.momentum * 0.05)
        f_damage = int(f_damage * momentum_mod)
        ovr_diff = attacker.card.get("ovr", 70) - defender.card.get("ovr", 70)
        ovr_mod = max(min(ovr_diff * 0.0075, 0.20), -0.20)
        f_damage = int(f_damage * (1 + ovr_mod))

        defender.health -= f_damage

        # Commentary
        action_desc = self.commentary.get_move_commentary(attacker, defender, finisher_move, f_damage, f_crit, "win")
        await self._send_channel_message(embed=discord.Embed(
            description=f"💥 {action_desc}", color=discord.Color.dark_red()
        ))

        # Simplified pin resolve: stat check
        attacker_power = attacker.stamina + (attacker.momentum * 20) + random.randint(0, 50)
        defender_power = max(0, defender.health) + defender.stamina + random.randint(0, 30)

        if attacker_power > defender_power or defender.health <= 0:
            defender.health = 0
            await self._send_channel_message(embed=discord.Embed(
                title="🚨 PIN SUCCESSFUL! 🚨",
                description=f"**1... 2... 3! IT'S OVER!** {attacker.name} pins {defender.name} with the **{finisher_move['name']}**!",
                color=discord.Color.from_rgb(220, 20, 60),
            ))
            return True
        else:
            penalty = int(defender.health * 0.10)
            defender.health = max(1, defender.health - penalty)
            attacker.momentum = 1
            defender.momentum = 1
            await self._send_channel_message(embed=discord.Embed(
                title="💥 KICK OUT!",
                description=f"**{defender.name}** kicks out at 2! The match continues! (-{penalty} HP)",
                color=discord.Color.orange(),
            ))
            return False

    # ──────────────────── Embed builders ────────────────────
    def _status_embed(self, round_num, title=None):
        embed_title = title if title else f"`🔔 ROUND {round_num} STATUS`"
        e = discord.Embed(title=embed_title, color=discord.Color.brand_green())

        for i, team in enumerate(self.teams):
            team_label = "🔵" if i == 0 else "🔴"
            active = team.active_fighter()
            team_text = ""
            for fighter in team.fighters:
                # Active indicator
                if fighter == active and fighter.health > 0:
                    indicator = "▶️"
                elif fighter.health > 0:
                    indicator = "🟢"
                else:
                    indicator = "💀"

                hp_bar = create_progress_bar(max(0, fighter.health), fighter.max_health, length=8, filled_emoji="🟩", empty_emoji="⬛")
                stm_bar = create_progress_bar(fighter.stamina, 100, length=6, filled_emoji="⚡", empty_emoji="⚫")
                mom_bar = "🔥" * fighter.momentum + "⚪" * (5 - fighter.momentum)

                team_text += (
                    f"{indicator} **{fighter.name}**\n"
                    f"HP: `{hp_bar} {max(0, fighter.health)}/{fighter.max_health}`\n"
                    f"STM: `{stm_bar} {fighter.stamina}/100` | MOM: `{mom_bar}`\n"
                )

            e.add_field(name=f"`{team_label} Team {i + 1}`", value=team_text, inline=True)

        # Strategy footer
        strategies = []
        for team in self.teams:
            for f in team.fighters:
                if f.match_strategy:
                    strategies.append(f"{f.name}: {f.match_strategy}")
        if strategies:
            e.set_footer(text=" | ".join(strategies))

        return e

    def _result_embed(self, r, f1, f2, d1, d2, m1, m2, crit1, crit2, weapon1, weapon2,
                      booster_messages, chain_m1, chain_d1, chain_crit1, chain_m2, chain_d2, chain_crit2,
                      reflect1, reflect2, stam1_loss, stam2_loss, rec1, rec2, finisher1, finisher2):
        e = discord.Embed(title=f"`🥊 ROUND {r} RESULTS`", color=discord.Color.blue())

        # Determine lockup results for commentary
        p1_lockup = "loss"
        p2_lockup = "loss"
        if f1.current_approach and f2.current_approach:
            p1_lockup = "win" if LOCKUP_RULES.get(f1.current_approach) == f2.current_approach else "loss"
            p2_lockup = "win" if LOCKUP_RULES.get(f2.current_approach) == f1.current_approach else "loss"
            if f1.current_approach == f2.current_approach:
                p1_lockup = "collision"
                p2_lockup = "collision"

        if f1.current_approach == "Rest/Counter" and p1_lockup == "win":
            p1_lockup = "counter"
        if f2.current_approach == "Rest/Counter" and p2_lockup == "win":
            p2_lockup = "counter"

        s1 = self.commentary.get_move_commentary(f1, f2, m1, d1, crit1, p1_lockup)
        s2 = self.commentary.get_move_commentary(f2, f1, m2, d2, crit2, p2_lockup)

        action_text = ""

        prefix1 = "💥" if crit1 else "👊"
        if finisher1: prefix1 = "☠️"
        action_text += f"{prefix1} **{f1.name}**: {s1}\n"
        if chain_m1:
            chain_s1 = self.commentary.get_move_commentary(f1, f2, chain_m1, chain_d1, chain_crit1, "win", is_chain=True)
            action_text += f"  ↪️ **CHAIN!** {chain_s1}\n"
        action_text += "\n"

        prefix2 = "💥" if crit2 else "👊"
        if finisher2: prefix2 = "☠️"
        action_text += f"{prefix2} **{f2.name}**: {s2}\n"
        if chain_m2:
            chain_s2 = self.commentary.get_move_commentary(f2, f1, chain_m2, chain_d2, chain_crit2, "win", is_chain=True)
            action_text += f"  ↪️ **CHAIN!** {chain_s2}\n"

        e.description = action_text

        equipment_lines = []
        if weapon1:
            equipment_lines.append(f"⚔️ **{f1.name}** used {f1.weapon['name']}!")
        if weapon2:
            equipment_lines.append(f"⚔️ **{f2.name}** used {f2.weapon['name']}!")
        if booster_messages:
            for bm in booster_messages:
                equipment_lines.append("🧪 " + bm.replace("**", ""))
        if equipment_lines:
            e.add_field(name="⚙️ **Equipment & Boosters**", value="\n".join(equipment_lines), inline=False)

        footer = (
            f"{f1.name}: -{stam1_loss}/+{rec1} STM ({f1.stamina}) | "
            f"{f2.name}: -{stam2_loss}/+{rec2} STM ({f2.stamina})"
        )
        e.set_footer(text=footer)
        return e


async def validate_team_cards(cards: List[dict]) -> Tuple[bool, str]:
    """Validate that all cards in a team are eligible for battle."""
    for card in cards:
        moves_count = sum(1 for move in card.get("moves", []) if move is not None)
        if moves_count < 5:
            return False, f"**{card.get('player_name', 'Unknown')}** needs all 5 moves trained to battle!"
    return True, ""