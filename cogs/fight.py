# import discord
# from discord import app_commands
# from discord.ext import commands
# from config import users_collection
# from views.battle_view import BattleAcceptView, BattleMoveView
# from utils.fight_manager import FighterState, FightManager, AttackMove, PowerUpType, active_battles
# from utils.activity import update_user_activity
# from typing import Optional

# class Fight(commands.Cog):
#     def __init__(self, bot: commands.Bot):
#         self.bot = bot
#         self.active_battles = set()  # Track active battles

#     @app_commands.command(name="fight", description="Challenge another user to a battle")
#     async def fight(self, interaction: discord.Interaction, opponent: discord.User = None):
#         challenger = interaction.user
#         challenger_id = str(challenger.id)

#         # Check if challenger is already in a battle
#         if challenger_id in self.active_battles:
#             await interaction.response.send_message(
#                 "You are already in an active battle! Please finish your current battle first.",
#                 ephemeral=True
#             )
#             return

#         if opponent:
#             opponent_id = str(opponent.id)
#             # Check if opponent is already in a battle
#             if opponent_id in self.active_battles:
#                 await interaction.response.send_message(
#                     f"{opponent.name} is already in an active battle! Please wait for them to finish.",
#                     ephemeral=True
#                 )
#                 return

#             if opponent.id == challenger.id:
#                 await interaction.response.send_message("You can't battle yourself!", ephemeral=True)
#                 return

#         # Get challenger's data
#         challenger_data = await users_collection.find_one({"user_id": challenger_id})

#         # Check if the challenger has selected cards
#         selected_cards = challenger_data.get("selected_cards", [])
#         if len(selected_cards) < 3:
#             await interaction.response.send_message(
#                 f"{challenger.mention}, you need to select 3 unique cards first! Use the `/select` command to create your team.",
#                 ephemeral=True
#             )
#             return

#         # Get opponent's data (if specified)
#         opponent_data = None
#         if opponent:
#             opponent_data = await users_collection.find_one({"user_id": opponent_id})

#             # Check if the opponent has selected cards
#             opponent_selected_cards = opponent_data.get("selected_cards", [])
#             if len(opponent_selected_cards) < 3:
#                 await interaction.response.send_message(
#                     f"{opponent.mention}, you need to select 3 unique cards first! Use the `/select` command to create your team.",
#                     ephemeral=True
#                 )
#                 return

#         # Add challenger to active battles
#         self.active_battles.add(challenger_id)

#         try:
#             # Initial response
#             await interaction.response.send_message(
#                 f"🎮 Preparing battle{'...' if not opponent else f' between {challenger.mention} and {opponent.mention}...'}"
#             )

#             # If no opponent specified, wait for someone to accept
#             if not opponent:
#                 battle_msg = await interaction.channel.send("⚔️ Open Challenge! Anyone can accept this battle in the next 60 seconds!")
#                 accept_view = BattleAcceptView(challenger, None)
#                 accept_view.message = battle_msg
#                 await battle_msg.edit(view=accept_view)

#                 await accept_view.wait()
#                 if not accept_view.accepted:
#                     self.active_battles.remove(challenger_id)  # Remove from active battles if no one accepts
#                     return

#                 opponent = accept_view.last_interaction.user
#                 opponent_id = str(opponent.id)

#                 # Check if accepting user is already in a battle
#                 if opponent_id in self.active_battles:
#                     await interaction.channel.send(
#                         f"{opponent.name} is already in an active battle! The challenge has been cancelled.",
#                         ephemeral=True
#                     )
#                     self.active_battles.remove(challenger_id)
#                     return

#                 # Add opponent to active battles
#                 self.active_battles.add(opponent_id)
#                 opponent_data = await users_collection.find_one({"user_id": opponent_id})

#             # Ask challenger to choose their card
#             await interaction.channel.send(f"{challenger.mention}, please choose your card from your selected cards: {selected_cards}")
#             challenger_card = await self.get_card_choice(challenger, selected_cards)

#             # Ask opponent to choose their card
#             await interaction.channel.send(f"{opponent.mention}, please choose your card from your selected cards: {opponent_data['selected_cards']}")
#             opponent_card = await self.get_card_choice(opponent, opponent_data['selected_cards'])

#             # Handle battle logic here (you can call your existing battle handling function)
#             battle_result = await self.handle_battle(interaction, challenger, opponent, challenger_card, opponent_card)
#             if not battle_result:
#                 # Remove both users from active battles if battle fails
#                 self.active_battles.remove(challenger_id)
#                 self.active_battles.remove(opponent_id)
#                 return

