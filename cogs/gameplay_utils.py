import discord
import random
import os
import asyncio
import logging
import traceback
from typing import Optional, List, Dict, Any, Callable, Union, Tuple
from discord.ui import Button, View, Select

# Set up logger
logger = logging.getLogger(__name__)

# Constants
COMMAND_COOLDOWN = 5
BATTLE_TIMEOUT = 60.0
MOVE_SELECT_TIMEOUT = 30.0
CARD_SELECT_TIMEOUT = 60.0
INITIAL_MOVE_TIMEOUT = float(os.getenv("INITIAL_MOVE_TIMEOUT", "60.0"))
MAX_WARNINGS_PER_ROUND = int(os.getenv("MAX_WARNINGS_PER_ROUND", "2"))
INACTIVITY_PENALTY = int(os.getenv("INACTIVITY_PENALTY", "5000"))
PIN_TIMEOUT = float(os.getenv("PIN_TIMEOUT", "30.0"))
WIN_REWARD = 3000
LOSS_REWARD = 500


# Style advantages mapping
STYLE_ADVANTAGE = {
    "High Flyer": "Brawler",
    "Heavyweight": "High Flyer",
    "Technician": "Heavyweight",
    "Brawler": "Technician"
}

# Style emoji mapping
STYLE_EMOJIS = {
    "High Flyer": "▲",
    "Brawler": "▼",
    "Heavyweight": "▶",
    "Technician": "◀"
}

# Type emoji mapping
TYPE_EMOJIS = {
    "Alumni": "🅐",
    "Legendary": "🅛",
    "Special": "🅢",
    "Base": "🅑"
}

# Weapons system
WEAPONS = [
    {"name": "Steel Chair", "uses": 3, "damage": (150, 180), "emoji": "🪑"},
    {"name": "Kendo Stick", "uses": 3, "damage": (140, 170), "emoji": "🥢"},
    {"name": "Sledgehammer", "uses": 3, "damage": (160, 190), "emoji": "🔨"},
    {"name": "Ladder", "uses": 2, "damage": (170, 200), "emoji": "🪜"},
    {"name": "Table", "uses": 2, "damage": (180, 220), "emoji": "┬─┬"},
    {"name": "Barbed Wire Bat", "uses": 1, "damage": (200, 250), "emoji": "🦯"}
]

# Boosters system (formerly Potions)
BOOSTERS = [
    {"name": "Adrenaline Shot", "effect": "damage_boost", "amount": 1.25, "emoji": "🧪"},
    {"name": "Second Wind", "effect": "heal", "amount": (120, 180), "emoji": "💉"},
    {"name": "Energy Gel", "effect": "stamina_boost", "amount": (15, 35), "emoji": "⚡"},
    {"name": "Focus Serum", "effect": "critical_boost", "amount": 0.3, "emoji": "💊"},
    {"name": "Iron Will", "effect": "defense_boost", "amount": 0.9, "emoji": "🛡️"}
]

# Environment system for match variations
ENVIRONMENTS = [
    {"name": "Steel Cage", "effect": "damage_boost", "multiplier": 1.15, "emoji": "🔐"},
    {"name": "Hell in a Cell", "effect": "weapon_damage", "multiplier": 1.25, "emoji": "⛓️"},
    {"name": "Ladder Match", "effect": "critical_chance", "multiplier": 1.3, "emoji": "🪜"},
    {"name": "Royal Rumble", "effect": "damage_boost", "multiplier": 1.1, "emoji": "👑"},
    {"name": "TLC Match", "effect": "chaos_mode", "multiplier": 1.4, "emoji": "💥"},
    {"name": "Standard Ring", "effect": "normal", "multiplier": 1.0, "emoji": "🏟️"}
]

# New: Structured dictionary for Match Strategies
STRATEGIES = {
    "Chain Wrestler": {"chain_momentum_bonus": 1, "spd_threshold_reduction": 5},
    "Aggressor": {"stamina_cost_reduction": 5, "base_momentum_gain": 0}, # Stamina reduction is now a flat value
    "Daredevil": {"high_risk_momentum": 1, "stamina_penalty": 5}, # Momentum bonus is now +1, stamina penalty is a flat value
    "Powerhouse": {"cannot_be_reversed": True, "counter_damage_reduction": 0.25} # Changed to 25% reduction
}


# Core battle classes
class Team:
    """Represents a team of fighters."""
    def __init__(self, fighters: List['Fighter']):
        self.fighters = fighters
        self.active_fighter_index = 0

    def is_alive(self):
        """Check if any fighter on the team is alive."""
        return any(fighter.health > 0 for fighter in self.fighters)

    def active_fighter(self) -> Optional['Fighter']:
        """Get the currently active fighter."""
        if self.is_alive():
            # If the current active fighter is knocked out, find the next available one.
            if self.fighters[self.active_fighter_index].health <= 0:
                for i, fighter in enumerate(self.fighters):
                    if fighter.health > 0:
                        self.active_fighter_index = i
                        break
            return self.fighters[self.active_fighter_index]
        return None

    def get_benched_fighters(self) -> List['Fighter']:
        """Get a list of healthy fighters on the bench."""
        active_fighter = self.active_fighter()
        return [f for f in self.fighters if f.health > 0 and f != active_fighter]

