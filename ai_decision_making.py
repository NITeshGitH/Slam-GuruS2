import random
from cogs.gameplay_utils import Fighter

class SmartPVEAI:
    def __init__(self, fighter: Fighter):
        self.fighter = fighter
        self.personality = self._determine_personality()

    def _determine_personality(self):
        """AI personality based on wrestler style"""
        style = self.fighter.card.get('style', 'Technician')
        personalities = {
            "Brawler": {"aggression": 0.8, "defense": 0.2, "risk_taking": 0.6},
            "Technician": {"aggression": 0.5, "defense": 0.5, "risk_taking": 0.3},
            "High Flyer": {"aggression": 0.7, "defense": 0.3, "risk_taking": 0.8},
            "Heavyweight": {"aggression": 0.6, "defense": 0.4, "risk_taking": 0.4}
        }
        return personalities.get(style, {"aggression": 0.5, "defense": 0.5, "risk_taking": 0.5})

    def choose_approach_and_move(self, opponent: Fighter, round_num: int):
        """Smart AI that uses the same mechanics as human players"""
        personality = self.personality

        # 1. Check for Finisher opportunity
        if self.fighter.momentum >= 5 and random.random() < 0.7:
            return "Finisher", 4, False, True

        # 2. Choose approach based on situation and personality
        current_health_ratio = self.fighter.health / self.fighter.max_health
        stamina_ratio = self.fighter.stamina / 100

        approach_weights = {
            "Strike": personality["aggression"] * 0.6,
            "Grapple": personality["aggression"] * 0.4,
            "Rest/Counter": personality["defense"] * (1.0 - current_health_ratio)
        }

        # Adjust weights based on situation
        if current_health_ratio < 0.3:
            approach_weights["Rest/Counter"] *= 2.0  # More defensive when low health
        if stamina_ratio < 0.3:
            approach_weights["Rest/Counter"] *= 1.5  # Rest when tired

        # Normalize and choose approach
        total_weight = sum(approach_weights.values())
        if total_weight > 0:
            normalized_weights = {k: v/total_weight for k, v in approach_weights.items()}
            approach = random.choices(
                list(normalized_weights.keys()),
                weights=list(normalized_weights.values())
            )[0]
        else:
            approach = random.choice(["Strike", "Grapple", "Rest/Counter"])

        # 3. Choose specific move within approach
        moves_in_category = self.fighter.get_moves_by_category(approach)
        if not moves_in_category:
            # Fallback to first available approach with moves
            for alt_approach in ["Strike", "Grapple", "Rest/Counter"]:
                moves_in_category = self.fighter.get_moves_by_category(alt_approach)
                if moves_in_category:
                    approach = alt_approach
                    break

        move_index = -1
        if moves_in_category:
            available_moves = []
            for move in moves_in_category:
                for idx, card_move in enumerate(self.fighter.card.get("moves", [])):
                    if card_move and card_move.get("name") == move.get("name"):
                        if idx not in self.fighter.used_moves:
                            available_moves.append((idx, move))
                        break

            if not available_moves:
                # If all moves in the category have been used, just pick any move from that category
                move_data = random.choice(moves_in_category)
                for idx, card_move in enumerate(self.fighter.card.get("moves", [])):
                    if card_move and card_move.get("name") == move_data.get("name"):
                        move_index = idx
                        break
            else:
                move_index, move_data = random.choice(available_moves)

        # 4. Decide whether to push the pace
        push_pace = (stamina_ratio > 0.6 and
                    personality["risk_taking"] > 0.5 and
                    random.random() < personality["risk_taking"])

        return approach, move_index, push_pace, False