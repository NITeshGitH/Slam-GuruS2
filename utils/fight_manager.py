# import random
# from dataclasses import dataclass, field
# from enum import Enum
# from typing import Dict, Optional, List
# import discord
# from config import users_collection

# # Add this at the top level of the file
# active_battles: List[str] = []  # To track active battles

# class AttackMove(Enum):
#     PUNCH = ("Punch", 0.4, 0.6, "A basic punch attack using power!")
#     KICK = ("Kick", 0.3, 0.7, "A powerful kick using toughness!")
#     CLOSELINE = ("Closeline", 0.4, 0.6, "Classic wrestling move using speed!")
#     SIGNATURE = ("Signature Move", 0.3, 0.7, "Your signature attack using charisma!")
#     ELBOWDROP = ("Elbow Drop", 0.2, 0.8, "A high-flying elbow attack using toughness!"),
#     SUPERKICK = ("Superkick", 0.3, 0.9, "A devastating kick using speed and precision!"),
#     CHOKESLAM = ("Chokeslam", 0.4, 0.7, "A crushing slam using power and toughness!")
#     FINISHER = ("Finisher", 0.5, 0.9, "Time to end this with pure power!")

# class PowerUpType(Enum):
#     STEEL_CHAIR = "Steel Chair"
#     BRASS_KNUCKLES = "Brass Knuckles"
#     BARBED_WIRE_BASEBALL = "Barbed Wire Baseball"
#     PROTECTIVE_GEAR = "Protective Gear"
#     SMOKE_BOMB = "Smoke Bomb"
#     RING_ESCAPE = "Ring Escape"
#     ENERGY_DRINK = "Energy Drink"
#     RECOVERY_SPRAY = "Recovery Spray"

# @dataclass
# class Effect:
#     type: str
#     value: float
#     duration: int
#     description: str

# class PowerUpEffect:
#     # Offensive Power-ups
#     STEEL_CHAIR = Effect("damage_boost", 1.25, 1, "Increases attack damage by 25% for the next turn")
#     BRASS_KNUCKLES = Effect("critical_hit", 2.0, 1, "Guarantees a critical hit (2x damage)")
#     BARBED_WIRE_BASEBALL = Effect("damage_boost", 1.1, 3, "Increases attack damage by 10% for 3 turns")
    
#     # Defensive Power-ups
#     PROTECTIVE_GEAR = Effect("damage_reduction", 0.5, 2, "Reduces incoming damage by 50% for 2 turns")
#     SMOKE_BOMB = Effect("dodge", 1.0, 1, "Opponent misses their next turn")
#     RING_ESCAPE = Effect("invulnerable", 1.0, 1, "Avoid the next attack entirely")
    
#     # Recovery Power-ups
#     ENERGY_DRINK = Effect("heal", 20, 1, "Instantly restore 20 HP")
#     RECOVERY_SPRAY = Effect("heal_over_time", 10, 3, "Restore 10 HP per turn for 3 turns")

# @dataclass
# class FighterState:
#     user_id: str
#     card: dict
#     current_health: int = 500
#     max_health: int = 500
#     finisher_count: int = 2
#     moves_since_finisher: int = 0
#     power_ups: Dict[PowerUpType, int] = field(default_factory=lambda: {
#         PowerUpType.STEEL_CHAIR: 2,
#         PowerUpType.ENERGY_DRINK: 2
#     })
#     active_effects: list = field(default_factory=list)
#     damage_dealt: int = 0
#     critical_hits: int = 0
#     health_restored: int = 0
#     last_move: Optional[AttackMove] = None
#     dodge_chance: float = field(default_factory=lambda: random.uniform(0.1, 0.2))  # 10-20% dodge chance
#     highlights: list = field(default_factory=list)

#     def add_highlight(self, round_num: int, description: str):
#         self.highlights.append({
#             "round": round_num,
#             "description": description
#         })

# class FightManager:
#     def __init__(self, challenger: FighterState, opponent: FighterState):
#         self.challenger = challenger
#         self.opponent = opponent
#         self.round = 1
#         self.is_finished = False
        