class Match:
    """Represents a battle match."""
    def __init__(self, teams, match_type, environment=None):
        self.teams = teams
        self.type = match_type
        self.rounds = 0
        self.environment = environment or random.choice(ENVIRONMENTS)
        self.crowd_level = 0
        self.special_events = []

    def is_over(self):
        """Check if the match is over."""
        alive_teams = [team for team in self.teams if team.is_alive()]
        return len(alive_teams) <= 1

    def get_winner(self):
        """Get the winning team."""
        alive_teams = [team for team in self.teams if team.is_alive()]
        return alive_teams[0] if len(alive_teams) == 1 else None

    def apply_environment_effects(self, fighter):
        """Apply environment effects to a fighter."""
        if self.environment["effect"] == "damage_boost":
            fighter.damage_boost *= self.environment["multiplier"]
        elif self.environment["effect"] == "critical_chance":
            fighter.critical_chance *= self.environment["multiplier"]

    def update_crowd_level(self, excitement):
        """Update the crowd level based on an exciting event."""
        self.crowd_level = min(100, self.crowd_level + excitement)

# Progression system - titles and achievements
TITLES = [
    {"name": "Rookie", "wins_required": 0},
    {"name": "Mid-Carder", "wins_required": 5},
    {"name": "Main Eventer", "wins_required": 15},
    {"name": "Living Legend", "wins_required": 30},
    {"name": "Icon", "wins_required": 50}
]