#             # Send battle results
#             await self.send_battle_results(interaction.channel, battle_result)

#         finally:
#             # Always remove users from active battles when battle ends
#             if challenger_id in self.active_battles:
#                 self.active_battles.remove(challenger_id)
#             if opponent and opponent_id in self.active_battles:
#                 self.active_battles.remove(opponent_id)

#     async def handle_battle(self, interaction, challenger, opponent, challenger_card, opponent_card):
#         try:
#             # Initialize fight states
#             challenger_state = FighterState(
#                 user_id=str(challenger.id),
#                 card=challenger_card,
#                 current_health=500,
#                 max_health=500,
#                 power_ups={
#                     PowerUpType.STEEL_CHAIR: 1,
#                     PowerUpType.ENERGY_DRINK: 2,
#                 },
#                 active_effects=[]
#             )
            
#             opponent_state = FighterState(
#                 user_id=str(opponent.id),
#                 card=opponent_card,
#                 current_health=500,
#                 max_health=500,
#                 power_ups={
#                     PowerUpType.STEEL_CHAIR: 1,
#                     PowerUpType.ENERGY_DRINK: 2,
#                 },
#                 active_effects=[]
#             )
            
#             fight_manager = FightManager(challenger_state, opponent_state)
            
#             # Create battle status message in channel
#             status_embed = await fight_manager.create_battle_status_embed()
#             status_message = await interaction.channel.send(embed=status_embed)
            
#             # Main battle loop
#             while not fight_manager.is_finished:
#                 # Get moves from both fighters in DMs
#                 challenger_move = await get_fighter_move(challenger, fight_manager, challenger_state, interaction)
#                 opponent_move = await get_fighter_move(opponent, fight_manager, opponent_state, interaction)
                
#                 # Process moves and update health
#                 results = await process_round(fight_manager, challenger_move, opponent_move)
                
#                 # Update battle status in channel
#                 await update_battle_status(status_message, fight_manager, results)
                
#                 # Check for winner
#                 if challenger_state.current_health <= 0 or opponent_state.current_health <= 0:
#                     fight_manager.is_finished = True
            
#             return create_battle_results(fight_manager)
            
#         except Exception as e:
#             await interaction.channel.send(
#                 "An error occurred during the battle. The battle has been cancelled.",
#                 delete_after=10
#             )
#             return None
#     async def send_battle_results(self, channel, battle_result):
#         # Calculate rewards
#         winner_reward = 5000  # Base reward
#         bonus_multiplier = min(result['rounds'] / 5, 2.0)  # Longer battles = bigger bonus, max 2x
#         final_reward = int(winner_reward * bonus_multiplier)
        
#         embed = discord.Embed(
#             title="🏆 Battle Results 🏆",
#             color=discord.Color.gold()
#         )
        
#         # Add battle summary
#         if result['winner']:
#             winner = result['winner']
#             winner_card = winner.card
            
#             embed.description = f"**Winner: {winner_card['player_name']}**\n"
#             embed.description += f"Reward: {final_reward:,} coins\n"
#             embed.description += f"Battle Length: {result['rounds']} rounds"
            
#             # Update winner's balance in database
#             await users_collection.update_one(
#                 {"user_id": winner.user_id},
#                 {"$inc": {"balance": final_reward, "battles_won": 1}}
#             )
            
#             # Update loser's stats
#             loser_id = result['challenger'].user_id if winner == result['opponent'] else result['opponent'].user_id
#             await users_collection.update_one(
#                 {"user_id": loser_id},
#                 {"$inc": {"battles_lost": 1}}
#             )
#         else:
#             embed.description = "**Battle ended in a tie!**\n"
#             embed.description += f"Battle Length: {result['rounds']} rounds"
            
#             # Give smaller reward to both players for a tie
#             tie_reward = int(winner_reward * 0.3)
#             await users_collection.update_many(
#                 {"user_id": {"$in": [result['challenger'].user_id, result['opponent'].user_id]}},
#                 {"$inc": {"balance": tie_reward, "battles_tied": 1}}
#             )
        
#         # Add final health bars
#         embed.add_field(
#             name=f"🔵 {result['challenger_card']['player_name']}",
#             value=result['final_health']['challenger'],
#             inline=False
#         )
#         embed.add_field(
#             name=f"🔴 {result['opponent_card']['player_name']}",
#             value=result['final_health']['opponent'],
#             inline=False
#         )
        
