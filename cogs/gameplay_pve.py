import random
from .gameplay_utils import Fighter, CommentaryEngine, STYLE_ADVANTAGE
from .ai_decision_making import SmartPVEAI
import logging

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

        # Assign random strategies
        self.fighter1.match_strategy = random.choice(["Chain Wrestler", "Aggressor", "Daredevil", "Powerhouse"])
        self.fighter2.match_strategy = random.choice(["Chain Wrestler", "Aggressor", "Daredevil", "Powerhouse"])

        self.ai_controller = SmartPVEAI(self.fighter2)

    async def run_simulation(self):
        """Runs the battle simulation using the new momentum system"""
        round_logs = []
        round_num = 1

        # Initial status
        round_logs.append(self._get_status_text(0))

        while (self.fighter1.health > 0 and self.fighter2.health > 0 and
               round_num <= 25 and not self._check_for_winner()):

            round_result = await self.simulate_round(round_num)
            round_logs.extend(round_result)
            round_num += 1

        # Add final result
        winner = self._get_winner()
        if winner:
            round_logs.append(f"🏆 **WINNER: {winner.name}**")
        else:
            round_logs.append("⏰ **MATCH ENDED - TIME LIMIT**")

        return round_logs

    async def simulate_round(self, round_num):
        """Simulates one round using the momentum system"""
        round_logs = []

        # Get moves from AI for both sides (since it's full simulation)
        p1_approach, p1_move_idx, p1_push_pace, p1_finisher = self._get_player_ai_move(self.fighter1, self.fighter2, round_num)
        p2_approach, p2_move_idx, p2_push_pace, p2_finisher = self.ai_controller.choose_approach_and_move(self.fighter1, round_num)

        # Store selections
        self.fighter1.current_approach = p1_approach
        self.fighter1.push_the_pace = p1_push_pace
        self.fighter1.selected_finisher = p1_finisher
        self.fighter1.selected_move_index = p1_move_idx

        self.fighter2.current_approach = p2_approach
        self.fighter2.push_the_pace = p2_push_pace
        self.fighter2.selected_finisher = p2_finisher
        self.fighter2.selected_move_index = p2_move_idx

        round_logs.append(f"**Round {round_num}**")
        round_logs.append(f"`{self.fighter1.name}` chooses **{p1_approach}**")
        round_logs.append(f"`{self.fighter2.name}` chooses **{p2_approach}**")

        # Resolve lock-up
        lockup_result = self._resolve_lockup()
        if lockup_result:
            round_logs.append(lockup_result)

        # Execute moves
        damage_logs = self._execute_moves()
        round_logs.extend(damage_logs)

        # Post-round updates
        self._update_round_stats()
        round_logs.append(self._get_status_text(round_num))

        return round_logs

    def _get_player_ai_move(self, fighter, opponent, round_num):
        """AI logic for player's card in simulation"""
        # This is a simplified version of SmartPVEAI for the player's side in the simulation
        health_ratio = fighter.health / fighter.max_health

        if health_ratio > 0.6:
            approach = random.choice(["Strike", "Grapple"])
        elif health_ratio < 0.3:
            approach = "Rest/Counter"
        else:
            approach = random.choice(["Strike", "Grapple", "Rest/Counter"])

        moves_in_category = fighter.get_moves_by_category(approach)
        move_index = -1
        if moves_in_category:
            move_indices = [idx for idx, move in enumerate(fighter.card.get("moves", [])) if move and move.get("name") in [m.get("name") for m in moves_in_category]]
            if move_indices:
                move_index = random.choice(move_indices)

        push_pace = (fighter.stamina > 60 and random.random() < 0.3)
        finisher = (fighter.momentum >= 5 and random.random() < 0.6)

        return approach, move_index, push_pace, finisher

    def _resolve_lockup(self):
        """Resolve the approach lock-up"""
        p1_approach = self.fighter1.current_approach
        p2_approach = self.fighter2.current_approach

        if not p1_approach or not p2_approach:
            return "Confused lock-up!"

        if p1_approach == p2_approach:
            return "**Collision!** Both chose the same approach!"

        lockup_rules = {"Strike": "Grapple", "Grapple": "Rest/Counter", "Rest/Counter": "Strike"}

        if lockup_rules.get(p1_approach) == p2_approach:
            self.fighter1.adjust_momentum(1)
            return f"**{self.fighter1.name}** wins the lock-up!"
        elif lockup_rules.get(p2_approach) == p1_approach:
            self.fighter2.adjust_momentum(1)
            return f"**{self.fighter2.name}** wins the lock-up!"

        return "Uneventful lock-up."

    def _execute_moves(self):
        """Execute moves and calculate damage"""
        logs = []
        for attacker, defender in [(self.fighter1, self.fighter2), (self.fighter2, self.fighter1)]:
            if attacker.selected_move_index == -1 or not isinstance(attacker.selected_move_index, int):
                continue

            moves_list = attacker.card.get("moves", [])
            # Boundary check to prevent IndexError
            if not (0 <= attacker.selected_move_index < len(moves_list)):
                logger.warning(f"{attacker.name}: selected_move_index {attacker.selected_move_index} out of range (0, {len(moves_list)})")
                continue

            logger.debug(f"{attacker.name}: selected_move_index {attacker.selected_move_index}")

            move_data = attacker.card.get("moves", [])[attacker.selected_move_index]
            base_damage = random.randint(30, 80)
            momentum_mod = 1.0 + (attacker.momentum * 0.05)
            damage = int(base_damage * momentum_mod)
            defender.health -= damage
            attacker.adjust_momentum(damage // 25)
            logs.append(f"{attacker.name} uses {move_data.get('name', 'Inactive')} for {damage} damage!")
        return logs

    def _update_round_stats(self):
        self.fighter1.recover_stamina()
        self.fighter2.recover_stamina()
        if self.fighter1.momentum > self.fighter2.momentum: self.fighter2.adjust_momentum(-1)
        elif self.fighter2.momentum > self.fighter1.momentum: self.fighter1.adjust_momentum(-1)

    def _get_status_text(self, round_num):
        header = f"**Status after Round {round_num}:**" if round_num > 0 else "**Initial Status:**"
        return (f"{header}\n"
                f"`{self.fighter1.name}`: HP {max(0, self.fighter1.health)}, Stamina {self.fighter1.stamina}, Momentum {self.fighter1.momentum}\n"
                f"`{self.fighter2.name}`: HP {max(0, self.fighter2.health)}, Stamina {self.fighter2.stamina}, Momentum {self.fighter2.momentum}")

    def _check_for_winner(self):
        return self.fighter1.health <= 0 or self.fighter2.health <= 0

    def _get_winner(self):
        if self.fighter1.health > 0 and self.fighter2.health <= 0: return self.fighter1
        if self.fighter2.health > 0 and self.fighter1.health <= 0: return self.fighter2
        return None