# Enhanced Commentary Engine
class CommentaryEngine:
    # Inactivity phrases
    INACTIVE_PHRASES = [
        "{fighter.name} was too slow to react!",
        "{fighter.name} hesitated, missing their opportunity!",
        "A moment of indecision costs {fighter.name} dearly!",
        "{fighter.name} seems to be caught off guard, doing nothing!"
    ]

    # Counter phrases
    COUNTER_PHRASES = [
        "**COUNTER!** {fighter.name} reverses {opponent.name}'s attempt and hits a **{move_name}** for **{damage}** damage!",
        "**REVERSAL!** {fighter.name} turns the tables on {opponent.name} with a **{move_name}** for **{damage}** damage!",
        "**WHAT A COUNTER!** {fighter.name} catches {opponent.name} with a **{move_name}** for **{damage}** damage!"
    ]

    # Lock-up win intros
    LOCKUP_WIN_INTROS = [
        "{fighter.name} dominates the lock-up and unleashes a",
        "{fighter.name} seizes control and delivers a",
        "{fighter.name} outmaneuvers {opponent.name} for a",
        "{fighter.name} gains the upper hand and connects with a",
        "{fighter.name} asserts dominance in the lock-up, hitting a"
    ]

    # Lock-up loss intros (still manages to land a move)
    LOCKUP_LOSS_INTROS = [
        "Despite losing the lock-up, {fighter.name} fights through to land a",
        "Even after a disadvantageous lock-up, {fighter.name} manages to connect with a",
        "{fighter.name} gets a lucky shot with a",
        "{fighter.name} struggles but still lands a"
    ]

    # Collision intros
    COLLISION_INTROS = [
        "Amidst the chaotic collision, {fighter.name} connects with a",
        "Both wrestlers clash, but {fighter.name} finds an opening for a",
        "In a messy exchange, {fighter.name} still lands a",
        "A simultaneous impact, and {fighter.name} gets their move in with a"
    ]

    # Momentum-based move descriptions
    MOMENTUM_HIGH_DESCS = [
        "**devastating {move_name}**", "**bone-jarring {move_name}**", "**brutal {move_name}**",
        "**explosive {move_name}**", "**crippling {move_name}**"
    ]
    MOMENTUM_MEDIUM_DESCS = [
        "powerful {move_name}", "strong {move_name}", "well-placed {move_name}",
        "impactful {move_name}", "solid {move_name}"
    ]
    MOMENTUM_LOW_DESCS = [
        "quick {move_name}", "calculated {move_name}", "decent {move_name}",
        "basic {move_name}", "simple {move_name}"
    ]

    # Critical hit phrases
    CRITICAL_PHRASES = [
        "**A CRITICAL HIT!**", "**ABSOLUTELY DEVASTATING!**", "**THE CROWD ERUPTS!**",
        "**A GAME-CHANGING BLOW!**", "**WHAT A SHOT!**", "**UNBELIEVABLE IMPACT!**"
    ]

    # --- NEW: Specific Lock-Up Win Commentary ---
    GRAPPLE_WINS_STRIKE = [
        "{fighter.name} overpowers the strike and muscles {opponent.name} into a",
        "Catching the arm, {fighter.name} shuts down the offense and transitions into a",
        "A beautiful display of power as {fighter.name} absorbs the blow and executes a"
    ]
    REST_WINS_STRIKE = [
        "A slick sidestep! {fighter.name} dodges the strike from {opponent.name} and recovers some energy!",
        "Too quick! {fighter.name} evades the attack, leaving {opponent.name} swinging at air!",
        "A masterful dodge by {fighter.name}, who looks completely unfazed!"
    ]
    REST_WINS_GRAPPLE = [
        "**COUNTER!** {fighter.name} reverses {opponent.name}'s grapple attempt into a punishing **{move_name}** for **{damage}** damage!",
        "**REVERSAL!** {fighter.name} turns the tables on {opponent.name} with a slick **{move_name}** for **{damage}** damage!",
        "**WHAT A COUNTER!** {fighter.name} catches {opponent.name} off-guard with a **{move_name}** for **{damage}** damage, stealing their momentum!"
    ]

    # Strategy-specific phrases
    DAREDEVIL_STRATEGY_PHRASES = [
        " (A classic Daredevil maneuver!)", " (Taking a huge risk!)", " (Living on the edge!)",
        " (High risk, high reward!)", " (A true Daredevil move!)"
    ]
    AGGRESSOR_STRATEGY_PHRASES = [
        " (Pushing the pace relentlessly!)", " (Relentless aggression!)", " (No time to breathe!)",
        " (Keeping the pressure on!)", " (A true Aggressor's assault!)"
    ]
    POWERHOUSE_STRATEGY_PHRASES = [
        " (The Powerhouse cannot be stopped!)", " (Shrugging it off with pure force!)",
        " (Like hitting a brick wall!)"
    ]
    CHAIN_STRATEGY_PHRASES = [ # For Chain Wrestler strategy
        " (Textbook chain wrestling!)", " (A seamless combination!)", " (Too fast to follow!)",
        " (A masterclass in chaining!)", " (The Chain Wrestler's precision!)"
    ]
    CHAIN_MOVE_PHRASES = [ # For any chain move
        "Quick as a flash, {fighter.name} chains into a", "With lightning speed, {fighter.name} follows up with a",
        "A rapid combination, {fighter.name} connects with a", "Not missing a beat, {fighter.name} hits a"
    ]

    # --- NEW: Finisher & Pinfall Commentary ---
    FINISHER_ATTEMPT = [
        "**{fighter.name} sees an opening! They're going for the finish!**",
        "**THIS COULD BE IT! {fighter.name} is setting up for their signature move!**",
        "**The crowd is on their feet! {fighter.name} is about to end this!**"
    ]
    PIN_KICKOUT = [
        "**A KICKOUT AT 2!** {defender.name} is still in this fight!",
        "**NO! {defender.name} gets a shoulder up just in the nick of time!**",
        "**HOW DID THEY KICK OUT?!** The match continues!",
        "**The referee's hand was coming down for three, but {defender.name} powers out!**"
    ]
    PIN_SUCCESS = [
        "**1... 2... 3! IT'S OVER!** {winner.name} has won the match!",
        "**AND THAT'S THE MATCH!** The referee calls for the bell!",
        "**A hard-fought victory! {winner.name} gets the three-count!**"
    ]

    def get_move_commentary(
        self, fighter: 'Fighter', opponent: 'Fighter', move_data: dict, damage: int, 
        is_crit: bool, lockup_result: str, is_chain: bool = False
    ):
        """Generates a thematic commentary line for a move."""
        move_name = move_data.get('name', 'Inactive')
        fighter_approach = fighter.current_approach
        opponent_approach = opponent.current_approach

        if move_name == "Inactive":
            return random.choice(self.INACTIVE_PHRASES).format(fighter=fighter)

        # --- Build the commentary line piece by piece ---
        intro = ""
        # 1. Determine the intro based on the lock-up interaction
        if lockup_result == "win" and fighter_approach == "Grapple" and opponent_approach == "Strike":
            intro = random.choice(self.GRAPPLE_WINS_STRIKE).format(fighter=fighter, opponent=opponent)
        elif lockup_result == "win" and fighter_approach == "Rest/Counter" and opponent_approach == "Strike":
            # This is a dodge, no move is performed, so we return a specific message.
            return random.choice(self.REST_WINS_STRIKE).format(fighter=fighter, opponent=opponent)
        elif lockup_result == "win" and fighter_approach == "Rest/Counter" and opponent_approach == "Grapple":
            # This is a counter-attack, the message is self-contained.
            return random.choice(self.REST_WINS_GRAPPLE).format(fighter=fighter, opponent=opponent, move_name=move_name, damage=damage)
        elif lockup_result == "win": # Generic win (e.g., Strike > Grapple)
            intro = random.choice(self.LOCKUP_WIN_INTROS).format(fighter=fighter, opponent=opponent)
        elif lockup_result == "loss": # Lost lockup but still got a move in (e.g., during a collision)
            intro = random.choice(self.LOCKUP_LOSS_INTROS).format(fighter=fighter, opponent=opponent)
        elif lockup_result == "collision": # Both chose the same approach
            intro = random.choice(self.COLLISION_INTROS).format(fighter=fighter, opponent=opponent)
        else: # Should not happen, but a fallback
            intro = f"{fighter.name} executes a"

        # 2. Add flavor based on momentum
        momentum = fighter.momentum
        if momentum >= 4:
            move_desc = random.choice(self.MOMENTUM_HIGH_DESCS).format(move_name=move_name)
        elif momentum >= 2:
            move_desc = random.choice(self.MOMENTUM_MEDIUM_DESCS).format(move_name=move_name)
        else:
            move_desc = random.choice(self.MOMENTUM_LOW_DESCS).format(move_name=move_name)

        # 3. Add damage and critical hit info
        damage_desc = f"for **{damage}** damage!"
        if is_crit:
            damage_desc += f" {random.choice(self.CRITICAL_PHRASES)}"

        # 4. Add strategy-specific flavor
        strategy_desc = ""
        if fighter.match_strategy == "Daredevil" and is_high_risk_move(move_name):
            strategy_desc += random.choice(self.DAREDEVIL_STRATEGY_PHRASES)
        elif fighter.match_strategy == "Aggressor":
            strategy_desc += random.choice(self.AGGRESSOR_STRATEGY_PHRASES)

        # 5. Chain mechanic flavor
        if is_chain:
            intro = random.choice(self.CHAIN_MOVE_PHRASES).format(fighter=fighter)
            if fighter.match_strategy == "Chain Wrestler":
                strategy_desc += random.choice(self.CHAIN_STRATEGY_PHRASES)

        # Combine all parts
        action = f"{intro} {move_desc} {damage_desc}{strategy_desc}"

        return action

def get_move_category(move_data: Dict[str, Any]) -> str:
    return move_data.get("category", "Strike")