#         # Add fighters to active battles
#         active_battles.extend([challenger.user_id, opponent.user_id])
        
#     def get_health_bar(self, fighter: FighterState, length: int = 20) -> str:
#         health_percent = fighter.current_health / fighter.max_health
#         filled = int(length * health_percent)
#         empty = length - filled
#         return f"[{'█' * filled}{'-' * empty}] ({fighter.current_health}/{fighter.max_health})"
    
#     async def process_attack(self, attacker: FighterState, defender: FighterState, move: AttackMove) -> dict:
#         try:
#             # Check for dodge (except Finisher)
#             if move != AttackMove.FINISHER and random.random() < defender.dodge_chance:
#                 return {
#                     "move": move.value[0],
#                     "damage": 0,
#                     "dodged": True,
#                     "message": f"{defender.card['player_name']} dodged the attack!"
#                 }

#             # Calculate base damage based on move type and stats
#             if move == AttackMove.PUNCH:
#                 stat = attacker.card['pow']
#                 min_dmg, max_dmg = move.value[1], move.value[2]
#             elif move == AttackMove.KICK:
#                 stat = attacker.card['tgh']
#                 min_dmg, max_dmg = move.value[1], move.value[2]
#             elif move == AttackMove.CLOSELINE:
#                 stat = attacker.card['spd']
#                 min_dmg, max_dmg = move.value[1], move.value[2]
#             elif move == AttackMove.SIGNATURE:
#                 stat = attacker.card['cha']
#                 min_dmg, max_dmg = move.value[1], move.value[2]
#             elif move == AttackMove.ELBOWDROP:
#                 stat = attacker.card['tgh']
#                 min_dmg, max_dmg = move.value[1], move.value[2]
#             elif move == AttackMove.SUPERKICK:
#                 stat = attacker.card['spd']
#                 min_dmg, max_dmg = move.value[1], move.value[2]
#             elif move == AttackMove.CHOKESLAM:
#                 stat = attacker.card['cha']
#                 min_dmg, max_dmg = move.value[1], move.value[2]
#             else:  # Finisher
#                 stat = attacker.card['pow']
#                 min_dmg, max_dmg = move.value[1], move.value[2]
#                 attacker.finisher_count -= 1
#                 attacker.moves_since_finisher = 0

#             base_damage = random.randint(int(min_dmg * stat), int(max_dmg * stat))

#             # Apply power-up effects
#             final_damage = base_damage
#             for effect in attacker.active_effects:
#                 if effect.type == "damage_boost":
#                     final_damage = int(final_damage * effect.value)

#             # Apply defender's effects
#             for effect in defender.active_effects:
#                 if effect.type == "damage_reduction":
#                     final_damage = int(final_damage * effect.value)

#             # Apply damage
#             defender.current_health = max(0, defender.current_health - final_damage)

#             return {
#                 "move": move.value[0],
#                 "damage": final_damage,
#                 "dodged": False,
#                 "message": move.value[3]
#             }
#         except Exception as e:
#             logger.error(f"Error processing attack: {e}", exc_info=True)
#             return {
#                 "move": move.value[0] if move else "Unknown",
#                 "damage": 0,
#                 "dodged": False,
#                 "message": "Error processing move!"
#             }
    
#     async def use_power_up(self, user: FighterState, power_up: PowerUpType) -> dict:
#         if power_up not in user.power_ups or user.power_ups[power_up] <= 0:
#             return {"success": False, "message": "Power-up not available!"}
        
#         # Reduce power-up uses
#         user.power_ups[power_up] -= 1
        
#         effect = getattr(PowerUpEffect, power_up.name)
#         if effect.type == "heal":
#             user.current_health = min(user.max_health, user.current_health + effect.value)
#             return {
#                 "success": True,
#                 "message": f"Used {power_up.value}! Restored {effect.value} HP!",
#                 "health_bar": self.get_health_bar(user)
#             }
#         else:
#             user.active_effects.append(effect)
#             return {
#                 "success": True,
#                 "message": f"Used {power_up.value}! {effect.description}",
#                 "health_bar": self.get_health_bar(user)
#             }

