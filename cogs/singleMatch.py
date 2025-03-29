# import discord
# from discord import app_commands
# from discord.ext import commands
# from config import users_collection
# import random
# from discord.ui import View, Select, Button
# import asyncio

# # Constants
# MAX_HEALTH = 500
# MIN_DAMAGE = 20
# MAX_DAMAGE = 50
# CRITICAL_HIT_CHANCE = 0.1

# # Add these lists for move commentary
# ATTACK_MOVES = [
#     "hits a devastating {move}",
#     "connects with a powerful {move}",
#     "surprises with a quick {move}",
#     "executes a perfect {move}",
#     "brings down the house with a {move}"
# ]

# SIGNATURE_MOVES = {
#     "Roman Reigns": ["Superman Punch", "Spear"],
#     "John Cena": ["Five Knuckle Shuffle", "Attitude Adjustment"],
#     "Randy Orton": ["RKO", "Punt Kick"],
#     "Seth Rollins": ["Curb Stomp", "Pedigree"],
#     "Edge": ["Spear", "Edge-O-Matic"],
#     # Add more wrestlers and their signature moves
# }

# BASIC_MOVES = [
#     "Suplex", "Body Slam", "Dropkick", "Clothesline", "Elbow Drop",
#     "Superkick", "DDT", "Neckbreaker", "Powerslam", "Flying Crossbody"
# ]

# COMMENTARY_LINES = [
#     "OH MY GOD! What a move!",
#     "This is absolutely incredible!",
#     "We've never seen anything like this!",
#     "This could be it!",
#     "The momentum has shifted!",
#     "What a devastating combination!",
#     "This crowd is going crazy!",
#     "This is what WWE is all about!",
# ]

# class CardSelectionView(View):
#     def __init__(self, cards):
#         super().__init__(timeout=60)
#         self.selected_card = None
        
#         # Create card selection dropdown
#         select = Select(
#             placeholder="Choose your card for battle",
#             options=[
#                 discord.SelectOption(
#                     label=f"{card['player_name']} ({card['card_type']})",
#                     description=f"OVR: {card['ovr']} | POW: {card['pow']} | SPD: {card['spd']}",
#                     value=str(i)
#                 ) for i, card in enumerate(cards)
#             ]
#         )
        
#         async def select_callback(interaction: discord.Interaction):
#             self.selected_card = cards[int(select.values[0])]
#             await interaction.response.send_message(
#                 f"You selected {self.selected_card['player_name']}!", 
#                 ephemeral=True
#             )
#             self.stop()
        
#         select.callback = select_callback
#         self.add_item(select)

# class OpenChallengeView(View):
#     def __init__(self, challenger, challenger_cards, active_battles):
#         super().__init__(timeout=60)
#         self.challenger = challenger
#         self.challenger_cards = challenger_cards
#         self.active_battles = active_battles
#         self.accepted = False
#         self.opponent = None

#     @discord.ui.button(style=discord.ButtonStyle.gray, emoji="<:accept:1333747407288008714>")
#     async def accept_button(self, interaction: discord.Interaction, button: Button):
#         if interaction.user.id == self.challenger.id:
#             await interaction.response.send_message("You can't accept your own challenge!", ephemeral=True)
#             return

#         if str(interaction.user.id) in self.active_battles:
#             await interaction.response.send_message("You are already in a battle!", ephemeral=True)
#             return

#         # Check if accepter has required cards
#         accepter_data = await users_collection.find_one({"user_id": str(interaction.user.id)})
#         if not accepter_data or len(accepter_data.get("selected_cards", [])) < 3:
#             await interaction.response.send_message(
#                 "You need 3 cards in your team to accept this challenge!",
#                 ephemeral=True
#             )
#             return

#         self.accepted = True
#         self.opponent = interaction.user
#         button.disabled = True
#         await interaction.response.edit_message(content=f"✅ {self.opponent.mention} accepted {self.challenger.mention}'s challenge!",view=None)
#         self.stop()