# New: Heuristic for High Risk moves
def is_high_risk_move(move_name: str) -> bool:
    move_name_lower = move_name.lower()
    return any(hr in move_name_lower for hr in ["splash", "moonsault", "dive", "top rope", "springboard", "450", "630", "swanton", "phoenix", "shooting star", "hurricanrana"])

def get_chain_probability(winner_spd: int, loser_spd: int) -> float:
    spd_diff = winner_spd - loser_spd
    if spd_diff <= 0:
        return 0.0

    base_chance = 0.25
    scaled_chance = base_chance + (spd_diff * 0.005)
    return min(0.6, max(0.1, scaled_chance))

class StrategySelectView(View):
    """A view for selecting a match strategy before the battle."""
    def __init__(self, user_id: int):
        super().__init__(timeout=60.0)
        self.user_id = user_id
        self.strategy = None
        self.message: Optional[discord.Message] = None

        options = [
            discord.SelectOption(label="Chain Wrestler", description="Gain +1 Momentum on successful Chains.", value="Chain Wrestler"),
            discord.SelectOption(label="Aggressor", description="Your moves cost 1 less Stamina.", value="Aggressor"),
            discord.SelectOption(label="Daredevil", description="+1 Momentum on High Risk moves, but +1 Stamina cost.", value="Daredevil"),
            discord.SelectOption(label="Powerhouse", description="Your moves cannot be Reversed, only Countered.", value="Powerhouse")
        ]
        select = Select(placeholder="Choose your match strategy...", options=options)
        select.callback = self.select_callback
        self.add_item(select)

    async def select_callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("This isn't your choice!", ephemeral=True)
            return
        
        # Safely access interaction data to satisfy type checkers and prevent errors
        data = interaction.data
        if not isinstance(data, dict):
            return # Should not happen with a component interaction

        values = data.get('values')
        if not values:
            return # No value selected

        self.strategy = values[0]
        for item in self.children:
            if isinstance(item, (discord.ui.Button, discord.ui.Select)):
                item.disabled = True
        
        await interaction.response.edit_message(content=f"✅ **Strategy Locked In:** `{self.strategy}`", view=self)
        self.stop()

    async def on_timeout(self):
        self.strategy = random.choice(["Chain Wrestler", "Aggressor", "Daredevil", "Powerhouse"]) # Default on timeout
        if self.message:
            try:
                await self.message.edit(content=f"Choice timed out. Default strategy assigned: `{self.strategy}`", view=None)
            except discord.NotFound:
                pass
        self.stop()

class ChainMoveSelectView(View):
    """A simplified view for selecting a quick follow-up move during a Chain."""
    def __init__(self, fighter: 'Fighter', user_id: int):
        super().__init__(timeout=15.0) # Short timeout for a quick decision
        self.user_id = user_id
        self.fighter = fighter
        self.selected_move_index: int = -1
        self.message: Optional[discord.Message] = None

        # Only show the first two "lighter" moves
        for i, move in enumerate(fighter.card.get("moves", [])[:2]):
            if not move: continue

            # Check if the move has been used recently
            disabled = i in [int(u) for u in self.fighter.used_moves]
            style = discord.ButtonStyle.gray if disabled else discord.ButtonStyle.primary

            btn = Button(label=move['name'], style=style, disabled=disabled, custom_id=f"chain_move_{i}")
            btn.callback = self.create_callback(i)
            self.add_item(btn)

    def create_callback(self, move_index: int):
        async def callback(interaction: discord.Interaction):
            if interaction.user.id != self.user_id:
                await interaction.response.send_message("This isn't your move!", ephemeral=True)
                return
            
            self.selected_move_index = move_index
            for item in self.children:
                if isinstance(item, (discord.ui.Button, discord.ui.Select)):
                    item.disabled = True
            await interaction.response.edit_message(content="✅ **Follow-up Locked In!**", view=self)
            self.stop()
        return callback

    async def on_timeout(self):
        if self.message:
            try:
                await self.message.edit(content="*Chain opportunity missed!*", view=None)
            except discord.NotFound:
                pass
        self.stop()

