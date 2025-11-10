import discord
from discord.ext import commands
from discord import app_commands
import logging
import random
import asyncio
from typing import cast
from motor.motor_asyncio import AsyncIOMotorLatentCommandCursor
from datetime import datetime, timezone, timedelta, date

from db import db
from utilss.checks import check_maintenance
from .gameplay_pve import RingBattleHandler
from .gameplay_utils import CardSelectView, Fighter

logger = logging.getLogger(__name__)

LEAGUES = [
    {"name": "Unranked", "min_trophies": 0, "max_trophies": 399, "icon_url": "https://i.imgur.com/vYvQhjC.png"},
    {"name": "Bronze III", "min_trophies": 400, "max_trophies": 499, "icon_url": "https://i.imgur.com/6Jnkc43.png"},
    {"name": "Bronze II", "min_trophies": 500, "max_trophies": 599, "icon_url": "https://i.imgur.com/6Jnkc43.png"},
    {"name": "Bronze I", "min_trophies": 600, "max_trophies": 799, "icon_url": "https://i.imgur.com/6Jnkc43.png"},
    {"name": "Silver III", "min_trophies": 800, "max_trophies": 999, "icon_url": "https://i.imgur.com/z22b5Vb.png"},
    {"name": "Silver II", "min_trophies": 1000, "max_trophies": 1199, "icon_url": "https://i.imgur.com/z22b5Vb.png"},
    {"name": "Silver I", "min_trophies": 1200, "max_trophies": 1399, "icon_url": "https://i.imgur.com/z22b5Vb.png"},
    {"name": "Gold III", "min_trophies": 1400, "max_trophies": 1599, "icon_url": "https://i.imgur.com/L9z4Y2m.png"},
    {"name": "Gold II", "min_trophies": 1600, "max_trophies": 1799, "icon_url": "https://i.imgur.com/L9z4Y2m.png"},
    {"name": "Gold I", "min_trophies": 1800, "max_trophies": 1999, "icon_url": "https://i.imgur.com/L9z4Y2m.png"},
    {"name": "Crystal III", "min_trophies": 2000, "max_trophies": 2199, "icon_url": "https://i.imgur.com/Y3h2e1s.png"},
    {"name": "Crystal II", "min_trophies": 2200, "max_trophies": 2399, "icon_url": "https://i.imgur.com/Y3h2e1s.png"},
    {"name": "Crystal I", "min_trophies": 2400, "max_trophies": 2599, "icon_url": "https://i.imgur.com/Y3h2e1s.png"},
    {"name": "Master III", "min_trophies": 2600, "max_trophies": 2799, "icon_url": "https://i.imgur.com/J7xqC3s.png"},
    {"name": "Master II", "min_trophies": 2800, "max_trophies": 2999, "icon_url": "https://i.imgur.com/J7xqC3s.png"},
    {"name": "Master I", "min_trophies": 3000, "max_trophies": 3199, "icon_url": "https://i.imgur.com/J7xqC3s.png"},
    {"name": "Champion III", "min_trophies": 3200, "max_trophies": 3499, "icon_url": "https://i.imgur.com/gT32VGz.png"},
    {"name": "Champion II", "min_trophies": 3500, "max_trophies": 3799, "icon_url": "https://i.imgur.com/gT32VGz.png"},
    {"name": "Champion I", "min_trophies": 3800, "max_trophies": 4099, "icon_url": "https://i.imgur.com/gT32VGz.png"},
    {"name": "Titan III", "min_trophies": 4100, "max_trophies": 4399, "icon_url": "https://i.imgur.com/U32629N.png"},
    {"name": "Titan II", "min_trophies": 4400, "max_trophies": 4699, "icon_url": "https://i.imgur.com/U32629N.png"},
    {"name": "Titan I", "min_trophies": 4700, "max_trophies": 4999, "icon_url": "https://i.imgur.com/U32629N.png"},
    {"name": "Legend", "min_trophies": 5000, "max_trophies": float('inf'), "icon_url": "https://i.imgur.com/Yf2G5B9.png"},
]

def get_league_info(trophies):
    for league in reversed(LEAGUES): # Iterate backwards to find the highest league first
        if trophies >= league["min_trophies"]:
            return {"name": league["name"], "icon_url": league["icon_url"]}
    return {"name": "Unranked", "icon_url": "https://i.imgur.com/vYvQhjC.png"} # Fallback