# class DirectChallengeView(View):
#     def __init__(self, challenger, opponent):
#         super().__init__(timeout=60)
#         self.challenger = challenger
#         self.opponent = opponent
#         self.accepted = False
#         self.message = None
#     @discord.ui.button(style=discord.ButtonStyle.gray, emoji="<:accept:1333747407288008714>")
#     async def accept_button(self, interaction: discord.Interaction, button: Button):
#         if interaction.user != self.opponent:
#             await interaction.response.send_message("This challenge isn't for you!", ephemeral=True)
#             return
        
#         self.accepted = True
#         await interaction.response.edit_message(content=f"✅ {self.opponent.mention} accepted {self.challenger.mention}'s challenge!",view=None)
#         self.stop()

#     @discord.ui.button(style=discord.ButtonStyle.gray, emoji="<:cancel:1333747437038342144>")
#     async def decline_button(self, interaction: discord.Interaction, button: Button):
#         if interaction.user != self.opponent:
#             await interaction.response.send_message("This challenge isn't for you!", ephemeral=True)
#             return
#         await interaction.response.edit_message(content=f"❌ {self.opponent.mention} declined {self.challenger.mention}'s challenge.",view=None)
#         self.stop()
#     async def on_timeout(self):
#         if self.message:
#             await self.message.edit(
#                 content=f"⏰ Challenge timed out. {self.opponent.mention} didn't respond to {self.challenger.mention}'s challenge.",
#                 view=None
#             )
# class SingleMatch(commands.Cog):
#     def __init__(self, bot: commands.Bot):
#         self.bot = bot
#         self.active_battles = set()
#         self.channel_battles = {}

#     @app_commands.command(name="single_match", description="Challenge another player to a match")
#     async def fight(self, interaction: discord.Interaction, opponent: discord.User = None):
#         channel_id = str(interaction.channel_id)
        
#         # Initial validations
#         if not await self.validate_challenge(interaction, str(interaction.user.id), opponent, channel_id):
#             return

#         challenger = interaction.user
#         challenger_cards = await self.get_player_cards(str(challenger.id))
        
#         try:
#             if opponent:
#                 # Handle direct challenge
#                 if not await self.handle_direct_challenge(interaction, challenger, opponent, str(challenger.id), channel_id):
#                     return
#             else:
#                 # Handle open challenge
#                 opponent = await self.handle_open_challenge(interaction, challenger, challenger_cards, channel_id)
#                 if not opponent:
#                     return

#             # Get cards for battle
#             opponent_cards = await self.get_player_cards(str(opponent.id))
#             challenger_card, opponent_card = await self.handle_card_selection({
#                 challenger: challenger_cards,
#                 opponent: opponent_cards
#             })

#             if not challenger_card or not opponent_card:
#                 await interaction.channel.send("🚫 Battle cancelled due to card selection issues")
#                 return

#             # Run battle
#             await self.simulate_battle(interaction, challenger, opponent, challenger_card, opponent_card)

#         finally:
#             # Cleanup
#             self.cleanup_battle(channel_id, str(challenger.id), str(opponent.id) if opponent else None)

#     async def validate_challenge(self, interaction, challenger_id, opponent, channel_id):
#         """Validate challenge requirements"""
#         # Add bot check at the start
#         if opponent and opponent.bot:
#             await interaction.response.send_message(
#                 "😅 Sorry, bots are too busy processing commands to fight! Try challenging a human player instead.",
#                 ephemeral=True
#             )
#             return False
#         if channel_id in self.channel_battles:
#                 await interaction.response.send_message(
#                 "There is already an active match in this channel! Please wait for it to finish.",
#                     ephemeral=True
#                 )
#             return False

#         # Get challenger data and verify team setup
#         challenger_data = await users_collection.find_one({"user_id": challenger_id})
#         if not challenger_data:
#             await interaction.response.send_message("You need to have an account!", ephemeral=True)
#             return False