# UI Components for Battle System
class MoveSelectView(View):
    """A multi-stage view for selecting an Approach and then a Move."""
    def __init__(self, fighter: 'Fighter', user_id: int, can_tag: bool = False):
        super().__init__(timeout=INITIAL_MOVE_TIMEOUT)
        self.user_id = user_id
        self.message: Optional[discord.Message] = None
        self.fighter = fighter
        self.can_tag = can_tag
        self.stage = "approach_selection"
        self.selected_approach: Optional[str] = None
        self.selected_move_index: Union[int, str] = -1
        self.push_the_pace: bool = False
        self.selected_finisher: bool = False
        self.timed_out: bool = False

        self._setup_approach_buttons()

    def _setup_approach_buttons(self):
        self.clear_items()
        self.stage = "approach_selection"
        
        # Only show Strike/Grapple if the fighter has moves for them
        has_strike = bool(self.fighter.get_moves_by_category("Strike"))
        has_grapple = bool(self.fighter.get_moves_by_category("Grapple"))

        if has_strike:
            self.add_item(Button(label="🔥 Strike", style=discord.ButtonStyle.red, custom_id="approach_Strike"))
        if has_grapple:
            self.add_item(Button(label="🤼 Grapple", style=discord.ButtonStyle.blurple, custom_id="approach_Grapple"))
            
        self.add_item(Button(label="💤 Rest/Counter", style=discord.ButtonStyle.green, custom_id="approach_Rest/Counter"))
        self.add_item(Button(label="🗣️ Taunt", style=discord.ButtonStyle.secondary, custom_id="approach_Taunt"))
        if self.fighter.momentum >= 5:
            finisher_button = Button(label="💥 Go for the Finish!", style=discord.ButtonStyle.danger, custom_id="approach_Finisher")
            self.add_item(finisher_button)

        for item in self.children:
            if isinstance(item, Button):
                item.callback = self._approach_callback

    async def _approach_callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("This isn't your battle!", ephemeral=True)
            return

        # Safely access interaction data to satisfy type checkers
        data = interaction.data
        if not isinstance(data, dict):
            return
        custom_id = data.get('custom_id')
        if not custom_id:
            return

        # Defer the response to prevent "interaction failed"
        await interaction.response.defer()

        self.selected_approach = custom_id.split("_")[1]

        # If Rest/Counter is chosen, it's an automatic action. No move selection needed.
        if self.selected_approach == "Rest/Counter":
            self.selected_move_index = -1 # No move is performed
            await interaction.edit_original_response(content="✅ **Stance Chosen:** `Rest/Counter`", view=None)
            self.stop()
            return

        # If Taunt is chosen, it's an automatic action.
        if self.selected_approach == "Taunt":
            self.selected_move_index = -1
            await interaction.edit_original_response(content="✅ **Action Chosen:** `Taunt`", view=None)
            self.stop()
            return

        if self.selected_approach == "Finisher":
            self.selected_finisher = True
            self.selected_move_index = 4 # Finisher is always the 5th move (index 4)
            for item in self.children:
                if isinstance(item, (discord.ui.Button, discord.ui.Select)):
                    item.disabled = True
            await interaction.edit_original_response(content="✅ **Finisher Attempt Locked In!**", view=self)
            self.stop() # Finisher is a direct action, no further move selection
            return

        self.stage = "move_selection"
        self.clear_items()
        


        # Add a check to ensure selected_approach is not None before using it
        if not self.selected_approach:
            logger.error("selected_approach was None in _approach_callback, which should not happen.")
            await interaction.response.send_message("An internal error occurred. Please try again.", ephemeral=True)
            return

        # Add moves for the selected approach
        moves_in_category = self.fighter.get_moves_by_category(self.selected_approach)
        
        move_styles = [discord.ButtonStyle.primary, discord.ButtonStyle.success, discord.ButtonStyle.danger, discord.ButtonStyle.secondary]

        for i, move in enumerate(moves_in_category):
            # Find the original index of this move in the fighter's full move list
            original_move_index = -1
            for idx, f_move in enumerate(self.fighter.card.get("moves", [])):
                if f_move and f_move.get("name") == move.get("name"):
                    original_move_index = idx
                    break
            
            if original_move_index == -1: continue # Should not happen if moves are properly categorized

            style = move_styles[i % len(move_styles)]
            disabled = original_move_index in [int(u) for u in self.fighter.used_moves]
            if disabled: style = discord.ButtonStyle.gray

            label = move['name']
            btn = Button(label=label, style=style, disabled=disabled, custom_id=f"move_{original_move_index}")
            btn.callback = self._move_selection_callback
            self.add_item(btn)

        # Add Tag button if applicable (only if not a finisher attempt)
        if self.can_tag:
            tag_btn = Button(label="🔄 Tag Out", style=discord.ButtonStyle.grey, custom_id="move_tag")
            tag_btn.callback = self._move_selection_callback
            self.add_item(tag_btn)

        await interaction.edit_original_response(content=f"**Approach: {self.selected_approach}**\nChoose your move:", view=self)


    async def _move_selection_callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("This isn't your battle!", ephemeral=True)
            return
        
        # Safely access interaction data to satisfy type checkers
        data = interaction.data
        if not isinstance(data, dict):
            return
        custom_id = data.get('custom_id')
        if not custom_id:
            return

        if custom_id == "move_tag":
            self.selected_move_index = "tag"
        else:
            self.selected_move_index = int(custom_id.split("_")[1])

        for item in self.children:
            if isinstance(item, (discord.ui.Button, discord.ui.Select)):
                item.disabled = True
        
        try:
            if not interaction.response.is_done():
                await interaction.response.edit_message(content="✅ **Move Locked In!** Waiting for other players...", view=self)
            else:
                await interaction.edit_original_response(content="✅ **Move Locked In!** Waiting for other players...", view=self)
        except discord.HTTPException:
            pass

        self.stop()
    
    async def on_timeout(self):
        self.timed_out = True
        try:
            if self.message:
                for item in self.children:
                    if isinstance(item, (discord.ui.Button, discord.ui.Select)):
                        item.disabled = True
                await self.message.edit(content="*You ran out of time! -25% HP Penalty applied.*", view=self)
        except Exception:
            pass
        finally:
            self.stop()


