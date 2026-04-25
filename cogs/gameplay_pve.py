import random
from .gameplay_utils import Fighter, CommentaryEngine, STYLE_ADVANTAGE, LOCKUP_RULES, ENVIRONMENTS, create_progress_bar
from ai_decision_making import SmartPVEAI
import logging

MAX_PVE_ROUNDS = 25

logger = logging.getLogger(__name__)

class RingBattleHandler:
    def __init__(self, bot, interaction, user1, card1, ai_opponent_card, ai_opponent_name):
        self.bot = bot
        self.ctx = interaction
        self.commentary = CommentaryEngine()

        class AIUser:
            def __init__(self, name):
                self.id = 0
                self.mention = f"**{name}**"
                self.display_name = name

        ai_user = AIUser(ai_opponent_name)

        self.fighter1 = Fighter(user1, card1)
        self.fighter2 = Fighter(ai_user, ai_opponent_card)
        self.environment = random.choice(ENVIRONMENTS)

        # Apply environment effects once at start
        for f in (self.fighter1, self.fighter2):
            if self.environment["effect"] == "damage_boost":
                f.damage_boost *= self.environment["multiplier"]
            elif self.environment["effect"] == "critical_chance":
                f.critical_chance *= self.environment["multiplier"]

        self.player_ai_controller = SmartPVEAI(self.fighter1)
        self.ai_controller = SmartPVEAI(self.fighter2)

    async def run_simulation(self):
        round_logs = []
        round_num = 1

        round_logs.append(self._get_status_text(0))

        while (self.fighter1.health > 0 and self.fighter2.health > 0
               and not self._check_for_winner()
               and round_num <= MAX_PVE_ROUNDS):
            round_result = await self.simulate_round(round_num)
            round_logs.extend(round_result)
            round_num += 1

        if round_num > MAX_PVE_ROUNDS and not self._check_for_winner():
            round_logs.append(f"⏰ **TIME LIMIT ({MAX_PVE_ROUNDS} rounds)** — decided by HP!")

        winner = self._get_winner()
        if not winner:
            winner = self.fighter1 if self.fighter1.health > self.fighter2.health else self.fighter2
        round_logs.append(f"🏆 **WINNER: {winner.name}**")
        return round_logs

    async def simulate_round(self, round_num):
        round_logs = []

        # Boosters activate in rounds 2-3
        if round_num in (2, 3):
            for f in (self.fighter1, self.fighter2):
                if not f.booster_used:
                    msg, ok = f.use_booster()
                    if ok:
                        round_logs.append(f"🧪 {msg}")

        p1_approach, p1_move_idx, p1_push_pace, p1_finisher = self.player_ai_controller.choose_approach_and_move(self.fighter2, round_num)
        p2_approach, p2_move_idx, p2_push_pace, p2_finisher = self.ai_controller.choose_approach_and_move(self.fighter1, round_num)

        self.fighter1.current_approach = p1_approach
        self.fighter1.is_taunting = (p1_approach == "Taunt")
        self.fighter1.selected_finisher = p1_finisher
        self.fighter1.selected_move_index = p1_move_idx
        self.fighter1.push_pace = p1_push_pace

        self.fighter2.current_approach = p2_approach
        self.fighter2.is_taunting = (p2_approach == "Taunt")
        self.fighter2.selected_finisher = p2_finisher
        self.fighter2.selected_move_index = p2_move_idx
        self.fighter2.push_pace = p2_push_pace

        round_logs.append(f"**Round {round_num}**")
        round_logs.append(f"`{self.fighter1.name}` chooses **{p1_approach}**")
        if p1_push_pace:
            round_logs.append(f"`{self.fighter1.name}` is pushing the pace! 🔥")
        round_logs.append(f"`{self.fighter2.name}` chooses **{p2_approach}**")
        if p2_push_pace:
            round_logs.append(f"`{self.fighter2.name}` is pushing the pace! 🔥")

        lockup_logs = self._resolve_lockup()
        round_logs.extend(lockup_logs)

        damage_logs = self._execute_moves()
        round_logs.extend(damage_logs)

        # Feed this round's approaches to AIs for pattern recognition next round
        if p2_approach not in ("Finisher", "Taunt"):
            self.player_ai_controller.record_opponent_approach(p2_approach)
        if p1_approach not in ("Finisher", "Taunt"):
            self.ai_controller.record_opponent_approach(p1_approach)

        self._update_round_stats()
        round_logs.append(self._get_status_text(round_num))

        return round_logs

    def _resolve_lockup(self):
        p1_approach = self.fighter1.current_approach
        p2_approach = self.fighter2.current_approach
        logs = []

        if not p1_approach or not p2_approach:
            return ["Confused lock-up!"]

        if p1_approach == p2_approach:
            return ["**Collision!** Both chose the same approach!"]

        winner = loser = None
        if LOCKUP_RULES.get(p1_approach) == p2_approach:
            winner, loser = self.fighter1, self.fighter2
            logs.append(f"**{winner.name}** wins the lock-up!")
        elif LOCKUP_RULES.get(p2_approach) == p1_approach:
            winner, loser = self.fighter2, self.fighter1
            logs.append(f"**{winner.name}** wins the lock-up!")

        if winner and loser:
            winner.adjust_momentum(1)
            w_style = winner.card.get("style")
            l_style = loser.card.get("style")
            if w_style and STYLE_ADVANTAGE.get(w_style) == l_style:
                winner.adjust_momentum(1)
                logs.append(f"✨ **{winner.name}** gains extra momentum — Style Advantage!")

        return logs or ["Uneventful lock-up."]

    def _execute_moves(self):
        logs = []
        for attacker, defender in [(self.fighter1, self.fighter2), (self.fighter2, self.fighter1)]:
            move_idx = attacker.selected_move_index
            if move_idx == -1 or not isinstance(move_idx, int):
                # Handle Taunt
                if attacker.current_approach == "Taunt":
                    attacker.adjust_momentum(1)
                    attacker.stamina = min(100, attacker.stamina + 10)
                    logs.append(f"🗣️ **{attacker.name}** plays to the crowd! (+1 Momentum)")
                continue

            moves_list = attacker.card.get("moves", [])
            if not (0 <= move_idx < len(moves_list)):
                logger.warning(f"{attacker.name}: move index {move_idx} out of range")
                continue

            move_data = moves_list[move_idx]

            approach = attacker.current_approach or "Strike"
            base_cost = {"Strike": 10, "Grapple": 14, "Rest/Counter": 4}.get(approach, 10)
            if getattr(attacker, "push_pace", False):
                base_cost = int(base_cost * 1.5)
            attacker.stamina = max(0, attacker.stamina - base_cost)

            is_guarded = (defender.current_approach == "Rest/Counter")
            damage, crit, weapon_used, reflected, is_finisher = attacker.attack(
                move_idx, move_data, defender, self.environment, is_guarded=is_guarded
            )

            a_style = attacker.card.get("style")
            d_style = defender.card.get("style")
            if a_style and STYLE_ADVANTAGE.get(a_style) == d_style:
                damage = int(damage * 1.10)

            if getattr(attacker, "push_pace", False):
                damage = int(damage * 1.2)

            if reflected > 0:
                attacker.health -= reflected
            defender.health -= damage

            move_momentum = move_data.get("momentum_gain", 0)
            attacker.adjust_momentum(int(move_momentum or 0) + (damage // 100))

            # Build crowd excitement for pin eligibility
            if crit or is_finisher:
                attacker.build_crowd_excitement(15)

            suffix = " 💥 **CRITICAL!**" if crit else ""
            if is_finisher:
                suffix = " ☠️ **FINISHER!**"
            if weapon_used:
                suffix += f" ⚔️ [{attacker.weapon['name']}]"
            logs.append(f"{attacker.name} uses **{move_data.get('name', 'Inactive')}** for **{damage}** dmg!{suffix}")

            # Dramatic pin narrative on KO
            if defender.health <= 0:
                pin_outcomes = [
                    f"🔔 **1... 2... 3! The referee slaps the mat!** {attacker.name} covers {defender.name}!",
                    f"🔔 **IT'S OVER!** {attacker.name} hooks the leg — the referee counts three!",
                    f"🔔 **{defender.name} can't answer the count!** {attacker.name} picks up the win!",
                ]
                logs.append(random.choice(pin_outcomes))

        return logs

    def _update_round_stats(self):
        for f in (self.fighter1, self.fighter2):
            f.recover_stamina()

        # Momentum decay — single -1 per round (cap is 0–5 per Fighter.adjust_momentum)
        for f in (self.fighter1, self.fighter2):
            if f.momentum > 0:
                f.adjust_momentum(-1)

    def _get_status_text(self, round_num):
        def bars(f: Fighter) -> str:
            hp = create_progress_bar(max(0, f.health), f.max_health, length=8, filled_emoji="🟩", empty_emoji="⬛")
            st = create_progress_bar(f.stamina, 100, length=6, filled_emoji="⚡", empty_emoji="⚫")
            mom = "🔥" * f.momentum + "⚪" * (5 - max(0, f.momentum))
            return f"HP `{hp}` {max(0, f.health)} | STM `{st}` {f.stamina} | MOM `{mom}`"

        if round_num == 0:
            header = f"**Initial Status** — 🏟️ {self.environment['name']} {self.environment['emoji']}"
        else:
            header = f"**Status after Round {round_num}:**"
        return (
            f"{header}\n"
            f"`{self.fighter1.name}`: {bars(self.fighter1)}\n"
            f"`{self.fighter2.name}`: {bars(self.fighter2)}"
        )

    def _check_for_winner(self):
        return self.fighter1.health <= 0 or self.fighter2.health <= 0

    def _get_winner(self):
        if self.fighter1.health > 0 and self.fighter2.health <= 0: return self.fighter1
        if self.fighter2.health > 0 and self.fighter1.health <= 0: return self.fighter2
        return None