#         challenger_cards = challenger_data.get("selected_cards", [])
#         if len(challenger_cards) < 3:
#             await interaction.response.send_message("You need 3 cards in your team!", ephemeral=True)
#             return False

#         if challenger_id in self.active_battles:
#             await interaction.response.send_message("You are already in a battle!", ephemeral=True)
#             return False

#         return True

#     async def get_player_cards(self, player_id):
#         """Get player's cards from database"""
#         player_data = await users_collection.find_one({"user_id": player_id})
#         if not player_data:
#             return None
#         return player_data.get("selected_cards", [])

#     async def handle_direct_challenge(self, interaction, challenger, opponent, challenger_id, channel_id):
#         """Handle direct challenge between two players"""
#         opponent_id = str(opponent.id)
#         if challenger_id == opponent_id:
#             await interaction.response.send_message("You can't battle yourself!", ephemeral=True)
#             return False

#         if opponent_id in self.active_battles:
#             await interaction.response.send_message("That player is already in a battle!", ephemeral=True)
#             return False

#         opponent_data = await users_collection.find_one({"user_id": opponent_id})
#         if not opponent_data or len(opponent_data.get("selected_cards", [])) < 3:
#             await interaction.response.send_message(
#                 f"{opponent.mention} needs to have an account and 3 cards in their team!",
#                 ephemeral=True
#             )
#             return False
#         self.channel_battles[channel_id] = True
        
#         challenge_view = DirectChallengeView(challenger, opponent)
#                 await interaction.response.send_message(
#             f"⚔️ {challenger.mention} has challenged {opponent.mention} to a match!",
#             view=challenge_view
#         )
#         challenge_view.message = await interaction.original_response()

#         await challenge_view.wait()
#         if not challenge_view.accepted:
#             del self.channel_battles[channel_id]  # Remove channel battle if challenge not accepted
#             return False

#         # If accepted, proceed with battle
#         self.active_battles.add(challenger_id)
#         self.active_battles.add(opponent_id)
#         return True

#     async def handle_open_challenge(self, interaction, challenger, challenger_cards, channel_id):
#         """Handle open challenge"""
#         challenger_id = str(challenger.id)
#         self.channel_battles[channel_id] = True
        
#         open_view = OpenChallengeView(challenger, challenger_cards, self.active_battles)
#             await interaction.response.send_message(
#             f"⚔️ {challenger.mention} has created an open challenge!",
#             view=open_view
#         )

#         await open_view.wait()
#         if not open_view.accepted:
#             del self.channel_battles[channel_id]
#             timeout_embed = discord.Embed(
#                 title="`⚠️ Challenge Expired`",
#                 description="No one accepted the challenge within 60 seconds.",
#                 color=discord.Color.red()
#             )
#             await interaction.channel.send(embed=timeout_embed)
#             return None

#         opponent = open_view.opponent
#                 opponent_id = str(opponent.id)

#         # Add both to active battles
#         self.active_battles.add(challenger_id)
#                 self.active_battles.add(opponent_id)
#         return opponent

#     async def handle_card_selection(self, players):
#         """Handle card selection for both players"""
#         views = {}
#         messages = []
        
#         # Send card selection to each player
#         for player, cards in players.items():
#             embed = discord.Embed(title="Select Your Card", color=discord.Color.blue())
#             for i, card in enumerate(cards, 1):
#                 embed.add_field(
#                     name=f"Card {i}",
#                     value=f"Name: {card['player_name']}\nType: {card['card_type']}\nOVR: {card['ovr']}",
#                     inline=True
#                 )
#             view = CardSelectionView(cards)
#             try:
#                 msg = await player.send(embed=embed, view=view)
#                 messages.append(msg)
#                 views[player] = view
#             except discord.Forbidden:
#                 return None, None