class TeamSetupView(View):
    """A view for setting up team order in team battles."""
    def __init__(self, team_players: List[Union[discord.User, discord.Member]], team_cards: List[dict], 
                 team_name: str, match_type: str):
        super().__init__(timeout=120.0)
        self.team_players = team_players
        self.team_cards = team_cards
        self.team_name = team_name
        self.match_type = match_type
        self.team_order = list(range(len(team_players)))
        self.setup_complete = False
        
        if len(team_players) > 1:
            for pos in range(len(team_players)):
                options = [
                    discord.SelectOption(
                        label=f"{card['player_name']} ({player.display_name})",
                        description=f"OVR: {card.get('ovr', 0)} | Style: {card.get('style', 'Unknown')}",
                        value=str(i)
                    ) for i, (player, card) in enumerate(zip(team_players, team_cards))
                ]
                
                select = Select(placeholder=f"Position {pos+1}...", options=options, custom_id=f"pos_{pos}")
                select.callback = self.order_callback
                self.add_item(select)
            
            confirm_button = Button(style=discord.ButtonStyle.green, label="Confirm Order")
            confirm_button.callback = self.confirm_callback
            self.add_item(confirm_button)
    
    async def order_callback(self, interaction: discord.Interaction):
        data = interaction.data
        if not data or not isinstance(data, dict):
            return
        custom_id = data.get("custom_id")
        values = data.get("values")
        if not custom_id or not values:
            return
        pos = int(custom_id.split("_")[1])
        selected_idx = int(values[0])
        self.team_order[pos] = selected_idx
        
        for item in self.children:
            if isinstance(item, Select) and item.custom_id == f"pos_{pos}":
                selected_option = next((opt for opt in item.options if opt.value == str(selected_idx)), None)
                if selected_option: item.placeholder = f"Pos {pos+1}: {selected_option.label}"
        
        await interaction.response.edit_message(view=self)
    
    async def confirm_callback(self, interaction: discord.Interaction):
        if len(set(self.team_order)) != len(self.team_players):
            await interaction.response.send_message("Each wrestler must be in a unique position!", ephemeral=True)
            return
        
        self.setup_complete = True
        self.stop()
        
        for item in self.children:
            if isinstance(item, (discord.ui.Button, discord.ui.Select)):
                item.disabled = True
        
        await interaction.response.edit_message(content=f"**{self.team_name} order is set!**", view=self)

class ConfirmBattleView(View):
    """A view for confirming a battle challenge."""
    def __init__(self, challenger_id: str, opponent_id: str):
        super().__init__(timeout=BATTLE_TIMEOUT)
        self.challenger_id = challenger_id
        self.opponent_id = opponent_id
        self.accepted = False
        self.message: Optional[discord.Message] = None
        
        accept_btn = Button(style=discord.ButtonStyle.gray, label="Accept", emoji="<:claim:1345629396215791616>", custom_id="confirm")
        accept_btn.callback = self.confirm_callback
        self.add_item(accept_btn)
        
        decline_btn = Button(style=discord.ButtonStyle.gray, label="Decline", emoji="<:sell:1345627441351360574>", custom_id="cancel")
        decline_btn.callback = self.cancel_callback
        self.add_item(decline_btn)
    
    async def confirm_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.opponent_id:
            await interaction.response.send_message("Only the challenged player can accept this battle!", ephemeral=True)
            return
        
        self.accepted = True
        self.stop()
        for item in self.children:
            if isinstance(item, (discord.ui.Button, discord.ui.Select)):
                item.disabled = True
        
        await interaction.response.edit_message(content=f"**{interaction.user.mention} has accepted the challenge!**", view=self)
    
    async def cancel_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) not in [self.challenger_id, self.opponent_id]:
            await interaction.response.send_message("You are not part of this challenge.", ephemeral=True)
            return
        
        for item in self.children:
            if isinstance(item, (discord.ui.Button, discord.ui.Select)):
                item.disabled = True
        
        if str(interaction.user.id) == self.opponent_id:
            await interaction.response.edit_message(content=f"**{interaction.user.mention} has declined the challenge.**", view=self)
        else:
            if interaction.message:
                await interaction.message.delete()
        
        self.stop()
    
    async def on_timeout(self):
        if self.message:
            try:
                await self.message.edit(content="*The battle challenge has timed out.*", view=None)
            except discord.NotFound: pass