class Ring(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def get_highest_ovr_card(self, cards):
        if not cards:
            return None
        return max(cards, key=lambda c: c.get('ovr', 0))

    async def find_opponent(self, user_id): # type: ignore
        pipeline = [
            {"$match": {
                "user_id": {"$ne": user_id}
            }},
            {"$sample": {"size": 1}}
        ]
        cursor = cast(AsyncIOMotorLatentCommandCursor, await db.users.aggregate(pipeline))
        opponents = await cursor.to_list(1)
        return opponents[0] if opponents else None

    def create_progress_bar(self, current, maximum, length=10):
        """Creates a visual progress bar using emojis"""
        filled = int((current / maximum) * length)
        filled = max(0, min(length, filled))  # Clamp between 0 and length
        
        if current <= 0:
            return "🟥" * length
        elif filled >= length * 0.7:
            return "🟩" * filled + "⬛" * (length - filled)
        elif filled >= length * 0.4:
            return "🟨" * filled + "⬛" * (length - filled)
        else:
            return "🟥" * filled + "⬛" * (length - filled)

    async def display_enhanced_battle_logs(self, interaction, round_logs, fighter1_name, fighter2_name, handler):
        """Display battle logs with enhanced visual formatting"""
        current_round_data = {
            "round_num": 0,
            "actions": [],
            "lockup": None,
            "damage": [],
            "status": None
        }
        
        rounds_data = []
        
        for log in round_logs:
            if log.startswith("**Initial Status:**"):
                current_round_data["status"] = log
                rounds_data.append(current_round_data.copy())
                current_round_data = {"round_num": 0, "actions": [], "lockup": None, "damage": [], "status": None}
            elif log.startswith("**Round"):
                if current_round_data["round_num"] > 0:
                    rounds_data.append(current_round_data.copy())
                round_num = int(log.split("**Round ")[1].split("**")[0])
                current_round_data = {"round_num": round_num, "actions": [], "lockup": None, "damage": [], "status": None}
            elif "chooses" in log:
                current_round_data["actions"].append(log)
            elif "lock-up" in log or "Collision" in log:
                current_round_data["lockup"] = log
            elif "uses" in log and "damage" in log:
                current_round_data["damage"].append(log)
            elif log.startswith("**Status after"):
                current_round_data["status"] = log
            elif "WINNER" in log or "TIME LIMIT" in log:
                current_round_data["status"] = log
        
        if current_round_data["round_num"] > 0 or current_round_data.get("status"):
            rounds_data.append(current_round_data)
        
        # Display rounds in batches of 3
        batch_size = 3
        for i in range(0, len(rounds_data), batch_size):
            batch = rounds_data[i:i+batch_size]
            
            embed = discord.Embed(
                title=f"`🥊 Ring Match: {fighter1_name} vs. {fighter2_name}`",
                color=discord.Color.from_rgb(220, 20, 60),
                timestamp=datetime.now(timezone.utc)
            )
            
            for round_data in batch:
                if round_data["round_num"] == 0 and "Initial Status" in str(round_data.get("status", "")):
                    status_lines = round_data["status"].split("\n")
                    if len(status_lines) >= 3:
                        f1_stats = status_lines[1]
                        f2_stats = status_lines[2]
                        
                        f1_hp = int(f1_stats.split("HP ")[1].split(",")[0])
                        f1_stamina = int(f1_stats.split("Stamina ")[1].split(",")[0])
                        f1_momentum = int(f1_stats.split("Momentum ")[1])
                        
                        f2_hp = int(f2_stats.split("HP ")[1].split(",")[0])
                        f2_stamina = int(f2_stats.split("Stamina ")[1].split(",")[0])
                        f2_momentum = int(f2_stats.split("Momentum ")[1])
                        
                        hp_bar_1 = self.create_progress_bar(f1_hp, 1000, 10)
                        stamina_bar_1 = self.create_progress_bar(f1_stamina, 100, 8)
                        
                        hp_bar_2 = self.create_progress_bar(f2_hp, 1000, 10)
                        stamina_bar_2 = self.create_progress_bar(f2_stamina, 100, 8)
                        
                        embed.add_field(
                            name="`⚔️ Initial Status`",
                            value=(
                                f"**{fighter1_name}**\n"
                                f"`❤️ HP: {f1_hp}/1000 {hp_bar_1}`\n"
                                f"`⚡ Stamina: {f1_stamina}/100 {stamina_bar_1}`\n"
                                f"`🔥 Momentum: {f1_momentum}`\n\n"
                                f"**{fighter2_name}**\n"
                                f"`❤️ HP: {f2_hp}/1000 {hp_bar_2}`\n"
                                f"`⚡ Stamina: {f2_stamina}/100 {stamina_bar_2}`\n"
                                f"`🔥 Momentum: {f2_momentum}`"
                            ),
                            inline=False
                        )
                elif round_data["round_num"] > 0:
                    # Round display
                    round_text = f"\n"
                    
                    # Actions
                    if round_data["actions"]:
                        for action in round_data["actions"]:
                            action = action.replace("`", "**").replace("chooses", "➜")
                            round_text += f"{action}\n"
                    
                    # Lock-up result
                    if round_data["lockup"]:
                        lockup = round_data["lockup"]
                        if "wins" in lockup:
                            lockup = "✅ " + lockup
                        elif "Collision" in lockup:
                            lockup = "💥 " + lockup
                        round_text += f"\n{lockup}\n"
                    
                    # Damage
                    if round_data["damage"]:
                        round_text += "\n"
                        for dmg in round_data["damage"]:
                            round_text += f"💢 {dmg}\n"
                    
                    # Status after round
                    if round_data["status"] and "Status after" in round_data["status"]:
                        status_lines = round_data["status"].split("\n")
                        if len(status_lines) >= 3:
                            f1_stats = status_lines[1]
                            f2_stats = status_lines[2]
                            
                            try:
                                f1_hp = int(f1_stats.split("HP ")[1].split(",")[0])
                                f1_stamina = int(f1_stats.split("Stamina ")[1].split(",")[0])
                                f1_momentum = int(f1_stats.split("Momentum ")[1])
                                
                                f2_hp = int(f2_stats.split("HP ")[1].split(",")[0])
                                f2_stamina = int(f2_stats.split("Stamina ")[1].split(",")[0])
                                f2_momentum = int(f2_stats.split("Momentum ")[1])
                                
                                hp_bar_1 = self.create_progress_bar(f1_hp, 1000, 8)
                                hp_bar_2 = self.create_progress_bar(f2_hp, 1000, 8)
                                
                                round_text += f"\n`📊 Status:`\n"
                                round_text += f"`{fighter1_name}: ❤️:{f1_hp} {hp_bar_1}|⚡:{f1_stamina}|🔥:{f1_momentum}`\n"
                                round_text += f"`{fighter2_name}: ❤️:{f2_hp} {hp_bar_2}|⚡:{f2_stamina}|🔥:{f2_momentum}`"
                            except (IndexError, ValueError):
                                pass
                    
                    embed.add_field(
                        name=f"`🔔 Round {round_data['round_num']}`",
                        value=round_text,
                        inline=False
                    )
            
            # Check for winner in last round of batch
            if batch and batch[-1].get("status") and ("WINNER" in batch[-1]["status"] or "TIME LIMIT" in batch[-1]["status"]):
                winner_text = batch[-1]["status"]
                if "WINNER" in winner_text:
                    winner_name = winner_text.split("WINNER: ")[1].replace("**", "")
                    embed.add_field(
                        name="`🏆 Match Result`",
                        value=f"**{winner_name}** has won the match!",
                        inline=False
                    )
                else:
                    embed.add_field(
                        name="`⏰ Match Result`",
                        value="The match has ended due to time limit!",
                        inline=False
                    )
            
            # Set footer based on content
            if batch[0]['round_num'] == 0:
                embed.set_footer(text="Ring Match • Opening Bell")
            else:
                if batch[0]['round_num'] == batch[-1]['round_num']:
                    embed.set_footer(text=f"Ring Match • Round {batch[0]['round_num']}")
                else:
                    embed.set_footer(text=f"Ring Match • Rounds {batch[0]['round_num']} - {batch[-1]['round_num']}")
            
            await interaction.followup.send(embed=embed)
            await asyncio.sleep(3)

    def calculate_trophy_change(self, is_win, user_ovr, opponent_ovr):
        """Calculates trophy changes based on win/loss and OVR difference."""
        ovr_diff = user_ovr - opponent_ovr

        if is_win:
            base_gain = 30
            adjustment = -int(ovr_diff * 0.5) 
            trophy_change = base_gain + adjustment
            return random.randint(max(20, trophy_change - 2), min(40, trophy_change + 2)) 
        else:
            
            base_loss = -20
            adjustment = -int(ovr_diff * 0.5)
            trophy_change = base_loss - adjustment
            return random.randint(max(-30, trophy_change - 2), min(-10, trophy_change + 2)) 


    @app_commands.command(name="ring", description="Enter the ring for a solo PvE match to earn trophies and climb the leagues.")
    @check_maintenance()
    @app_commands.checks.cooldown(1, 600.0, key=lambda i: i.user.id) # Cooldown updated to 10 minutes (600s)
    async def ring(self, interaction: discord.Interaction):
        await interaction.response.defer(thinking=True)
        user_id = str(interaction.user.id)

        try:
            # This will be used to update the match count at the end
            update_payload = {} # type: ignore
            user_data = await db.users.find_one({"user_id": user_id})

            if not user_data:
                await interaction.followup.send("You don't have an account yet. Use `/reset` to start your journey!", ephemeral=True)
                return
            user_cards_list = user_data.get("cards", []) if isinstance(user_data, dict) else []

            # --- Daily Match Limit Check ---
            today = datetime.now(timezone.utc).date()
            last_match_date = None
            matches_today = 0
            if isinstance(user_data, dict):
                last_match_date_str = user_data.get("last_ring_match_date")
                last_match_date = datetime.fromisoformat(last_match_date_str).date() if last_match_date_str else None
                if last_match_date == today:
                    matches_today = user_data.get("ring_matches_today", 0)

            if last_match_date != today:
                matches_today = 1
                update_payload["$set"] = {"last_ring_match_date": today.isoformat(), "ring_matches_today": 1}
            else:
                update_payload["$set"] = {"last_ring_match_date": today.isoformat()}
                update_payload["$inc"] = {"ring_matches_today": 1}

            daily_limit = 6
            if matches_today >= daily_limit:
                await interaction.followup.send(f"You have already played your {daily_limit} ring matches for today. Please come back tomorrow!", ephemeral=True)
                return

            if len(user_cards_list) < 3:
                await interaction.followup.send(f"You need at least 3 cards in your inventory to participate in a ring match. You currently have {len(user_cards_list)}.", ephemeral=True)
                return

            card_select_view = CardSelectView(user_cards_list, user_id)
            select_msg: discord.WebhookMessage | None = await interaction.followup.send(
                f"{interaction.user.mention}, select your champion for the ring match:",
                view=card_select_view
            )
            if select_msg is None:
                await interaction.followup.send("Failed to send card selection message. Please try again.", ephemeral=True)
                return
            card_select_view.message = select_msg
            await card_select_view.wait()
            user_card = card_select_view.selected_card

            if not user_card:
                await interaction.edit_original_response(content="Ring match canceled because you did not select a wrestler.", view=None)
                return

            # Instead of deleting the message, edit it to show the selected card.
            try:
                if select_msg:
                    selection_embed = discord.Embed(
                        title="`Champion Selected!`",
                        description=f"You have chosen **{user_card['player_name']}** to enter the ring!",
                        color=discord.Color.blue()
                    )
                    selection_embed.set_thumbnail(url=user_card.get('card_image_url'))
                    selection_embed.add_field(name="OVR", value=user_card.get('ovr', 0), inline=True)
                    selection_embed.add_field(name="Style", value=user_card.get('style', 'N/A'), inline=True)
                    selection_embed.set_footer(text="Finding a worthy opponent...")
                    await interaction.edit_original_response(content=None, embed=selection_embed, view=None)
            except (discord.HTTPException, discord.NotFound):
                pass # If the message is gone for some reason, just continue.

            moves_count = sum(1 for move in user_card.get('moves', []) if move)
            if moves_count < 3:
                penalty = 15
                current_trophies = user_data.get("trophies", 0) if isinstance(user_data, dict) else 0
                new_trophies = max(0, current_trophies - penalty)
                
                # Merge trophy update with the daily count update
                update_payload.setdefault("$set", {})["trophies"] = new_trophies # type: ignore
                await db.users.update_one({"user_id": user_id}, update_payload)

                penalty_embed = discord.Embed(
                    title="`Match Terminated: Invalid Card`",
                    description=f"Your champion, **{user_card['player_name']}**, needs at least 3 moves trained to battle in the ring! Use `/train`.",
                    color=discord.Color.magenta()
                )
                penalty_embed.add_field(name="Penalty", value=f"You have lost **{penalty}** trophies for failing to field a valid competitor.")
                penalty_embed.add_field(name="Trophy Update", value=f"Old: {current_trophies} 🏆\nNew: **{new_trophies}** 🏆")
                
                # Since we may have already edited the original response, use followup.
                await interaction.followup.send(embed=penalty_embed)
                return

            # --- Find a valid opponent ---
            opponent_data = None
            opponent_card = None
            
            # Give a moment for the user to see their selection
            await asyncio.sleep(2)

            for _ in range(5): # Try up to 5 times to find a valid opponent
                potential_opponent_data = await self.find_opponent(user_id)
                if not potential_opponent_data:
                    continue # Try again

                # Check 1: Opponent must have at least 3 cards in their inventory
                opponent_cards_list = potential_opponent_data.get("cards", [])
                if len(opponent_cards_list) < 3:
                    continue # This opponent is invalid, try to find another
                
                # Check 2: Opponent's highest OVR card must have at least 3 moves
                potential_opponent_card = self.get_highest_ovr_card(opponent_cards_list)
                if not potential_opponent_card:
                    continue # No valid cards, try to find another

                opponent_moves_count = sum(1 for move in potential_opponent_card.get('moves', []) if move)
                if opponent_moves_count >= 3:
                    opponent_data = potential_opponent_data
                    opponent_card = potential_opponent_card
                    break

            if not opponent_data or not opponent_card:
                # 3. Auto-win if no opponent is found
                reward = 15
                current_trophies = user_data.get("trophies", 0) if isinstance(user_data, dict) else 0
                new_trophies = current_trophies + reward

                # Merge trophy update with the daily count update
                update_payload.setdefault("$set", {})["trophies"] = new_trophies # type: ignore
                await db.users.update_one({"user_id": user_id}, update_payload)
                league_info = get_league_info(new_trophies)

                auto_win_embed = discord.Embed(
                    title="`Auto Win!`",
                    description=f"Your opponent failed to build a full team with stars. You have been granted the win. You earned `{reward}` trophies.",
                    color=discord.Color.green()
                )
                auto_win_embed.add_field(name="Trophy Update", value=f"`Current trophies: {new_trophies} 🏆 - League: {league_info['name']}`", inline=False)
                await interaction.followup.send(embed=auto_win_embed)
                return

            # --- Pre-Match Embed ---
            pre_match_embed = discord.Embed(
                title="`Ring Match Starting!`",
                color=discord.Color.dark_orange()
            )

            # Get opponent's Discord user object
            opponent_user = await self.bot.fetch_user(int(opponent_data["user_id"]))
            opponent_mention = opponent_user.mention if opponent_user else opponent_data.get('username', 'Unknown')

            pre_match_embed.add_field(name="Your Champion", 
                                     value=f"{interaction.user.mention}\n`{user_card['player_name']} [OVR: {user_card['ovr']}]`", 
                                     inline=True)
            pre_match_embed.add_field(name="Opponent's Champion", 
                                     value=f"{opponent_mention}\n`{opponent_card['player_name']} [OVR: {opponent_card['ovr']}]`", 
                                     inline=True)
            pre_match_embed.set_footer(text="The bell is about to ring!")

            await interaction.followup.send(embed=pre_match_embed)

            # --- Setup Battle Handler ---
            handler = RingBattleHandler(self.bot, interaction, interaction.user, user_card, opponent_card, opponent_data.get("username", "The Challenger"))

            # --- Full Battle Simulation & Round-by-Round Display ---
            round_logs = await handler.run_simulation()

            # Display round logs with enhanced visuals
            await self.display_enhanced_battle_logs(
                interaction, 
                round_logs, 
                user_card['player_name'], 
                opponent_card['player_name'],
                handler
            )

            is_win = handler.fighter1.health > 0 and handler.fighter2.health <= 0
            trophy_change = self.calculate_trophy_change(is_win, user_card['ovr'], opponent_card['ovr'])

            current_trophies = user_data.get("trophies", 400) if isinstance(user_data, dict) else 400 # Default to 400 for new players
            old_league_info = get_league_info(current_trophies)

            new_trophies = max(0, current_trophies + trophy_change)
            new_league_info = get_league_info(new_trophies)
            
            if is_win:
                result_title = "`Match Result`"
                result_color = discord.Color.green()
                result_desc = f"Match complete, you defeated **{opponent_card['player_name']}** and earned **{abs(trophy_change)}** trophies."
                result_emoji = "🎉"
            else:
                result_title = "`Match Result`"
                result_color = discord.Color.from_rgb(220, 20, 60)
                result_desc = f"Match complete, you were defeated by **{opponent_card['player_name']}** and lost **{abs(trophy_change)}** trophies."
                result_emoji = "💔"

            # --- Milestone Reward Logic ---
            milestone_reward = 0
            promotion_message = ""
            if new_league_info['name'] != old_league_info['name'] and new_trophies > current_trophies:
                # Check if this is the first time reaching this league
                if isinstance(user_data, dict) and new_league_info['name'] not in user_data.get("leagues_unlocked", []):
                    milestone_reward = 10000
                    promotion_message = f"Congratulations on your promotion to **{new_league_info['name']}**!"
            # --- Database Update ---
            match_history_entry = {
                "opponent_id": opponent_data["user_id"],
                "opponent_name": opponent_data.get("username", "Unknown"),
                "user_card": user_card["player_name"],
                "opponent_card": opponent_card["player_name"],
                "result": "win" if is_win else "loss",
                "trophy_change": trophy_change,
                "timestamp": datetime.now(timezone.utc)
            }

            # Merge final updates with the daily match counter update
            update_payload.setdefault("$set", {})["trophies"] = new_trophies
            update_payload["$push"] = {
                "ring_history": {
                    "$each": [match_history_entry],
                    "$slice": -20
                }
            }

            if milestone_reward > 0:
                update_payload.setdefault("$inc", {})["balance"] = milestone_reward
                update_payload["$addToSet"] = {"leagues_unlocked": new_league_info['name']}

            await db.users.update_one(
                {"user_id": user_id},
                update_payload,
                upsert=True
            )

            # --- Post-Match Embed ---
            result_embed = discord.Embed(
                title=result_title,
                description=result_desc,
                color=result_color
            )
            footer_text = f"{interaction.user.display_name}"
            result_embed.set_footer(text=footer_text, icon_url=interaction.user.display_avatar.url)
            
            # Clean single-line status display
            trophy_change_display = f"+{abs(trophy_change)}" if is_win else f"-{abs(trophy_change)}"
            current_status = f"`🏆 Trophies: {current_trophies} {trophy_change_display} -> {new_trophies} | League: {old_league_info['name']} -> {new_league_info['name']}`"
            
            result_embed.add_field(name="", value=current_status, inline=False)
            result_embed.set_thumbnail(url=new_league_info['icon_url'])

            # Promotion/Demotion message
            if new_league_info['name'] != old_league_info['name']:
                if promotion_message: # First time promotion
                    result_embed.add_field(name="🏆 Promotion Bonus!", value=f"You earned **{milestone_reward:,}** coins for reaching a new league!", inline=False)
                    result_embed.set_footer(text=promotion_message)
                elif new_trophies > current_trophies: # Subsequent promotion
                    result_embed.set_footer(text=f"Congratulations on your promotion to {new_league_info['name']}! {result_emoji}")
                else: # Demotion
                    result_embed.set_footer(text=f"You've been demoted to {new_league_info['name']}.")

            await interaction.followup.send(embed=result_embed)

        except Exception as e:
            logger.error(f"Error in /ring command for user {user_id}: {e}", exc_info=True)
            if not interaction.response.is_done():
                await interaction.followup.send("An unexpected error occurred while processing your match. Please try again later.", ephemeral=True)
            else:
                # If we already sent a message, we can't send another, but we can try to edit.
                try:
                    await interaction.edit_original_response(content="An unexpected error occurred. The match could not be completed.", embed=None, view=None)
                except discord.HTTPException:
                    pass # Can't do much if editing fails

    @ring.error
    async def on_ring_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        if isinstance(error, app_commands.CommandOnCooldown):
            await interaction.followup.send(
                f"You're on cooldown! Please wait **{error.retry_after:.0f} seconds** before your next ring match.",
                ephemeral=True
            )

async def setup(bot):
    await bot.add_cog(Ring(bot))
    logger.info("Ring cog loaded successfully")