#     async def create_battle_status_embed(self) -> discord.Embed:
#         embed = discord.Embed(
#             title="⚔️ WWE Battle ⚔️",
#             description=f"Round {self.round}",
#             color=discord.Color.gold()
#         )
        
#         # Challenger info
#         embed.add_field(
#             name=f"🔵 {self.challenger.card['player_name']}",
#             value=(
#                 f"Health: {self.get_health_bar(self.challenger)}\n"
#                 f"Finisher Uses: {self.challenger.finisher_count}\n"
#                 f"Steel Chair: {self.challenger.power_ups[PowerUpType.STEEL_CHAIR]}\n"
#                 f"Energy Drink: {self.challenger.power_ups[PowerUpType.ENERGY_DRINK]}\n"
#                 f"Active Effects: {', '.join(e.description for e in self.challenger.active_effects) or 'None'}"
#             ),
#             inline=False
#         )
        
#         # Opponent info
#         embed.add_field(
#             name=f"🔴 {self.opponent.card['player_name']}",
#             value=f"Health: {self.get_health_bar(self.opponent)}\n"
#                   f"Active Effects: {', '.join(e.description for e in self.opponent.active_effects) or 'None'}",
#             inline=False
#         )
        
#         # Last moves
#         if self.challenger.last_move:
#             embed.add_field(
#                 name="Last Moves",
#                 value=f"🔵: {self.challenger.last_move.value[0]}\n"
#                       f"🔴: {self.opponent.last_move.value[0] if self.opponent.last_move else 'Waiting...'}",
#                 inline=False
#             )
        
#         return embed

#     async def process_round(self, challenger_move: AttackMove, opponent_move: AttackMove) -> dict:
#         # Process effects that happen at start of round
#         self.process_start_round_effects()
        
#         # Process moves
#         challenger_result = await self.process_attack(self.challenger, self.opponent, challenger_move)
#         opponent_result = await self.process_attack(self.opponent, self.challenger, opponent_move)
        
#         # Update last moves
#         self.challenger.last_move = challenger_move
#         self.opponent.last_move = opponent_move
        
#         # Process end of round effects
#         self.process_end_round_effects()
        
#         self.round += 1
        
#         return {
#             "challenger": challenger_result,
#             "opponent": opponent_result,
#             "round": self.round
#         }

#     def process_start_round_effects(self):
#         # Process effects that happen at start of round
#         for fighter in [self.challenger, self.opponent]:
#             for effect in fighter.active_effects[:]:
#                 if effect.type == "heal_over_time":
#                     fighter.current_health = min(
#                         fighter.max_health,
#                         fighter.current_health + effect.value
#                     )
#                 effect.duration -= 1
#                 if effect.duration <= 0:
#                     fighter.active_effects.remove(effect)

#     def process_end_round_effects(self):
#         # Check for battle end
#         if self.challenger.current_health <= 0 or self.opponent.current_health <= 0:
#             self.is_finished = True

#     async def handle_battle_completion(self, interaction: discord.Interaction, result: dict):
#         winner_id = result['winner'].user_id if result['winner'] else None
        
#         # Remove from active battles
#         active_battles.remove(result['challenger'].user_id)
#         active_battles.remove(result['opponent'].user_id)
        
#         # Calculate and distribute rewards
#         if winner_id:
#             # Winner gets 5,000 coins
#             await users_collection.update_one(
#                 {"user_id": winner_id},
#                 {"$inc": {
#                     "balance": 5000,
#                     "battles_won": 1
#                 }}
#             )
#             # Loser gets 2,000 coins
#             loser_id = result['challenger'].user_id if winner_id == result['opponent'].user_id else result['opponent'].user_id
#             await users_collection.update_one(
#                 {"user_id": loser_id},
#                 {"$inc": {
#                     "balance": 2000,
#                     "battles_lost": 1
#                 }}
#             )
#         else:
#             # Tie - both get 1,500 coins
#             await users_collection.update_many(
#                 {"user_id": {"$in": [result['challenger'].user_id, result['opponent'].user_id]}},
#                 {"$inc": {
#                     "balance": 1500,
#                     "battles_tied": 1
#                 }}
#             )