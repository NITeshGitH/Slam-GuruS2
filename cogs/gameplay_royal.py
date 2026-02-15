import discord
import asyncio
import random
import logging
from typing import Optional, List, Tuple, Dict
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

# --- Random events ---
ROYAL_EVENTS = [
    {"name": "🔥 DOUBLE DAMAGE!", "effect": "double_damage", "description": "All attacks this round deal double damage!"},
    {"name": "💨 STAMINA DRAIN!", "effect": "stamina_drain", "description": "Everyone loses 15 stamina from exhaustion!"},
    {"name": "📣 CROWD FAVORITE!", "effect": "crowd_boost", "description": "The fighter with the highest momentum gets +2 momentum!"},
    {"name": "🪑 WEAPONS EVERYWHERE!", "effect": "weapon_boost", "description": "All weapons deal 50% more damage this round!"},
    {"name": "🌩️ LIGHTS OUT!", "effect": "chaos", "description": "Random damage is applied to a random fighter!"},
]


class BattleRoyalHandler:
    def __init__(self, bot, interaction, teams_data, match_type, participants: Optional[set] = None):
        self.bot = bot
        self.ctx = interaction
        self.match_type = match_type
        self.commentary = CommentaryEngine()
        self.participants = participants or set()
        self.all_participants: List = []

        # --- Result attributes (read by gameplay.py) ---
        self.inactivity_outcome = False
        self.inactivity_reason: Optional[str] = None
        self.inactive_players: List[int] = []
        self.forced_winner = None
        self.winner_user = None
        self.winner_fighter: Optional[Fighter] = None
        self.placements: List[Fighter] = []  # Reverse order (last eliminated first)

        # --- Build fighters ---
        self.fighters: List[Fighter] = []
        for user, card in teams_data:
            self.all_participants.append(user)
            fighter = Fighter(user, card)
            self.fighters.append(fighter)

        # Wrap in teams of 1 for Match compatibility
        solo_teams = [Team([f]) for f in self.fighters]
        self.match = Match(solo_teams, self.match_type)

    # ──────────────────── Messaging helpers ────────────────────
    async def _send(self, content=None, embed=None, view=None):
        try:
            return await self.ctx.channel.send(content=content, embed=embed, view=view)
        except Exception as e:
            logger.error(f"Failed to send channel message: {e}")

    # ──────────────────── DM accessibility ────────────────────
    async def _check_dm_accessibility(self) -> bool:
        async def check(user):
            try:
                await user.send(
                    embed=discord.Embed(description="Checking connection for Battle Royal...", color=discord.Color.green()),
                    delete_after=1.0,
                )
                return True
            except discord.Forbidden:
                return False
            except Exception:
                return True

        results = await asyncio.gather(*[check(u) for u in self.all_participants])
        for user, ok in zip(self.all_participants, results):
            if not ok:
                await self._send(
                    content=f"🚫 **Battle Canceled:** Cannot send DMs to {user.mention}."
                )
                return False
        return True

    # ──────────────────── Strategy selection ────────────────────
    async def _setup_strategies(self):
        async def get_strategy(user):
            view = StrategySelectView(user.id)
            try:
                msg = await user.send("Choose your secret match strategy for the Battle Royal:", view=view)
                view.message = msg
                await view.wait()
                return view.strategy
            except discord.Forbidden:
                return random.choice(["Chain Wrestler", "Aggressor", "Daredevil", "Powerhouse"])

        strategies = await asyncio.gather(*[get_strategy(u) for u in self.all_participants])
        for fighter, strategy in zip(self.fighters, strategies):
            fighter.match_strategy = strategy

        await self._send(embed=discord.Embed(
            title="`🤫 Strategies Locked In`",
            description="All fighters have secretly chosen their game plan!",
            color=discord.Color.purple(),
        ))

    # ──────────────────── Main run loop ────────────────────
    async def run(self):
        if not await self._check_dm_accessibility():
            self.inactivity_outcome = True
            self.inactivity_reason = "Battle Royal canceled due to DM settings."
            return

        await self._setup_strategies()
        if self.inactivity_outcome:
            return

        await self._send_battle_start()

        # Environment effects
        for f in self.fighters:
            self.match.apply_environment_effects(f)

        # Initial status
        await self._send(embed=self._status_embed(1, title="`🔔 INITIAL STATUS`"))

        round_num = 1
        while self._alive_count() > 1:
            if self.inactivity_outcome:
                break
            await self._battle_round(round_num)
            round_num += 1
            self.match.rounds = round_num - 1

        # Determine winner
        if not self.inactivity_outcome:
            alive = [f for f in self.fighters if f.health > 0]
            if alive:
                self.winner_fighter = alive[0]
                self.winner_user = alive[0].user
                await self._send(embed=self._grand_winner_embed(alive[0]))

        await self._send_battle_end_dms()

    def _alive_count(self):
        return sum(1 for f in self.fighters if f.health > 0)

    def _alive_fighters(self):
        return [f for f in self.fighters if f.health > 0]

    # ──────────────────── Battle start ────────────────────
    async def _send_battle_start(self):
        embed = discord.Embed(
            title="`👑 BATTLE ROYAL! 👑`",
            description="**4 enter. 1 survives.** Last wrestler standing wins!",
            color=discord.Color.dark_gold(),
        )

        for i, fighter in enumerate(self.fighters):
            style = fighter.card.get("style", "Unknown")
            style_e = STYLE_EMOJIS.get(style, "")
            card_type = fighter.card.get("card_type", "Base")
            type_e = TYPE_EMOJIS.get(card_type, "🅑")
            embed.add_field(
                name=f"#{i + 1} {fighter.name}",
                value=(
                    f"*({fighter.user.display_name})*\n"
                    f"> Style: {style} {style_e} | Type: {type_e}\n"
                    f"> OVR: {fighter.card.get('ovr', 70)} | SPD: {fighter.card.get('spd', 50)}\n"
                    f"> Weapon: {fighter.weapon['name']} {fighter.weapon['emoji']}\n"
                    f"> Booster: {fighter.booster['name']} {fighter.booster['emoji']}"
                ),
                inline=True,
            )

        env = self.match.environment
        embed.add_field(
            name="🏟️ Arena",
            value=f"{env['name']} {env['emoji']}\n*{env['effect'].replace('_', ' ').title()} Effect Active*",
            inline=False,
        )
        await self._send(embed=embed)

    # ──────────────────── Battle end DMs ────────────────────
    async def _send_battle_end_dms(self):
        names = ", ".join([f"`{f.name}`" for f in self.fighters])
        end_msg = (
            f"**👑 Battle Royal End! 👑**\n\n"
            f"The free-for-all between {names} has ended.\n"
            f"Check the results in the {self.ctx.channel.mention} channel!"
        )
        for user in self.all_participants:
            try:
                await user.send(end_msg)
            except discord.Forbidden:
                logger.warning(f"Could not DM {user.name} ({user.id}) for battle end.")

    # ──────────────────── Single round ────────────────────
    async def _battle_round(self, round_num):
        alive = self._alive_fighters()
        if len(alive) < 2:
            return

        # --- Random event (10% chance) ---
        active_event = None
        if random.random() < 0.10:
            active_event = random.choice(ROYAL_EVENTS)
            await self._send(embed=discord.Embed(
                title=f"⚡ {active_event['name']}",
                description=active_event["description"],
                color=discord.Color.from_rgb(255, 100, 0),
            ))
            # Apply pre-round effects
            if active_event["effect"] == "stamina_drain":
                for f in alive:
                    f.stamina = max(0, f.stamina - 15)
            elif active_event["effect"] == "crowd_boost":
                best = max(alive, key=lambda f: f.momentum)
                best.adjust_momentum(2)
                await self._send(embed=discord.Embed(
                    description=f"📣 The crowd rallies behind **{best.name}**! (+2 Momentum)", color=discord.Color.gold()
                ))
            elif active_event["effect"] == "chaos":
                victim = random.choice(alive)
                chaos_dmg = random.randint(50, 150)
                victim.health -= chaos_dmg
                await self._send(embed=discord.Embed(
                    description=f"🌩️ A lighting rig falls on **{victim.name}**! (-{chaos_dmg} HP)", color=discord.Color.dark_grey()
                ))

        # --- Final Showdown announcement ---
        if len(alive) == 2:
            await self._send(embed=discord.Embed(
                title="🔥 FINAL SHOWDOWN! 🔥",
                description=f"Only **{alive[0].name}** and **{alive[1].name}** remain!\n*The crowd is on their feet!*",
                color=discord.Color.from_rgb(220, 20, 60),
            ))

        # --- Boosters in rounds 2-3 ---
        booster_messages = []
        if round_num in (2, 3):
            for f in alive:
                if not f.booster_used:
                    msg, ok = f.use_booster()
                    if ok:
                        booster_messages.append(msg)

        # --- Random pairing for lockups ---
        random.shuffle(alive)
        pairs = []
        for i in range(0, len(alive) - 1, 2):
            pairs.append((alive[i], alive[i + 1]))
        # If odd number alive, last fighter gets a bye (no pairing)
        unpaired = alive[-1] if len(alive) % 2 != 0 else None

        # --- Send move selection DMs concurrently ---
        views: Dict[Fighter, MoveSelectView] = {}
        async def send_move_dm(fighter, rn):
            view = MoveSelectView(fighter, fighter.user.id, can_tag=False)
            views[fighter] = view
            try:
                embed = discord.Embed(
                    title=f"`⚔️ BATTLE ROYAL: ROUND {rn}`",
                    description=f"*{self._alive_count()} fighters remain. Choose wisely.*",
                    color=discord.Color.from_rgb(255, 215, 0),
                )
                embed.add_field(name="🔥 Strike", value="> **Beats Grapple**", inline=True)
                embed.add_field(name="🤼 Grapple", value="> **Beats Rest**", inline=True)
                embed.add_field(name="💤 Rest/Counter", value="> **Beats Strike**", inline=True)
                embed.add_field(name="🗣️ Taunt", value="**Risk/Reward:** Momentum or punishment.", inline=False)
                embed.set_footer(text=f"⏳ {int(INITIAL_MOVE_TIMEOUT)}s Time Limit | ⚠️ Inactivity Penalty: -25% HP")

                msg = await fighter.user.send(embed=embed, view=view)
                view.message = msg
                await view.wait()
            except discord.Forbidden:
                logger.warning(f"Cannot DM {fighter.user.display_name}, treating as AFK.")
                view.selected_move_index = -1

        await asyncio.gather(*[send_move_dm(f, round_num) for f in alive])

        # --- AFK handling ---
        for f in alive:
            view = views.get(f)
            if view and view.timed_out:
                f.afk_counter += 1
                if f.afk_counter >= 2:
                    f.health = 0
                    await GameplayDatabaseService.apply_inactivity_penalty(str(f.user.id), INACTIVITY_PENALTY)
                    self.placements.insert(0, f)
                    await self._send(embed=discord.Embed(
                        description=f"⏳ **{f.name}** forfeited due to inactivity and is ELIMINATED!", color=discord.Color.red()
                    ))
                else:
                    penalty = int(f.max_health * 0.25)
                    f.health -= penalty
                    f.penalize_for_inactivity()
                    await self._send(embed=discord.Embed(
                        description=f"⚠️ **{f.user.mention}** ran out of time! **-{penalty} HP Penalty**!", color=discord.Color.red()
                    ))
            elif view:
                f.afk_counter = 0

        # Refresh alive list after forfeits
        alive = self._alive_fighters()
        if len(alive) < 2:
            return

        # --- Extract selections ---
        for f in alive:
            view = views.get(f)
            if view:
                f.current_approach = getattr(view, "selected_approach", None)
                f.is_taunting = f.current_approach == "Taunt"
                f.selected_finisher = getattr(view, "selected_finisher", False)
                f.selected_move_index = getattr(view, "selected_move_index", -1)

        # --- Process pairs for lockups ---
        round_results = []
        for f1, f2 in pairs:
            if f1.health <= 0 or f2.health <= 0:
                continue
            result = await self._resolve_pair(round_num, f1, f2, active_event, booster_messages)
            round_results.append(result)

        # If unpaired fighter, they attack a random alive fighter
        if unpaired and unpaired.health > 0:
            alive_targets = [f for f in self._alive_fighters() if f != unpaired]
            if alive_targets:
                target = random.choice(alive_targets)
                await self._send(embed=discord.Embed(
                    description=f"**{unpaired.name}** catches **{target.name}** off guard!", color=discord.Color.teal()
                ))
                result = await self._resolve_pair(round_num, unpaired, target, active_event, booster_messages)
                round_results.append(result)

        # --- Elimination check ---
        newly_eliminated = []
        for f in self.fighters:
            if f.health <= 0 and f not in self.placements:
                self.placements.insert(0, f)
                newly_eliminated.append(f)

        for f in newly_eliminated:
            position = self._alive_count() + len([p for p in self.placements if p != f]) + 1
            embed = discord.Embed(
                title="💀 ELIMINATION!",
                description=f"**{f.name}** ({f.user.display_name}) has been eliminated from the Battle Royal!",
                color=discord.Color.dark_red(),
            )
            embed.add_field(name="Eliminated by", value="Combat", inline=True)
            embed.add_field(name="Fighters Remaining", value=str(self._alive_count()), inline=True)
            await self._send(embed=embed)

        # --- Round status ---
        if self._alive_count() > 1:
            await self._send(embed=self._status_embed(round_num))

    # ──────────────────── Pair resolution ────────────────────
    async def _resolve_pair(self, round_num, f1: Fighter, f2: Fighter, event=None, booster_msgs=None):
        """Resolve a lockup between two fighters, then attacks, then chain moves."""
        p1_approach = f1.current_approach
        p2_approach = f2.current_approach

        lockup_winner: Optional[Fighter] = None
        lockup_loser: Optional[Fighter] = None
        is_collision = False

        if not p1_approach or not p2_approach:
            pass  # No lockup
        elif p1_approach == p2_approach:
            is_collision = True
            await self._send(embed=discord.Embed(
                description=f"💫 **Collision!** {f1.name} and {f2.name} both chose {p1_approach}!", color=discord.Color.light_grey()
            ))
        elif LOCKUP_RULES.get(p1_approach) == p2_approach:
            lockup_winner, lockup_loser = f1, f2
            await self._send(embed=discord.Embed(
                description=f"🔒 **{f1.name}'s {p1_approach}** beats **{f2.name}'s {p2_approach}**!", color=discord.Color.blue()
            ))
        elif LOCKUP_RULES.get(p2_approach) == p1_approach:
            lockup_winner, lockup_loser = f2, f1
            await self._send(embed=discord.Embed(
                description=f"🔒 **{f2.name}'s {p2_approach}** beats **{f1.name}'s {p1_approach}**!", color=discord.Color.blue()
            ))

        # --- Lockup winner benefits ---
        if lockup_winner and lockup_loser:
            lockup_winner.adjust_momentum(1)

            # Style advantage bonus
            w_style = lockup_winner.card.get("style")
            l_style = lockup_loser.card.get("style")
            if w_style and STYLE_ADVANTAGE.get(w_style) == l_style:
                lockup_winner.adjust_momentum(1)
                await self._send(embed=discord.Embed(
                    description=f"✨ **{lockup_winner.name}** gains extra momentum — **Style Advantage!**", color=discord.Color.gold()
                ))

            # Rest/Counter special
            powerhouse = STRATEGIES.get("Powerhouse", {})
            if lockup_winner.current_approach == "Rest/Counter":
                lockup_winner.recover_stamina()
                lockup_winner.adjust_momentum(1)
                if lockup_loser.current_approach == "Strike":
                    await self._send(embed=discord.Embed(
                        description=f"💤 **{lockup_winner.name}** dodges and recovers!", color=discord.Color.green()
                    ))
                elif lockup_loser.current_approach == "Grapple":
                    counter_dmg = random.randint(50, 100)
                    if lockup_loser.match_strategy == "Powerhouse" and powerhouse.get("counter_damage_reduction"):
                        counter_dmg = int(counter_dmg * (1 - powerhouse.get("counter_damage_reduction", 0)))
                    lockup_loser.health -= counter_dmg
                    lockup_loser.adjust_momentum(-1)
                    await self._send(embed=discord.Embed(
                        description=f"🔄 **{lockup_winner.name}** counters for {counter_dmg} damage!", color=discord.Color.blue()
                    ))

            # --- Chain move opportunity ---
            winner_spd = lockup_winner.card.get("spd", 0)
            loser_spd = lockup_loser.card.get("spd", 0)
            chain_chance = get_chain_probability(winner_spd, loser_spd)

            if random.random() < chain_chance:
                await self._send(embed=discord.Embed(
                    description=f"⚡ **{lockup_winner.name}** chains a follow-up move!", color=discord.Color.blue()
                ))

                chain_view = ChainMoveSelectView(lockup_winner, lockup_winner.user.id)
                try:
                    chain_msg = await lockup_winner.user.send(
                        embed=discord.Embed(title="⚡ Chain Opportunity!", description="Quick! Choose a follow-up move!", color=discord.Color.blue()),
                        view=chain_view,
                    )
                    chain_view.message = chain_msg
                    await chain_view.wait()
                except discord.Forbidden:
                    chain_view.selected_move_index = -1

                if chain_view.selected_move_index != -1:
                    c_idx = chain_view.selected_move_index
                    c_move = lockup_winner.card.get("moves", [])[c_idx]
                    c_damage, c_crit, _, _, _ = lockup_winner.attack(
                        c_idx, c_move, lockup_loser, self.match.environment, is_guarded=False, damage_scale=0.6
                    )
                    # Scaling
                    c_damage = int(c_damage * (1.0 + lockup_winner.momentum * 0.05))
                    ovr_diff = lockup_winner.card.get("ovr", 70) - lockup_loser.card.get("ovr", 70)
                    c_damage = int(c_damage * (1 + max(min(ovr_diff * 0.0075, 0.20), -0.20)))

                    if event and event["effect"] == "double_damage":
                        c_damage *= 2

                    lockup_loser.health -= c_damage
                    lockup_winner.adjust_momentum(1)

                    chain_s = self.commentary.get_move_commentary(lockup_winner, lockup_loser, c_move, c_damage, c_crit, "win", is_chain=True)
                    await self._send(embed=discord.Embed(
                        description=f"⛓️ **CHAIN!** {chain_s}", color=discord.Color.blue()
                    ))

                    chain_strat = STRATEGIES.get("Chain Wrestler", {})
                    if lockup_winner.match_strategy == "Chain Wrestler" and chain_strat.get("chain_momentum_bonus"):
                        lockup_winner.adjust_momentum(chain_strat.get("chain_momentum_bonus", 0))

        # --- Simplified finisher check ---
        for attacker, defender in [(f1, f2), (f2, f1)]:
            if attacker.momentum >= 5 and getattr(attacker, "selected_finisher", False) and attacker.health > 0 and defender.health > 0:
                result = await self._resolve_finisher(attacker, defender)
                if result:
                    return  # Defender eliminated

        # --- Execute main attacks (random target already assigned via pairing) ---
        for attacker, defender in [(f1, f2), (f2, f1)]:
            if attacker.health <= 0 or defender.health <= 0:
                continue

            move_idx = attacker.selected_move_index
            if move_idx == -1 and attacker.current_approach != "Taunt":
                continue

            moves_list = attacker.card.get("moves", [])

            # Taunt handling
            if attacker.current_approach == "Taunt":
                if defender.momentum > attacker.momentum:
                    attacker.health -= 50
                    attacker.adjust_momentum(-1)
                    await self._send(embed=discord.Embed(
                        description=f"😲 **{attacker.name}** taunts but gets caught! **CRITICAL MISTAKE!**", color=discord.Color.red()
                    ))
                else:
                    attacker.adjust_momentum(1)
                    attacker.stamina = min(100, attacker.stamina + 10)
                    await self._send(embed=discord.Embed(
                        description=f"🗣️ **{attacker.name}** plays to the crowd! (+1 Momentum)", color=discord.Color.gold()
                    ))
                continue

            move_data = moves_list[move_idx] if isinstance(move_idx, int) and 0 <= move_idx < len(moves_list) else {"name": "Inactive"}

            # Stamina cost
            base_stam = random.randint(8, 15)
            if isinstance(move_idx, int) and move_idx == 4:
                base_stam += random.randint(5, 10)
            stam_cost = base_stam

            if attacker.match_strategy:
                strat = STRATEGIES.get(attacker.match_strategy, {})
                if attacker.match_strategy == "Aggressor":
                    stam_cost = max(1, stam_cost - strat.get("stamina_cost_reduction", 0))
                elif attacker.match_strategy == "Daredevil" and is_high_risk_move(move_data.get("name", "")):
                    stam_cost += strat.get("stamina_penalty", 0)
                    attacker.adjust_momentum(strat.get("high_risk_momentum", 0))

            attacker.stamina = max(0, attacker.stamina - stam_cost)

            damage, crit, weapon_used, reflected, is_finisher = attacker.attack(
                move_idx if isinstance(move_idx, int) else -1, move_data, defender, self.match.environment,
                is_guarded=(defender.current_approach == "Rest/Counter")
            )

            # Damage scaling
            damage = int(damage * (1.0 + attacker.momentum * 0.05))
            ovr_diff = attacker.card.get("ovr", 70) - defender.card.get("ovr", 70)
            damage = int(damage * (1 + max(min(ovr_diff * 0.0075, 0.20), -0.20)))

            # Event: double damage
            if event and event["effect"] == "double_damage":
                damage *= 2

            # Event: weapon boost
            if event and event["effect"] == "weapon_boost" and weapon_used:
                damage = int(damage * 1.5)

            if reflected > 0:
                attacker.health -= reflected
            defender.health -= damage

            # Momentum gain
            attacker.adjust_momentum(damage // 100)
            attacker.recover_stamina()

            # Commentary
            lockup_res = "loss"
            if lockup_winner == attacker:
                lockup_res = "win"
            elif is_collision:
                lockup_res = "collision"
            if attacker.current_approach == "Rest/Counter" and lockup_res == "win":
                lockup_res = "counter"

            commentary = self.commentary.get_move_commentary(attacker, defender, move_data, damage, crit, lockup_res)
            prefix = "💥" if crit else "👊"
            if is_finisher: prefix = "☠️"

            result_embed = discord.Embed(
                description=f"{prefix} **{attacker.name}** → **{defender.name}**: {commentary}", color=discord.Color.blue()
            )
            if weapon_used:
                result_embed.set_footer(text=f"⚔️ Used {attacker.weapon['name']}!")
            await self._send(embed=result_embed)

        # --- End-of-round housekeeping ---
        for f in self._alive_fighters():
            f.recover_stamina()

        self.match.update_crowd_level(5)

    # ──────────────────── Simplified finisher ────────────────────
    async def _resolve_finisher(self, attacker: Fighter, defender: Fighter) -> bool:
        finisher_moves = attacker.card.get("moves", [])
        if len(finisher_moves) < 5:
            return False
        finisher_move = finisher_moves[4]

        f_damage, f_crit, _, _, _ = attacker.attack(
            4, finisher_move, defender, self.match.environment, is_guarded=False
        )

        f_damage = int(f_damage * (1.0 + attacker.momentum * 0.05))
        ovr_diff = attacker.card.get("ovr", 70) - defender.card.get("ovr", 70)
        f_damage = int(f_damage * (1 + max(min(ovr_diff * 0.0075, 0.20), -0.20)))

        defender.health -= f_damage

        action_desc = self.commentary.get_move_commentary(attacker, defender, finisher_move, f_damage, f_crit, "win")
        await self._send(embed=discord.Embed(
            description=f"💥 {action_desc}", color=discord.Color.dark_red()
        ))

        # Stat check
        attacker_power = attacker.stamina + (attacker.momentum * 20) + random.randint(0, 50)
        defender_power = max(0, defender.health) + defender.stamina + random.randint(0, 30)

        if attacker_power > defender_power or defender.health <= 0:
            defender.health = 0
            await self._send(embed=discord.Embed(
                title="🚨 PIN SUCCESSFUL! 🚨",
                description=f"**1... 2... 3!** {attacker.name} pins {defender.name} with the **{finisher_move['name']}**!",
                color=discord.Color.from_rgb(220, 20, 60),
            ))
            return True
        else:
            penalty = int(defender.health * 0.10)
            defender.health = max(1, defender.health - penalty)
            attacker.momentum = 1
            defender.momentum = 1
            await self._send(embed=discord.Embed(
                title="💥 KICK OUT!",
                description=f"**{defender.name}** kicks out at 2! (-{penalty} HP)",
                color=discord.Color.orange(),
            ))
            return False

    # ──────────────────── Embed builders ────────────────────
    def _status_embed(self, round_num, title=None):
        embed_title = title if title else f"`🔔 ROUND {round_num} STATUS`"
        e = discord.Embed(title=embed_title, color=discord.Color.brand_green())

        for fighter in self.fighters:
            if fighter.health > 0:
                indicator = "🟢"
            else:
                indicator = "💀"

            hp_bar = create_progress_bar(max(0, fighter.health), fighter.max_health, length=8, filled_emoji="🟩", empty_emoji="⬛")
            stm_bar = create_progress_bar(fighter.stamina, 100, length=6, filled_emoji="⚡", empty_emoji="⚫")
            mom_bar = "🔥" * fighter.momentum + "⚪" * (5 - fighter.momentum)

            value = (
                f"HP: `{hp_bar} {max(0, fighter.health)}/{fighter.max_health}`\n"
                f"STM: `{stm_bar} {fighter.stamina}/100`\n"
                f"MOM: `{mom_bar}`"
            )

            e.add_field(name=f"{indicator} **{fighter.name}**", value=value, inline=True)

        e.set_footer(text=f"Fighters Remaining: {self._alive_count()}")
        return e

    def _grand_winner_embed(self, winner: Fighter):
        e = discord.Embed(
            title="👑 BATTLE ROYAL CHAMPION! 👑",
            description=(
                f"🎊 **{winner.name}** ({winner.user.mention}) is the LAST WRESTLER STANDING!\n\n"
                f"*An incredible display of endurance, strategy, and raw power!*"
            ),
            color=discord.Color.gold(),
        )
        e.add_field(
            name="📊 Final Stats",
            value=(
                f"**HP:** {max(0, winner.health)}/{winner.max_health}\n"
                f"**Stamina:** {winner.stamina}/100\n"
                f"**Momentum:** {'🔥' * winner.momentum}\n"
                f"**Strategy:** {winner.match_strategy}"
            ),
            inline=False,
        )
        return e