#         # Add battle highlights
#         if result.get('highlights'):
#             highlight_text = "\n".join([
#                 f"• Round {highlight['round']}: {highlight['description']}"
#                 for highlight in result['highlights'][-3:]  # Show last 3 highlights
#             ])
#             embed.add_field(
#                 name="Battle Highlights",
#                 value=highlight_text or "No highlights available",
#                 inline=False
#             )
        
#         # Add battle statistics
#         stats = discord.Embed(
#             title="Battle Statistics",
#             color=discord.Color.blue()
#         )
        
#         for fighter in ['challenger', 'opponent']:
#             fighter_data = result[fighter]
#             card_data = result[f'{fighter}_card']
            
#             stats.add_field(
#                 name=f"{'🔵' if fighter == 'challenger' else '🔴'} {card_data['player_name']}",
#                 value=(
#                     f"Power-ups Used: {sum(1 for p in fighter_data.power_ups.values() if p == 0)}\n"
#                     f"Damage Dealt: {fighter_data.damage_dealt:,}\n"
#                     f"Critical Hits: {fighter_data.critical_hits}\n"
#                     f"Health Restored: {fighter_data.health_restored:,}"
#                 ),
#                 inline=True
#             )
        
#         await channel.send(embeds=[embed, stats])

#     async def get_fighter_move(
#         user: discord.User,
#         fight_manager: FightManager,
#         fighter_state: FighterState,
#         interaction: discord.Interaction
#     ) -> Optional[AttackMove]:
#         try:
#             # Create and send move selection view in DM
#             view = BattleMoveView(fight_manager, fighter_state)
            
#             # Send move options to user's DM
#             await user.send(
#                 "Choose your move!",
#                 view=view
#             )
            
#             # Wait for button interaction
#             await view.wait()
#             return view.selected_move
            
#         except discord.Forbidden:
#             await interaction.channel.send(
#                 f"❌ {user.mention} I couldn't send you a DM! Please enable DMs from server members."
#             )
#             return None

#     async def update_battle_status(
#         message: discord.Message,
#         fight_manager: FightManager,
#         results: dict
#     ):
#         # Create updated embed
#         embed = await fight_manager.create_battle_status_embed()
        
#         # Add round results if available
#         if results.get("challenger") and results.get("opponent"):
#             embed.add_field(
#                 name="Round Results",
#                 value=(
#                     f"🔵 {results['challenger']['message']} "
#                     f"({results['challenger']['damage']} damage)\n"
#                     f"🔴 {results['opponent']['message']} "
#                     f"({results['opponent']['damage']} damage)"
#                 ),
#                 inline=False
#             )
        
#         await message.edit(embed=embed)

#     def create_battle_results(fight_manager: FightManager) -> dict:
#         # Determine winner
#         challenger_won = fight_manager.challenger.current_health > 0
#         opponent_won = fight_manager.opponent.current_health > 0
        
#         # Create detailed results
#         results = {
#             "challenger": fight_manager.challenger,
#             "opponent": fight_manager.opponent,
#             "challenger_card": fight_manager.challenger.card,
#             "opponent_card": fight_manager.opponent.card,
#             "rounds": fight_manager.round - 1,
#             "final_health": {
#                 "challenger": fight_manager.get_health_bar(fight_manager.challenger),
#                 "opponent": fight_manager.get_health_bar(fight_manager.opponent)
#             }
#         }
        
#         # Determine winner
#         if challenger_won and not opponent_won:
#             results["winner"] = fight_manager.challenger
#         elif opponent_won and not challenger_won:
#             results["winner"] = fight_manager.opponent
#         else:
#             results["winner"] = None  # It's a tie
            
#         return results

#     async def process_round(fight_manager: FightManager, challenger_move: AttackMove, opponent_move: AttackMove):
#         return await fight_manager.process_round(challenger_move, opponent_move)

#     async def create_battle_status_embed(fight_manager: FightManager) -> discord.Embed:
#         return await fight_manager.create_battle_status_embed()

#     async def handle_battle_completion(interaction: discord.Interaction, result: dict):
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

#     async def get_card_choice(self, user: discord.User, cards: list) -> str:
#         # Implement the logic to handle card selection
#         # This is a placeholder and should be replaced with actual implementation
#         return cards[0]  # Placeholder return, actual implementation needed

# async def setup(bot):
#     await bot.add_cog(Fight(bot))
