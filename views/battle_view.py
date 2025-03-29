# import discord
# from discord.ui import Button, View
# from config import users_collection
# from utils.fight_manager import FightManager, FighterState, AttackMove, PowerUpType
# import random

# class BattleAcceptView(View):
#     def __init__(self, challenger, opponent):
#         super().__init__(timeout=60.0)
#         self.challenger = challenger
#         self.opponent = opponent
#         self.accepted = False
#         self.last_interaction = None

#     @discord.ui.button(label="Accept Battle", style=discord.ButtonStyle.green)
#     async def accept_button(self, interaction: discord.Interaction, button: Button):
#         if interaction.user.id == self.challenger.id:
#             await interaction.response.send_message("You can't accept your own battle challenge!", ephemeral=True)
#             return
        
#         self.accepted = True
#         self.last_interaction = interaction
#         button.disabled = True
#         await interaction.response.edit_message(view=self)
#         self.stop()

#     async def on_timeout(self):
#         if not self.accepted:
#             await self.message.edit(content="Battle request timed out!", view=None)

# class BattleMoveView(discord.ui.View):
#     def __init__(self, fight_manager: FightManager, fighter_state: FighterState):
#         super().__init__(timeout=30)
#         self.fight_manager = fight_manager
#         self.fighter_state = fighter_state
#         self.selected_move = None
#         self.setup_buttons()
    
#     async def interaction_check(self, interaction: discord.Interaction) -> bool:
#         return str(interaction.user.id) == self.fighter_state.user_id

#     @discord.ui.button(label="👊 Punch", custom_id="punch", style=discord.ButtonStyle.primary, row=0)
#     async def punch_button(self, interaction: discord.Interaction, button: discord.ui.Button):
#         await self.handle_move(interaction, AttackMove.PUNCH)

#     @discord.ui.button(label="🦵 Kick", custom_id="kick", style=discord.ButtonStyle.primary, row=0)
#     async def kick_button(self, interaction: discord.Interaction, button: discord.ui.Button):
#         await self.handle_move(interaction, AttackMove.KICK)

#     @discord.ui.button(label="💫 Closeline", custom_id="closeline", style=discord.ButtonStyle.primary, row=0)
#     async def closeline_button(self, interaction: discord.Interaction, button: discord.ui.Button):
#         await self.handle_move(interaction, AttackMove.CLOSELINE)

#     @discord.ui.button(label="⭐ Signature", custom_id="signature", style=discord.ButtonStyle.danger, row=0)
#     async def signature_button(self, interaction: discord.Interaction, button: discord.ui.Button):
#         await self.handle_move(interaction, AttackMove.SIGNATURE)

#     @discord.ui.button(label="🔥 Finisher", custom_id="finisher", style=discord.ButtonStyle.danger, row=1)
#     async def finisher_button(self, interaction: discord.Interaction, button: discord.ui.Button):
#         if self.fighter_state.finisher_count > 0 and self.fighter_state.moves_since_finisher >= 3:
#             await self.handle_move(interaction, AttackMove.FINISHER)
#         else:
#             await interaction.response.send_message(
#                 "You can't use Finisher yet! Need 3 moves between uses.",
#                 ephemeral=True
#             )

#     @discord.ui.button(label="🪑 Steel Chair", custom_id="steel_chair", style=discord.ButtonStyle.secondary, row=2)
#     async def steel_chair_button(self, interaction: discord.Interaction, button: discord.ui.Button):
#         if self.fighter_state.power_ups[PowerUpType.STEEL_CHAIR] > 0:
#             result = await self.fight_manager.use_power_up(self.fighter_state, PowerUpType.STEEL_CHAIR)
#             if result["success"]:
#                 button.disabled = True
#                 await interaction.response.edit_message(
#                     content=result["message"],
#                     view=self
#                 )
#             else:
#                 await interaction.response.send_message(result["message"], ephemeral=True)
#         else:
#             await interaction.response.send_message("No Steel Chair uses remaining!", ephemeral=True)

#     @discord.ui.button(label="🥤 Energy Drink", custom_id="energy_drink", style=discord.ButtonStyle.secondary, row=2)
#     async def energy_drink_button(self, interaction: discord.Interaction, button: discord.ui.Button):
#         if self.fighter_state.power_ups[PowerUpType.ENERGY_DRINK] > 0:
#             if self.fighter_state.current_health >= self.fighter_state.max_health:
#                 await interaction.response.send_message("Your health is already full!", ephemeral=True)
#                 return

#             result = await self.fight_manager.use_power_up(self.fighter_state, PowerUpType.ENERGY_DRINK)
#             if result["success"]:
#                 button.disabled = True
#                 await interaction.response.edit_message(
#                     content=result["message"],
#                     view=self
#                 )
#             else:
#                 await interaction.response.send_message(result["message"], ephemeral=True)
#         else:
#             await interaction.response.send_message("No Energy Drink uses remaining!", ephemeral=True)

#     async def handle_move(self, interaction: discord.Interaction, move: AttackMove):
#         self.selected_move = move
        
#         # Create feedback embed
#         embed = discord.Embed(
#             title="Move Selected!",
#             description=f"You chose **{move.value[0]}**!",
#             color=discord.Color.green()
#         )
        
#         # Add damage range info based on move type
#         # (Add your damage calculation logic here)

#         await interaction.response.edit_message(embed=embed, view=self)
