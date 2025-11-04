import discord
import asyncio
import random
import logging
from typing import Optional, List, Tuple
from .gameplay_utils import (
    CommentaryEngine,
    Fighter,
    Match,
    Team,
    STYLE_ADVANTAGE,
    MoveSelectView,
    INACTIVITY_PENALTY,
)
from .gameplay_1v1 import GameplayDatabaseService

logger = logging.getLogger(__name__)

class TeamBattleHandler:
    def __init__(self, bot, interaction, teams_data, match_type, team_orders=None, participants: Optional[set] = None):
        self.bot = bot
        self.ctx = interaction
        self.teams_data = teams_data
        self.match_type = match_type
        self.commentary = CommentaryEngine()
        self.team_orders = team_orders 
        self.participants = participants or set()
        self._active_views = {}
        self.all_participants = []

        self.teams = []
        for i, team_data in enumerate(self.teams_data):
            fighters = []
            if self.team_orders and i < len(self.team_orders):
                ordered_team_data = [team_data[j] for j in self.team_orders[i]]
            else:
                ordered_team_data = team_data

            for user, card in ordered_team_data:
                self.all_participants.append(user)
                fighters.append(Fighter(user, card))
            self.teams.append(Team(fighters))

        self.match = Match(self.teams, self.match_type)


    async def run(self):
        await self.send_battle_start()
        
        for team in self.teams:
            for fighter in team.fighters:
                self.match.apply_environment_effects(fighter)
        
        round_num = 1
        while not self.match.is_over():
            await self.battle_round(round_num)
            round_num += 1
        
        await self.send_battle_end_dms()


    async def send_battle_end_dms(self):
        """Notifies all participants via DM that the battle has concluded."""
        team1_names = " & ".join([f"`{f.name}`" for f in self.teams[0].fighters])
        team2_names = " & ".join([f"`{f.name}`" for f in self.teams[1].fighters])
        
        end_message = (
            f"**⚔️ {self.match_type.upper()} Battle End! ⚔️**\n\n"
            f"The match between Team 1 ({team1_names}) and Team 2 ({team2_names}) has ended.\n"
            f"Check the results in the {self.ctx.channel.mention} channel!"
        )
        for user in self.all_participants:
            try:
                await user.send(end_message)
            except discord.Forbidden:
                logger.warning(f"Could not send battle end DM to {user.name} ({user.id}). They may have DMs disabled.")
                try:
                    await self.ctx.channel.send(f"Could not send a DM to {user.mention}. Please check your privacy settings to allow DMs from server members.", ephemeral=True)
                except Exception as e:
                    logger.error(f"Failed to send DM failure notice to channel for user {user.id}: {e}")


    async def battle_round(self, round_num):
        await self.ctx.followup.send(embed=self.team_battle_status_embed(round_num))

        booster_messages = []
        if round_num in (2, 3):
            for team in self.teams:
                for fighter in team.fighters:
                    if fighter.health > 0 and not fighter.booster_used:
                        msg, ok = fighter.use_booster()
                        if ok: booster_messages.append(msg)
        
        # --- Simultaneous Turn Logic ---
        active_fighters = [team.active_fighter() for team in self.teams if team.is_alive() and team.active_fighter()]
        tasks = [self.get_player_move(fighter, round_num) for fighter in active_fighters]
        player_moves = await asyncio.gather(*tasks)

        if await self.handle_inactivity(player_moves):
             return 

        round_actions = []
        tag_actions = []
        
        for move_data in player_moves:
            if move_data['selected'] == 'tag':
                team = next((t for t in self.teams if t.active_fighter() == move_data['fighter']), None)
                if team:
                    benched = team.get_benched_fighters()
                    if benched:
                        old_fighter = team.active_fighter()
                        new_fighter_index = team.fighters.index(random.choice(benched))
                        team.active_fighter_index = new_fighter_index
                        tag_actions.append(f"🔄 {old_fighter.name} tags out! {team.fighters[new_fighter_index].name} enters the ring!")

        for move_data in player_moves:
            if move_data['selected'] == 'tag' or move_data['fighter'].health <= 0:
                continue

            attacker = move_data['fighter']
            opposing_teams = [t for t in self.teams if t.is_alive() and attacker not in t.fighters]
            if not opposing_teams: continue

            target_team = random.choice(opposing_teams)
            target = target_team.active_fighter()
            if not target: continue

            action_text = self.execute_attack(attacker, target, move_data)
            round_actions.append(action_text)

        await self.send_round_results(round_num, round_actions, tag_actions, booster_messages)
        
        for team in self.teams:
            active_fighter = team.active_fighter()
            if active_fighter and active_fighter.health <= 0:
                await self.ctx.followup.send(f"**{active_fighter.name} has been eliminated!**")

    def execute_attack(self, attacker, target, move_data):
        selected_idx = move_data['selected']
        moves = attacker.card.get("moves", [])
        
        if selected_idx == -1: move = {"name": "Inactive"}
        elif selected_idx == 0: move = {"name": "Guard"}
        else: move = moves[selected_idx - 1]

        is_guarded = getattr(target, 'is_guarding', False)
        damage, crit, weapon_used, stam_loss, reflected, guard_used, is_finisher = attacker.attack(
            selected_idx - 1 if isinstance(selected_idx, int) else -1, move, target, self.match.environment, is_guarded=is_guarded)

        style_msg = ""
        s_att, s_def = attacker.card.get('style', 'Unknown'), target.card.get('style', 'Unknown')
        if STYLE_ADVANTAGE.get(s_att) == s_def:
            damage = int(damage * 1.15)
            style_msg = "Style advantage!"
        elif STYLE_ADVANTAGE.get(s_def) == s_att:
            damage = int(damage * 0.9)
            style_msg = "Style disadvantage."

        # LOGIC AMENDMENT: OVR Advantage System
        # This new block calculates and applies a damage modifier based on OVR.
        ovr_attacker = attacker.card.get('ovr', 70)
        ovr_target = target.card.get('ovr', 70)
        ovr_diff = ovr_attacker - ovr_target
        ovr_modifier = max(min(ovr_diff * 0.0075, 0.20), -0.20) # 0.75% per point, capped at 20%
        damage = int(damage * (1 + ovr_modifier))
        
        if ovr_modifier > 0.05:
             if style_msg: style_msg += " (OVR Adv!)"
             else: style_msg = "OVR advantage!"
        # END OF LOGIC AMENDMENT
        
        if reflected > 0: attacker.health -= reflected
        target.health -= damage
        
        attacker.update_momentum(damage, 0)
        if crit or is_finisher: attacker.build_crowd_excitement(15)
        self.match.update_crowd_level(15 if is_finisher else (5 if crit else 2))
        if not guard_used: attacker.recover_stamina()

        commentary = self.commentary.get_move_commentary(
            attacker.user.mention, attacker.name, move['name'], damage, crit, style_msg, guard_used, reflected)
        
        if weapon_used:
            commentary += f" (Used {attacker.weapon['name']})"
            
        return commentary

    async def get_player_move(self, fighter, round_num):
        if not fighter or fighter.health <= 0:
            return {'fighter': fighter, 'selected': -1, 'timed_out': True}

        can_tag = False
        team = next((t for t in self.teams if fighter in t.fighters), None)
        if team and len(team.get_benched_fighters()) > 0:
            can_tag = True
            
        view = MoveSelectView(
            fighter.card.get("moves", []),
            fighter.user.id,
            fighter.user.id,
            fighter.used_moves,
            fighter.special_moves_left,
            fighter.guard_cooldown_remaining,
            can_tag=can_tag
        )
        
        try:
            try:
                msg = await fighter.user.send(f"**Round {round_num}** - It's your turn in the {self.match_type} match!", view=view)
            except discord.Forbidden:
                await self.ctx.channel.send(f"{fighter.user.mention}, I can't send you a DM to select a move. Please check your privacy settings.", ephemeral=True)
                raise # Re-raise to be caught by the outer try
            view.message = msg
            await view.wait()
            return {'fighter': fighter, 'selected': view.selected_move, 'timed_out': view.selected_move == -1}
        except discord.Forbidden:
            return {'fighter': fighter, 'selected': -1, 'timed_out': True}

    async def handle_inactivity(self, player_moves):
        for move_data in player_moves:
            fighter = move_data['fighter']
            if not fighter or fighter.health <= 0: continue
                
            if move_data['timed_out']:
                fighter.afk_counter += 1
                if fighter.afk_counter < 2:
                    penalty = int(fighter.max_health * 0.25)
                    fighter.health -= penalty
                    fighter.penalize_for_inactivity()
                    await self.ctx.followup.send(f"**{fighter.user.mention}** was inactive and loses **{penalty} HP**!")
                else:
                    fighter.health = 0 # Forfeit
                    await GameplayDatabaseService.apply_inactivity_penalty(str(fighter.user.id), INACTIVITY_PENALTY)
            else:
                fighter.afk_counter = 0

        if not any(f['fighter'].health > 0 for f in player_moves):
             await self.ctx.followup.send("Match canceled due to inactivity from all remaining players. Penalties applied.")
             return True
        return False

    async def send_round_results(self, round_num, actions, tags, boosters):
        embed = discord.Embed(title=f"`ROUND {round_num} RESULTS`", color=discord.Color.blue())

        if tags:
            clean_tags = [t.replace('**', '') for t in tags]
            embed.add_field(name="`🔄 Tags`", value="```yaml\n- " + "\n- ".join(clean_tags) + "\n```", inline=False)

        if actions:
            clean_actions = [a.replace('**', '').replace('*', '') for a in actions]
            embed.add_field(name="`🎬 Actions`", value="```yaml\n- " + "\n- ".join(clean_actions) + "\n```", inline=False)
        else:
            embed.add_field(name="`🎬 Actions`", value="```yaml\n- A moment of calm before the storm...\n```", inline=False)

        if boosters:
            clean_boosters = ["🧪 " + b.replace('**', '') for b in boosters]
            embed.add_field(name="`⚙️ Equipment Used`", value="```yaml\n- " + "\n- ".join(clean_boosters) + "\n```", inline=False)
            
        await self.ctx.followup.send(embed=embed)

    async def send_battle_start(self):
        embed = discord.Embed(
            title=f"`💥 {self.match_type.upper()} BATTLE BEGIN! 💥`",
            color=discord.Color.red()
        )
        
        for i, team in enumerate(self.teams):
            team_text = "\n".join([f"• {fighter.name} ({fighter.user.display_name})" for fighter in team.fighters])
            embed.add_field(name=f"**Team {i+1}**", value=f"```\n{team_text}\n```", inline=True)
        
        embed.add_field(
            name="**🏟️ Environment**",
            value=f"**{self.match.environment['name']}**\n"
                  f"*{self.match.environment['effect'].replace('_', ' ').title()} Effect Active*",
            inline=False
        )
        await self.ctx.followup.send(embed=embed)

    def team_battle_status_embed(self, round_num):
        embed = discord.Embed(title=f"`TEAM BATTLE - ROUND {round_num} STATUS`", color=discord.Color.gold())
        
        for i, team in enumerate(self.teams):
            team_text = ""
            active_fighter = team.active_fighter()
            for fighter in team.fighters:
                if fighter == active_fighter and fighter.health > 0:
                    status = "▶️"
                elif fighter.health > 0:
                    status = "🟢"
                else:
                    status = "🔴"
                team_text += f"{status} {fighter.name}: HP {max(0, fighter.health)}/{fighter.max_health}\n"
            if active_fighter: team_text += f"   Excitement: {active_fighter.crowd_excitement}/100"
            embed.add_field(name=f"**Team {i+1}**", value=f"```\n{team_text}```", inline=True)
        
        embed.add_field(
            name="**🏟️ Environment**",
            value=f"**{self.match.environment['name']}** | Crowd Level: {self.match.crowd_level}/100",
            inline=False
        )
        return embed

async def validate_team_cards(cards: List[dict]) -> Tuple[bool, str]:
    """Validate that all cards in a team are eligible for battle"""
    for card in cards:
        if not check_card_eligibility(card):
            return False, f"**{card.get('player_name', 'Unknown')}** needs all 5 moves trained to battle!"
    
    return True, ""