#         # Wait for both players to select with timeout
#         try:
#             await asyncio.wait_for(
#                 asyncio.gather(*[view.wait() for view in views.values()]),
#                 timeout=60.0
#             )
#         except asyncio.TimeoutError:
#             # Clean up DMs on timeout
#             for msg in messages:
#                 try:
#                     await msg.delete()
#                 except:
#                     pass
#             return None, None

#         # Get selected cards
#         challenger, opponent = list(players.keys())
#         return (
#             views[challenger].selected_card if challenger in views else None,
#             views[opponent].selected_card if opponent in views else None
#         )

#     async def simulate_battle(self, interaction, challenger, opponent, challenger_card, opponent_card):
#         """Handle the entire battle simulation"""
#         challenger_health = MAX_HEALTH
#         opponent_health = MAX_HEALTH
#         round_num = 1
#         self.current_challenger = challenger  # Store for health bar display

#         # Announce battle start
#         await self.announce_battle_start(interaction, challenger, opponent)

#         while challenger_health > 0 and opponent_health > 0:
#             # Handle round
#             battle_embed, health_update = await self.handle_battle_round(
#                 challenger, opponent,
#                 challenger_card, opponent_card,
#                 {challenger.id: challenger_health, opponent.id: opponent_health},
#                 round_num
#             )
            
#             # Update health
#             challenger_health = health_update[challenger.id]
#             opponent_health = health_update[opponent.id]
            
#             await interaction.channel.send(embed=battle_embed)
#             await asyncio.sleep(2)
#             round_num += 1

#         # Handle battle end
#         winner = challenger if opponent_health <= 0 else opponent
#         loser = opponent if winner == challenger else challenger
#         winner_card = challenger_card if winner == challenger else opponent_card
        
#         await self.update_battle_stats(str(winner.id), str(loser.id))
#         result_embed = await self.create_result_embed(
#             winner, winner_card,
#             challenger_card, opponent_card,
#             {challenger.id: challenger_health, opponent.id: opponent_health},
#             round_num - 1
#         )
#         await interaction.channel.send(embed=result_embed)

#     async def create_and_send_card_selection(self, player, cards):
#         """Handle card selection for a single player"""
#         embed = discord.Embed(title="Select Your Card", color=discord.Color.blue())
#         for i, card in enumerate(cards, 1):
#             embed.add_field(
#                 name=f"Card {i}",
#                 value=f"Name: {card['player_name']}\nType: {card['card_type']}\nOVR: {card['ovr']}",
#                 inline=True
#             )
#         view = CardSelectionView(cards)
#         msg = await player.send(embed=embed, view=view)
#         return msg, view

#     async def handle_battle_round(self, attacker, defender, attacker_card, defender_card, health, round_num):
#         """Handle a single round of battle"""
#         battle_embed = discord.Embed(
#             title=f"⚔️ WWE Single Match - Round {round_num} ⚔️",
#             color=discord.Color.gold()
#         )
        
#         # Challenger's attack
#         damage, move_text, is_critical = self.calculate_move(attacker_card)
#         health[defender.id] = max(0, health[defender.id] - damage)
#         self.add_move_to_embed(battle_embed, attacker_card, move_text, damage, is_critical, "🔵")

#         # Opponent's counter-attack if still alive
#         if health[defender.id] > 0:
#             damage, move_text, is_critical = self.calculate_move(defender_card)
#             health[attacker.id] = max(0, health[attacker.id] - damage)
#             self.add_move_to_embed(battle_embed, defender_card, move_text, damage, is_critical, "🔴")

#         # Add dramatic commentary for close matches
#         if abs(health[attacker.id] - health[defender.id]) < 50 and random.random() < 0.3:
#             battle_embed.add_field(
#                 name="`📢 Commentary`",
#                 value="```ini\nThis match is too close to call! Who will emerge victorious?```",
#                 inline=False
#             )
        
#         # Add health bars
#         self.add_health_bars_to_embed(battle_embed, health, attacker_card, defender_card)
        
#         return battle_embed, health