class TeamConfirmView(View):
    """A single-embed confirmation view for team/royal battles.
    
    All tagged players must accept before wrestler selection DMs are sent.
    The caller is auto-confirmed. The embed updates live to show status.
    """
    MATCH_LABELS = {
        "2v2": "⚔️ 2v2 TAG TEAM",
        "3v3": "⚔️ 3v3 TEAM WARFARE",
        "battle_royal": "👑 BATTLE ROYAL",
    }

    def __init__(self, caller: Union[discord.User, discord.Member],
                 invited: List[Union[discord.User, discord.Member]],
                 match_type: str):
        super().__init__(timeout=BATTLE_TIMEOUT)
        self.caller = caller
        self.invited = invited  # everyone except the caller
        self.match_type = match_type
        self.confirmed: set = set()           # user ids who accepted
        self.all_confirmed: bool = False
        self.declined_by: Optional[Union[discord.User, discord.Member]] = None
        self.message: Optional[discord.Message] = None

        # Caller is auto-confirmed
        self.confirmed.add(caller.id)

        accept_btn = Button(style=discord.ButtonStyle.green, label="Accept",
                            emoji="✅", custom_id="team_confirm_accept")
        accept_btn.callback = self._accept
        self.add_item(accept_btn)

        decline_btn = Button(style=discord.ButtonStyle.gray, label="Decline",
                             emoji="❎", custom_id="team_confirm_decline")
        decline_btn.callback = self._decline
        self.add_item(decline_btn)

    # --- helpers ---
    def _build_embed(self, *, footer_override: Optional[str] = None) -> discord.Embed:
        label = self.MATCH_LABELS.get(self.match_type, "⚔️ BATTLE")
        embed = discord.Embed(
            title=f"`{label}`",
            description=f"{self.caller.mention} is rallying the troops!",
            color=discord.Color.gold(),
        )
        lines: list[str] = []
        all_players = [self.caller] + self.invited
        for p in all_players:
            status = "✅" if p.id in self.confirmed else "⏳"
            tag = " `(host)`" if p.id == self.caller.id else ""
            lines.append(f"{status}  {p.mention}{tag}")
        embed.add_field(name="Participants", value="\n".join(lines), inline=False)
        embed.set_footer(text=footer_override or "Everyone must accept within 60 seconds")
        return embed

    def _disable_all(self):
        for item in self.children:
            if isinstance(item, (discord.ui.Button, discord.ui.Select)):
                item.disabled = True

    # --- callbacks ---
    async def _accept(self, interaction: discord.Interaction):
        uid = interaction.user.id
        # Only invited players can click (caller is already confirmed)
        if uid not in {p.id for p in self.invited}:
            await interaction.response.send_message("You're not part of this match!", ephemeral=True)
            return
        if uid in self.confirmed:
            await interaction.response.send_message("You've already accepted!", ephemeral=True)
            return

        self.confirmed.add(uid)

        # Check if everyone confirmed
        all_ids = {self.caller.id} | {p.id for p in self.invited}
        if self.confirmed >= all_ids:
            self.all_confirmed = True
            self._disable_all()
            embed = self._build_embed(footer_override="All players confirmed — let's go!")
            await interaction.response.edit_message(embed=embed, view=self)
            self.stop()
        else:
            embed = self._build_embed()
            await interaction.response.edit_message(embed=embed, view=self)

    async def _decline(self, interaction: discord.Interaction):
        uid = interaction.user.id
        all_ids = {self.caller.id} | {p.id for p in self.invited}
        if uid not in all_ids:
            await interaction.response.send_message("You're not part of this match!", ephemeral=True)
            return

        self.declined_by = interaction.user
        self._disable_all()
        embed = self._build_embed(footer_override=f"{interaction.user.display_name} declined — match canceled")
        embed.color = discord.Color.dark_gray()
        await interaction.response.edit_message(embed=embed, view=self)
        self.stop()

    async def on_timeout(self):
        if self.message:
            try:
                self._disable_all()
                embed = self._build_embed(footer_override="Confirmation timed out — match canceled")
                embed.color = discord.Color.dark_gray()
                await self.message.edit(embed=embed, view=self)
            except discord.NotFound:
                pass


class CardSelectView(View):
    """A view for selecting a card for battle."""
    def __init__(self, cards: List[dict], user_id: str):
        super().__init__(timeout=CARD_SELECT_TIMEOUT)
        self.cards = cards
        self.user_id = user_id
        self.selected_card = None
        self.message: Optional[discord.Message] = None
        
        try:
            options = []
            for i, card in enumerate(cards):
                moves_count = sum(1 for move in card.get('moves', []) if move)
                options.append(discord.SelectOption(
                    label=f"{card['player_name']} (Lvl {card.get('level', 0)})",
                    description=f"OVR: {card.get('ovr', 0)} | Style: {card.get('style', 'Unknown')} | Moves: {moves_count}/5",
                    value=str(i)
                ))
            
            card_select = Select(placeholder="Choose your wrestler...", options=options)
            card_select.callback = self.select_callback
            self.add_item(card_select)
        except Exception as e:
            logger.error(f"Error creating card select view: {e}")
            logger.error(traceback.format_exc())
    
    async def select_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("This selection isn't for you!", ephemeral=True)
            return
        
        data = interaction.data
        if not data or not isinstance(data, dict):
            return
        values = data.get("values")
        if not values:
            return
        selected_index = int(values[0])
        self.selected_card = self.cards[selected_index]
        
        for item in self.children:
            if isinstance(item, (discord.ui.Button, discord.ui.Select)):
                item.disabled = True
        
        await interaction.response.edit_message(view=self)
        self.stop()
    
    async def on_timeout(self):
        if self.message:
            try:
                await self.message.edit(content="*Card selection timed out.*", view=None)
            except discord.NotFound: pass


class OpenChallengeView(View):
    """A view for handling open battle challenges."""
    def __init__(self, bot, challenger_id: str, interaction: discord.Interaction):
        super().__init__(timeout=60.0)
        self.bot = bot
        self.challenger_id = challenger_id
        self.interaction = interaction
        self.accepted_by = None
        self.accepted_by_user = None
        self.opponent_data = None
        self.message: Optional[discord.Message] = None
        
        accept_button = Button(style=discord.ButtonStyle.gray, 
            label="Accept", 
            emoji="<:claim:1345629396215791616>", 
            custom_id="confirm")
        accept_button.callback = self.confirm_callback
        self.add_item(accept_button)
    
    async def confirm_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) == self.challenger_id:
            await interaction.response.send_message("You can't accept your own challenge!", ephemeral=True)
            return
        
        if self.accepted_by is not None:
            await interaction.response.send_message("Someone has already accepted this challenge!", ephemeral=True)
            return
        
        self.accepted_by = str(interaction.user.id)
        self.accepted_by_user = interaction.user
        
        try:
            from db import db
            self.opponent_data = await db.users.find_one({"user_id": str(interaction.user.id)})
        except Exception as e:
            logger.error(f"Failed to fetch opponent data: {e}")
            self.opponent_data = None
        
        for item in self.children:
            if isinstance(item, (discord.ui.Button, discord.ui.Select)):
                item.disabled = True
        
        await interaction.response.edit_message(content=f"{interaction.user.mention} has accepted the challenge! Preparing for battle...", view=self)
        self.stop()
    
    async def on_timeout(self):
        try:
            if self.message:
                expired_embed = discord.Embed(
                    title="`⏱️ CHALLENGE EXPIRED ⏱️`",
                    description="This open challenge has expired with no takers.",
                    color=discord.Color.dark_gray()
                )
                await self.message.edit(embed=expired_embed, view=None)
                logger.info(f"Open battle challenge by {self.challenger_id} timed out without acceptance")
        except Exception as e:
            logger.error(f"Error in open challenge timeout: {e}")


