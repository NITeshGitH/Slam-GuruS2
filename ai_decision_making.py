import random
from cogs.gameplay_utils import Fighter, STYLE_ADVANTAGE, LOCKUP_RULES

COUNTER_OF = {v: k for k, v in LOCKUP_RULES.items()}  # what beats what

class SmartPVEAI:
    def __init__(self, fighter: Fighter):
        self.fighter = fighter
        self.personality = self._determine_personality()
        self.opponent_approach_history: list[str] = []

    def _determine_personality(self):
        style = self.fighter.card.get('style', 'Technician')
        personalities = {
            "Brawler":     {"aggression": 0.80, "defense": 0.20, "risk_taking": 0.60},
            "Technician":  {"aggression": 0.50, "defense": 0.50, "risk_taking": 0.30},
            "High Flyer":  {"aggression": 0.70, "defense": 0.30, "risk_taking": 0.80},
            "Heavyweight": {"aggression": 0.60, "defense": 0.40, "risk_taking": 0.40},
        }
        return personalities.get(style, {"aggression": 0.5, "defense": 0.5, "risk_taking": 0.5})

    def record_opponent_approach(self, approach: str):
        self.opponent_approach_history.append(approach)
        if len(self.opponent_approach_history) > 3:
            self.opponent_approach_history.pop(0)

    def _predict_opponent_approach(self) -> str | None:
        if len(self.opponent_approach_history) < 2:
            return None
        # If the opponent has repeated the same approach twice in a row, counter it
        if self.opponent_approach_history[-1] == self.opponent_approach_history[-2]:
            return COUNTER_OF.get(self.opponent_approach_history[-1])
        return None

    def choose_approach_and_move(self, opponent: Fighter, round_num: int):
        p = self.personality
        health_ratio = self.fighter.health / self.fighter.max_health
        stamina_ratio = self.fighter.stamina / 100
        opp_health_ratio = opponent.health / opponent.health if opponent.health else 1.0

        # --- Finisher check (momentum cap is 5) ---
        if self.fighter.momentum >= 5:
            # Always go for it when desperate (< 30% HP); otherwise 80% chance
            if health_ratio < 0.30 or random.random() < 0.80:
                return "Finisher", 4, False, True

        # --- Taunt: low-risk momentum builder when stamina is high and opponent is tiring ---
        if (stamina_ratio > 0.70
                and opponent.stamina < 40
                and self.fighter.momentum < 3
                and random.random() < 0.12):
            return "Taunt", -1, False, False

        # --- Pattern prediction: counter opponent's likely next approach ---
        predicted_counter = self._predict_opponent_approach()
        my_style = self.fighter.card.get("style")
        opp_style = opponent.card.get("style")
        style_beats_opp = (my_style and STYLE_ADVANTAGE.get(my_style) == opp_style)

        approach_weights = {
            "Strike":       p["aggression"] * 0.55,
            "Grapple":      p["aggression"] * 0.45,
            "Rest/Counter": p["defense"] * max(0.1, 1.0 - health_ratio),
        }

        # Boost the approach that counters the predicted opponent move
        if predicted_counter and predicted_counter in approach_weights:
            approach_weights[predicted_counter] *= 2.5

        # Style advantage: bias toward the approach category that suits our style
        if style_beats_opp:
            if my_style in ("Brawler", "High Flyer"):
                approach_weights["Strike"] *= 1.4
            elif my_style in ("Heavyweight", "Technician"):
                approach_weights["Grapple"] *= 1.4

        # Situational adjustments
        if health_ratio < 0.30:
            approach_weights["Rest/Counter"] *= 2.2
        if stamina_ratio < 0.25:
            approach_weights["Rest/Counter"] *= 1.8
        if self.fighter.momentum >= 3:
            # On a roll — keep pressing
            approach_weights["Strike"] *= 1.3
            approach_weights["Grapple"] *= 1.3

        total = sum(approach_weights.values())
        if total <= 0:
            approach = random.choice(["Strike", "Grapple", "Rest/Counter"])
        else:
            normed = {k: v / total for k, v in approach_weights.items()}
            approach = random.choices(list(normed.keys()), weights=list(normed.values()))[0]

        # --- Move selection ---
        moves_in_category = self.fighter.get_moves_by_category(approach)
        if not moves_in_category:
            for alt in ["Strike", "Grapple", "Rest/Counter"]:
                moves_in_category = self.fighter.get_moves_by_category(alt)
                if moves_in_category:
                    approach = alt
                    break

        move_index = -1
        if moves_in_category:
            available = []
            for move in moves_in_category:
                for idx, card_move in enumerate(self.fighter.card.get("moves", [])):
                    if card_move and card_move.get("name") == move.get("name"):
                        if idx not in self.fighter.used_moves:
                            available.append((idx, move))
                        break
            if not available:
                move_data = random.choice(moves_in_category)
                for idx, card_move in enumerate(self.fighter.card.get("moves", [])):
                    if card_move and card_move.get("name") == move_data.get("name"):
                        move_index = idx
                        break
            else:
                move_index, _ = random.choice(available)

        push_pace = (
            stamina_ratio > 0.55
            and p["risk_taking"] > 0.5
            and random.random() < p["risk_taking"] * 0.7
        )

        return approach, move_index, push_pace, False