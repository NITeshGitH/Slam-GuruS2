from __future__ import annotations
import random
from dataclasses import dataclass, field
from typing import Optional, Any


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# State Dataclasses
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

@dataclass
class PlayerState:
    user_id: int
    name: str
    score: int = 0
    pin_lock_threshold: int = 0   # set to min_pin_score at match start


@dataclass
class TeamState:
    captain: PlayerState
    partner: PlayerState
    active_idx: int = 0
    recovery_uses: int = 0
    used_tiers: list[int] = field(default_factory=list)

    @property
    def active_player(self) -> PlayerState:
        return self.captain if self.active_idx == 0 else self.partner

    @property
    def bench_player(self) -> PlayerState:
        return self.partner if self.active_idx == 0 else self.captain

    def swap_active(self) -> None:
        self.active_idx = 1 - self.active_idx


@dataclass
class MatchState:
    mode: str
    match_id: str
    channel_id: int
    guild_id: int
    attacker: PlayerState
    defender: PlayerState
    team_attacker: Optional[TeamState] = None
    team_defender: Optional[TeamState] = None
    turn_number: int = 0
    finished: bool = False
    winner_id: Optional[int] = None
    winner_name: Optional[str] = None
    result_type: Optional[str] = None
    total_turns: int = 0


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# Turn Result
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

@dataclass
class TurnResult:
    move_name: str = ""
    points_awarded: int = 0
    gap: int = 0
    attacker_input: int = 0
    defender_input: int = 0
    pin_attempted: bool = False
    pin_success: bool = False
    kickout_roll: int = 0
    kickout_ceiling: int = 0
    pin_invalid: bool = False
    tag_happened: bool = False
    hot_tag: bool = False
    debuff_applied: bool = False
    new_legal_player_name: str = ""
    match_over: bool = False
    auto_win: bool = False
    roles_swapped: bool = False
    attacker_score_after: int = 0
    defender_score_after: int = 0
    new_attacker_name: str = ""
    new_defender_name: str = ""


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# Helpers
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def can_pin(player: PlayerState) -> bool:
    return player.score >= player.pin_lock_threshold


def get_pin_kickout_ceiling(score: int, pin_thresholds: dict[int, int]) -> int:
    ceiling = 0
    for threshold, value in sorted(pin_thresholds.items()):
        if score >= threshold:
            ceiling = value
    return ceiling


def get_score_tier(score: int) -> int:
    return (score // 10) * 10


def resolve_toss(pick_a: int, pick_b: int, bot_roll: int) -> str:
    diff_a = abs(pick_a - bot_roll)
    diff_b = abs(pick_b - bot_roll)
    if diff_a < diff_b:
        return "a"
    elif diff_b < diff_a:
        return "b"
    return random.choice(("a", "b"))


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# Core Turn Processor
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def process_turn(
    match: MatchState,
    attacker_input: int,
    defender_input: int,
    config: dict[str, Any],
) -> TurnResult:
    """
    Process a single game turn, mutating MatchState in place.

    config must contain (at minimum):
        gap_table          dict[int, tuple[str, int]]
        pin_thresholds     dict[int, int]
        min_pin_score      int
        auto_win_score     int
        max_recovery_uses  int
        recovery_debuff    int
    """
    gap_table: dict[int, tuple[str, int]]  = config["gap_table"]
    pin_thresholds: dict[int, int]         = config["pin_thresholds"]
    min_pin_score: int                     = config["min_pin_score"]
    auto_win_score: int                    = config["auto_win_score"]
    max_recovery_uses: int                 = config["max_recovery_uses"]
    recovery_debuff: int                   = config["recovery_debuff"]

    result = TurnResult(
        attacker_input=attacker_input,
        defender_input=defender_input,
    )
    attacker = match.attacker
    defender = match.defender
    match.turn_number += 1
    match.total_turns += 1

    # ── TAG OUT (7) ───────────────────────────────────────────────────────────
    if attacker_input == 7:
        if match.mode != "tag" or match.team_attacker is None or match.team_defender is None:
            result.tag_happened = False
            return result

        result.tag_happened = True
        team_atk  = match.team_attacker
        atk_score = attacker.score

        can_recover = (
            team_atk.recovery_uses < max_recovery_uses
            and atk_score >= min_pin_score
        )
        if can_recover:
            tier = get_score_tier(atk_score)
            if tier not in team_atk.used_tiers:
                defender.score = max(0, defender.score - recovery_debuff)
                team_atk.used_tiers.append(tier)
                team_atk.recovery_uses += 1
                result.hot_tag = True
                result.debuff_applied = True

        team_atk.swap_active()
        new_legal = team_atk.active_player
        new_legal.score = attacker.score
        new_legal.pin_lock_threshold = attacker.pin_lock_threshold

        match.attacker = match.defender
        match.defender = new_legal
        match.team_attacker, match.team_defender = match.team_defender, match.team_attacker

        result.new_legal_player_name = new_legal.name
        result.roles_swapped         = True
        result.attacker_score_after  = match.attacker.score
        result.defender_score_after  = match.defender.score
        result.new_attacker_name     = match.attacker.name
        result.new_defender_name     = match.defender.name
        return result

    # ── PIN ATTEMPT (0) ───────────────────────────────────────────────────────
    if attacker_input == 0:
        result.pin_attempted = True

        if not can_pin(attacker):
            result.pin_invalid          = True
            result.attacker_score_after = attacker.score
            result.defender_score_after = defender.score
            result.new_attacker_name    = attacker.name
            result.new_defender_name    = defender.name
            return result

        ceiling      = get_pin_kickout_ceiling(attacker.score, pin_thresholds)
        roll         = random.randint(1, 6)
        result.kickout_roll    = roll
        result.kickout_ceiling = ceiling

        if roll <= ceiling:
            attacker.pin_lock_threshold = get_score_tier(attacker.score) + 10
            result.pin_success = False
            match.attacker, match.defender = match.defender, match.attacker
            if match.team_attacker and match.team_defender:
                match.team_attacker, match.team_defender = match.team_defender, match.team_attacker
            result.roles_swapped = True
        else:
            result.pin_success     = True
            result.match_over      = True
            match.finished         = True
            match.winner_id        = attacker.user_id
            match.winner_name      = attacker.name
            match.result_type      = "pin"

        result.attacker_score_after = match.attacker.score
        result.defender_score_after = match.defender.score
        result.new_attacker_name    = match.attacker.name
        result.new_defender_name    = match.defender.name
        return result

    # ── NORMAL MOVE (1-6) ─────────────────────────────────────────────────────
    gap = min(abs(attacker_input - defender_input), max(gap_table.keys()))
    move_name, points = gap_table[gap]

    result.gap            = gap
    result.move_name      = move_name
    result.points_awarded = points
    attacker.score       += points

    if attacker.score >= auto_win_score:
        result.auto_win        = True
        result.match_over      = True
        match.finished         = True
        match.winner_id        = attacker.user_id
        match.winner_name      = attacker.name
        match.result_type      = "stoppage"
        result.attacker_score_after = attacker.score
        result.defender_score_after = defender.score
        result.new_attacker_name    = attacker.name
        result.new_defender_name    = defender.name
        return result

    match.attacker, match.defender = match.defender, match.attacker
    if match.team_attacker and match.team_defender:
        match.team_attacker, match.team_defender = match.team_defender, match.team_attacker
    result.roles_swapped         = True
    result.attacker_score_after  = match.attacker.score
    result.defender_score_after  = match.defender.score
    result.new_attacker_name     = match.attacker.name
    result.new_defender_name     = match.defender.name
    return result
