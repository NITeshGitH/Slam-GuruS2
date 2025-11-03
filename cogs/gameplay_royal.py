import discord
import asyncio
import random
import logging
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

class BattleRoyalHandler:
    def __init__(self, bot, interaction, participants_data, match_type, participants: set):
        self.bot = bot
        self.ctx = interaction
        self.match_type = match_type
        self.commentary = CommentaryEngine()
        self.participants = participants

        self.all_participants = [user for user, card in participants_data]
        self.teams = [Team([Fighter(user, card)]) for user, card in participants_data]
        self.match = Match(self.teams, match_type)
        self.active_fighters = [f for f in (team.active_fighter() for team in self.teams) if f]

    async def run(self):
        await self.send_battle_start()
        
        for fighter in self.active_fighters:
            self.match.apply_environment_effects(fighter)
        
        round_num = 1
        while len([f for f in self.active_fighters if f.health > 0]) > 1:
            await self.battle_round(round_num)
            round_num += 1
            self.active_fighters = [f for f in self.active_fighters if f.health > 0]

        # Send DMs first as the interaction might expire.
        await self.send_battle_end_dms()

        if self.active_fighters:
            winner = self.active_fighters[0]
            await self.ctx.channel.send(embed=discord.Embed(
                title=f"`🏆 {winner.name.upper()} WINS! 🏆`",
                description=f"**{winner.user.mention} is the last one standing in the Battle Royal!**",
                color=discord.Color.gold()
            ))


    async def send_battle_end_dms(self):
        """Notifies all participants via DM that the battle has concluded."""
        end_message = (
            f"**⚔️ Battle Royal End! ⚔️**\n\n"
            f"The Battle Royal has concluded.\n"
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
        await self.ctx.followup.send(embed=self.battle_royal_status_embed(round_num))

        booster_messages = []
        if round_num in (2, 3):
            for fighter in self.active_fighters:
                 if not fighter.booster_used:
                    msg, ok = fighter.use_booster()
                    if ok: booster_messages.append(msg)

        tasks = [self.get_player_move(fighter, round_num) for fighter in self.active_fighters]
        player_moves = await asyncio.gather(*tasks)

        if await self.handle_inactivity(player_moves):
            return

        round_actions = []
        random.shuffle(player_moves) 
        valid_targets = [data['fighter'] for data in player_moves if data['fighter'].health > 0]

        for move_data in player_moves:
            attacker = move_data['fighter']
            if attacker.health <= 0: continue

            possible_targets = [t for t in valid_targets if t != attacker]
            if not possible_targets: continue
            
            target = random.choice(possible_targets)
            action_text = self.execute_attack(attacker, target, move_data)
            round_actions.append(action_text)

        await self.send_round_results(round_num, round_actions, booster_messages)

        for fighter in list(self.active_fighters):
             if fighter.health <= 0:
                 await self.ctx.followup.send(f"**{fighter.name} has been eliminated!**")
                 self.active_fighters.remove(fighter)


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
            damage = int(damage * 1.15); style_msg = "Style advantage!"
        elif STYLE_ADVANTAGE.get(s_def) == s_att:
            damage = int(damage * 0.9); style_msg = "Style disadvantage."
        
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
        if not guard_used: attacker.recover_stamina()

        commentary = self.commentary.get_move_commentary(
            attacker.user.mention, attacker.name, move['name'], damage, crit, style_msg, guard_used, reflected)
        
        commentary = f"{commentary} (on {target.name})"
        if weapon_used: commentary += f" (Used {attacker.weapon['name']})"
            
        return commentary


    async def get_player_move(self, fighter, round_num):
        view = MoveSelectView(
            fighter.card.get("moves", []),
            fighter.user.id,
            fighter.user.id,
            fighter.used_moves,
            fighter.special_moves_left,
            fighter.guard_cooldown_remaining,
            can_tag=False
        )
        try:
            try:
                msg = await fighter.user.send(f"**Round {round_num}** - Choose your move in the Battle Royal!", view=view)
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
            if fighter.health <= 0: continue

            if move_data['timed_out']:
                fighter.afk_counter += 1
                if fighter.afk_counter < 2:
                    penalty = int(fighter.max_health * 0.25)
                    fighter.health -= penalty
                    fighter.penalize_for_inactivity()
                    await self.ctx.followup.send(f"**{fighter.user.mention}** was inactive and loses **{penalty} HP**!")
                else:
                    fighter.health = 0
                    await GameplayDatabaseService.apply_inactivity_penalty(str(fighter.user.id), INACTIVITY_PENALTY)
            else:
                fighter.afk_counter = 0

        if not any(f['fighter'].health > 0 for f in player_moves):
             await self.ctx.followup.send("Battle Royal canceled due to inactivity from all remaining players. Penalties applied.")
             return True
        return False

    async def send_round_results(self, round_num, actions, boosters):
        embed = discord.Embed(title=f"`ROUND {round_num} RESULTS`", color=discord.Color.blue())
        
        if actions:
            clean_actions = [a.replace('**', '').replace('*', '') for a in actions]
            embed.add_field(name="`🎬 Actions`", value="```yaml\n- " + "\n- ".join(clean_actions) + "\n```", inline=False)
        
        if boosters:
            clean_boosters = ["🧪 " + b.replace('**', '') for b in boosters]
            embed.add_field(name="`⚙️ Equipment Used`", value="```yaml\n- " + "\n- ".join(clean_boosters) + "\n```", inline=False)
            
        await self.ctx.followup.send(embed=embed)


    async def send_battle_start(self):
        embed = discord.Embed(
            title=f"`💥 BATTLE ROYAL BEGINS! 💥`",
            description="**Last one standing wins!**",
            color=discord.Color.red()
        )
        
        players_text = "\n".join([f"• {fighter.name} ({fighter.user.display_name})" for fighter in self.active_fighters])
        embed.add_field(name="**Participants**", value=f"```\n{players_text}\n```", inline=False)
        
        embed.add_field(
            name="**🏟️ Environment**",
            value=f"**{self.match.environment['name']}**\n"
                  f"*{self.match.environment['effect'].replace('_', ' ').title()} Effect Active*",
            inline=False
        )
        await self.ctx.followup.send(embed=embed)

    def battle_royal_status_embed(self, round_num):
        embed = discord.Embed(title=f"`BATTLE ROYAL - ROUND {round_num} STATUS`", color=discord.Color.gold())
        
        status_text = ""
        for fighter in self.active_fighters:
            status_text += f"🟢 {fighter.name}: HP {max(0, fighter.health)}/{fighter.max_health} | STM: {fighter.stamina} | EXC: {fighter.crowd_excitement}\n"
        
        embed.description = f"```\n{status_text}```"
        
        embed.add_field(
            name="**🏟️ Environment**",
            value=f"**{self.match.environment['name']}** | Crowd Level: {self.match.crowd_level}/100",
            inline=False
        )
        return embed