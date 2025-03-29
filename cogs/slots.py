import discord
from discord.ext import commands
from discord import app_commands
import random
from datetime import datetime, timedelta
from config import users_collection, slots_cooldowns
import logging
logger = logging.getLogger(__name__)
# Define emojis and their weights (higher weight = more common)
SLOT_ITEMS = [
    ("🍎", 30, 1.2),  # (emoji, weight, multiplier)
    ("🍊", 25, 1.3),
    ("🍇", 20, 1.5),
    ("🍒", 15, 2.0),
    ("💎", 7, 2.5),
    ("7️⃣", 2, 3.0),
    ("🎰", 1, 5.0)  # Jackpot, very rare
]

# Create weighted list for random.choices
SLOT_EMOJIS = [item[0] for item in SLOT_ITEMS]
WEIGHTS = [item[1] for item in SLOT_ITEMS]
MULTIPLIERS = {item[0]: item[2] for item in SLOT_ITEMS}

class Slots(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="slots", description="Play the slots machine")
    @app_commands.describe(bet="Amount to bet (between 1 and 3,000)")
    async def slots(self, interaction: discord.Interaction, bet: int):
        user_id = str(interaction.user.id)
        current_time = datetime.now()
        
        # Check cooldown
        if user_id in slots_cooldowns:
            time_diff = current_time - slots_cooldowns[user_id]
            if time_diff < timedelta(minutes=30):
                remaining = timedelta(minutes=30) - time_diff
                minutes = int(remaining.total_seconds() / 60)
                seconds = int(remaining.total_seconds() % 60)
                await interaction.response.send_message(
                    f"You need to wait {minutes}m {seconds}s before using slots again!",
                    ephemeral=True
                )
                return
        
        if not 1 <= bet <= 3000:
            await interaction.response.send_message(
                "Bet amount must be between 1 and 3,000 <:wcoin:1345744175068352543>!",
                ephemeral=True
            )
            return
        
        # Get user data
        user_data = await users_collection.find_one({"user_id": user_id})
        if not user_data:
            await interaction.response.send_message("You don't have an account. Please use the `/reset` command to create one.", ephemeral=True)
            return
        
        # Check if user has enough balance
        if user_data.get("balance", 0) < bet:
            await interaction.response.send_message(
                f"You don't have enough coins for this bet! You need {bet:,} <:wcoin:1345744175068352543>.",
                ephemeral=True
            )
            return
        
        # Generate slots result using weighted random choice
        slots_result = [random.choices(SLOT_EMOJIS, weights=WEIGHTS, k=1)[0] for _ in range(3)]
        
        # Calculate winnings with adjusted probabilities
        won = False
        multiplier = 0
        
        if all(slot == slots_result[0] for slot in slots_result):  # All three match (rare)
            won = True
            multiplier = MULTIPLIERS[slots_result[0]]
        elif (slots_result.count(slots_result[0]) == 2 or slots_result.count(slots_result[1]) == 2):  # Two match (more common)
            won = True
            matching_symbol = slots_result[0] if slots_result.count(slots_result[0]) == 2 else slots_result[1]
            multiplier = MULTIPLIERS[matching_symbol] * 0.5
        
        # Calculate winnings
        winnings = int(bet * multiplier) if won else 0
        
        # Update user's balance based on win/loss
        if won:
            new_balance = user_data.get("balance", 0) + winnings  # Add winnings to balance
        else:
            new_balance = user_data.get("balance", 0) - bet  # Subtract bet from balance
        
        await users_collection.update_one(
            {"user_id": user_id},
            {"$set": {"balance": new_balance}}
        )
        
        # Create embed
        embed = discord.Embed(
            title="🎰 Slots Machine",
            description="Match 3 symbols for full multiplier\nMatch 2 symbols for half multiplier",
            color=discord.Color.gold() if won else discord.Color.red()
        )
        
        # Show slots result
        embed.add_field(
            name="Your Spin",
            value=f"[ {' | '.join(slots_result)} ]",
            inline=False
        )
        
        # Show bet and result
        embed.add_field(name="Your Bet", value=f"{bet:,} <:wcoin:1345744175068352543>", inline=True)
        if won:
            embed.add_field(
                name="You Won!",
                value=f"+{winnings:,} <:wcoin:1345744175068352543> (x{multiplier:.1f})",
                inline=True
            )
        else:
            embed.add_field(
                name="You Lost!",
                value=f"-{bet:,} <:wcoin:1345744175068352543>",
                inline=True
            )
        
        embed.add_field(
            name="New Balance",
            value=f"{new_balance:,} <:wcoin:1345744175068352543>",
            inline=False
        )
        
        # Add multiplier info in footer
        multiplier_info = " | ".join([f"{emoji}: x{mult:.1f}" for emoji, mult in MULTIPLIERS.items()])
        embed.set_footer(text=f"Multipliers: {multiplier_info}")
        
        # Add cooldown after successful slot use
        slots_cooldowns[user_id] = current_time
        
        await interaction.response.send_message(embed=embed)

async def setup(bot):
    await bot.add_cog(Slots(bot))