#     def calculate_move(self, card):
#         """Calculate damage and move for a card"""
#         damage = random.randint(MIN_DAMAGE, MAX_DAMAGE)
#         is_critical = random.random() < CRITICAL_HIT_CHANCE
        
#         if random.random() < 0.3 and card['player_name'] in SIGNATURE_MOVES:
#             move = random.choice(SIGNATURE_MOVES[card['player_name']])
#             damage *= 1.5
#             move_text = f"__*{move}*__"
#         else:
#             move = random.choice(BASIC_MOVES)
#             move_text = f"*{move}*"
            
#         if is_critical:
#             damage *= 2
            
#         return damage, move_text, is_critical

#     def add_move_to_embed(self, embed, card, move_text, damage, is_critical, emoji):
#         """Add move details to battle embed"""
#         if is_critical:
#             embed.add_field(
#                 name="`💥 CRITICAL HIT!`",
#                 value=f"```fix\n{random.choice(COMMENTARY_LINES)}```",
#                 inline=False
#             )
            
#         attack_desc = random.choice(ATTACK_MOVES).format(move=move_text)
#         embed.add_field(
#             name=f"`{emoji} {card['player_name']}'s Move`",
#             value=f"**{card['player_name']}** {attack_desc}\n"
#                   f"```css\nDamage Dealt: {damage}```",
#             inline=False
#         )
        
#     def add_health_bars_to_embed(self, embed, health, challenger_card, opponent_card):
#         """Add health bars to battle embed"""
#         for player_id, player_health in health.items():
#             is_challenger = player_id == self.current_challenger.id
#             card = challenger_card if is_challenger else opponent_card
#             emoji = "🔵" if is_challenger else "🔴"
#             bar = "🟦" if is_challenger else "🟥"
#             empty = "⬜"
            
#             health_bar = bar * int(max(0, player_health) / 50) + empty * int((MAX_HEALTH - max(0, player_health)) / 50)
#             embed.add_field(
#                 name="Health Status",
#                 value=f"```yaml\n{emoji} {card['player_name']}: {health_bar} ({max(0, player_health)}/{MAX_HEALTH})```",
#                 inline=False
#             )
        
#     async def update_battle_stats(self, winner_id, loser_id):
#         """Update battle statistics and rewards"""
#         await users_collection.update_one(
#             {"user_id": winner_id},
#             {"$inc": {"balance": 5000, "battles_won": 1}}
#         )
#         await users_collection.update_one(
#             {"user_id": loser_id},
#             {"$inc": {"balance": 2000, "battles_lost": 1}}
#         )

#     async def create_result_embed(self, winner, winner_card, challenger_card, opponent_card, health, rounds):
#         """Create the final results embed"""
#         embed = discord.Embed(
#             title="`🏆 Battle Results 🏆`",
#             description=f"**Winner: {winner.name}** using {winner_card['player_name']}!\n"
#                        f"Battle Length: {rounds} rounds",
#             color=discord.Color.gold()
#         )
        
#         # Add final health status
#         self.add_health_bars_to_embed(embed, health, challenger_card, opponent_card)
        
#         # Add rewards info
#             embed.add_field(
#             name="Rewards",
#             value=f"Winner: 5,000 coins\nLoser: 2,000 coins",
#                 inline=False
#             )
        
#         return embed

#     async def announce_battle_start(self, interaction, challenger, opponent):
#         """Announce the start of a battle"""
#         await interaction.channel.send(
#             f"⚔️ Battle starting between {challenger.mention} and {opponent.mention}!"
#         )

#     def cleanup_battle(self, channel_id, challenger_id, opponent_id=None):
#         """Clean up battle resources"""
#         if channel_id in self.channel_battles:
#             del self.channel_battles[channel_id]
#         self.active_battles.discard(challenger_id)
#         if opponent_id:
#             self.active_battles.discard(opponent_id)

# async def setup(bot):
#     await bot.add_cog(SingleMatch(bot))