class Fighter:
    def __init__(self, user: Union[discord.Member, discord.User, Any], card: dict, weapon: Optional[dict] = None, booster: Optional[dict] = None):
        self.user = user
        self.card = card
        self.name = card['player_name']
        self.max_health = 1000
        self.health = self.max_health
        self.stamina = 100
        self.weapon = weapon or random.choice(WEAPONS).copy()
        self.booster = booster or random.choice(BOOSTERS).copy()
        self.booster_used = False
        self.damage_boost = 1.0
        self.critical_chance = 0.08
        self.defense_modifier = 1.0
        self.used_moves: List[int] = []
        self.special_moves_left = 2
        self.rounds_fought = 0
        self.crowd_excitement = 0
        self.momentum = 0
        self.guard_cooldown_remaining = 0
        self.is_guarding = False
        self.afk_counter = 0
        self.match_strategy: Optional[str] = None

        self.current_approach: Optional[str] = None
        self.is_taunting: bool = False
        self.selected_finisher: bool = False
        self.selected_move_index: Union[int, str] = -1
        self.push_pace: bool = False
    def get_moves_by_category(self, category: str) -> List[dict]:
        """Returns a list of moves belonging to a specific category."""
        categorized_moves = []
        for move in self.card.get("moves", []):
            if move and get_move_category(move) == category:
                categorized_moves.append(move)
        return categorized_moves

    def recover_stamina(self):
        base_recovery = random.randint(3, 6)
        
        if self.match_strategy == "Aggressor":
            base_recovery += 2
        
        if self.current_approach == "Rest/Counter":
            base_recovery += random.randint(3, 6)
        
        base_recovery += (self.momentum // 2)
        
        self.stamina = min(100, self.stamina + base_recovery)
        return base_recovery

    def build_crowd_excitement(self, amount):
        self.crowd_excitement = min(100, self.crowd_excitement + amount)

    def adjust_momentum(self, amount: int):
        """Adjusts momentum, keeping it within the 0-5 range."""
        self.momentum = max(0, min(5, self.momentum + amount))


    def penalize_for_inactivity(self):
        self.momentum = max(-5, self.momentum - 2)
        self.crowd_excitement = max(0, self.crowd_excitement - 20)
        self.stamina = max(0, self.stamina - random.randint(10, 20))

    def attack(self, move_index: int, move_data: dict, opponent: "Fighter", environment: dict, is_guarded: bool = False, damage_scale: float = 1.0) -> Tuple[int, bool, bool, int, bool]:
        if move_data.get("name", "").lower() == "inactive":
            return 0, False, False, 0, False

        total_attributes = sum(self.card.get(attr, 0) for attr in ["pow", "tgh", "spd", "cha"])
        move_power_ranges = {0: (10, 16), 1: (12, 18), 2: (14, 20), 3: (16, 22), 4: (24, 32)}
        min_power, max_power = move_power_ranges.get(move_index, (14, 20))
        base_damage = int(total_attributes * random.uniform(min_power, max_power) / 100)
        is_finisher = False
        finisher_mod = 1.0
        if move_index == 4 and self.crowd_excitement >= 100:
            is_finisher = True
            finisher_mod = 1.5
            self.crowd_excitement = 0

        weapon_damage, weapon_used = 0, False
        if self.weapon["uses"] > 0 and random.random() < 0.25:
            weapon_range = self.weapon["damage"]
            weapon_damage = random.randint(*weapon_range)
            if environment.get("effect") == "weapon_damage":
                weapon_damage *= environment.get("multiplier", 1.0)
            self.weapon["uses"] -= 1
            weapon_used = True
        
        crit_chance = self.critical_chance + (0.05 if self.stamina >= 80 else 0) + (0.07 if move_index == 4 else 0)
        critical = random.random() < crit_chance
        crit_mod = 1.15 if critical else 1.0
        total_damage = int((base_damage + weapon_damage) * self.damage_boost * finisher_mod * crit_mod * damage_scale)
        total_damage = int(total_damage * opponent.defense_modifier)

        reflected_damage = 0
        if is_guarded:
            if random.random() < 0.7:
                reflected_damage = int(total_damage * random.uniform(0.25, 0.30))
                total_damage = 0
            else:
                total_damage = int(total_damage * 0.5)

        return total_damage, critical, weapon_used, reflected_damage, is_finisher

    def use_booster(self):
        if self.booster_used:
            return "Booster already used!", False
        
        self.booster_used = True
        effect, amount, name = self.booster["effect"], self.booster["amount"], self.booster["name"]
        msg = f"**{self.name}** uses **{name}**!"
        
        if effect == "damage_boost": self.damage_boost = amount
        elif effect == "heal": self.health = min(self.max_health, self.health + random.randint(*amount))
        elif effect == "stamina_boost": self.stamina = min(100, self.stamina + random.randint(*amount))
        elif effect == "critical_boost": self.critical_chance += amount
        elif effect == "defense_boost": self.defense_modifier = amount
        
        return msg, True

def check_card_eligibility(card: dict) -> bool:
    """Check if a card has all required moves trained"""
    if "moves" not in card:
        return False
        
    moves = card.get("moves", [])
    if len(moves) != 5 or any(move is None for move in moves):
        return False
        
    return True
