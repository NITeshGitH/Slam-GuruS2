import discord
from discord.ext import commands
from discord import app_commands
from db import db
from config import active_sell_transactions, check_rate_limit
from views.multisell_view import ConfirmMultisellView, MultisellDatabaseService
import logging
import traceback
import asyncio
from functools import wraps
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

# Constants
COMMAND_COOLDOWN = 240 # type: ignore

class Multisell(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.command_usage = {} 
    @app_commands.command(name="multisell", description="Sell a range of cards from your collection by their ID.")
    @app_commands.describe(
        start_id="Starting card ID (inclusive)",
        end_id="Ending card ID (inclusive)"
    )
    async def multisell(
        self, 
        interaction: discord.Interaction, 
        start_id: int, 
        end_id: int
    ):
        user_id = str(interaction.user.id)

        try:
            if not await check_rate_limit(user_id, "multisell", 1, COMMAND_COOLDOWN):
                cooldown_remaining = self.command_usage.get(user_id, {}).get("multisell", 0) + COMMAND_COOLDOWN - int(datetime.now().timestamp())
                minutes, seconds = divmod(max(0, cooldown_remaining), 60)
                
                await interaction.response.send_message(
                    f"This command is on cooldown. Please wait {int(minutes)} minutes and {int(seconds)} seconds before trying again.",
                    ephemeral=True
                )
                logger.warning(f"Rate limit hit for user {user_id} on multisell command")
                return

            if user_id not in self.command_usage:
                self.command_usage[user_id] = {}
            self.command_usage[user_id]["multisell"] = int(datetime.now().timestamp())
            await interaction.response.defer(thinking=True)

            if user_id in active_sell_transactions:
                await interaction.followup.send(
                    "You already have an active sell transaction! Please complete or cancel it before starting another.",
                    ephemeral=True
                )
                return
            user_data = await MultisellDatabaseService.get_user_data(user_id)
            if not isinstance(user_data, dict) or not user_data.get("cards"):
                await interaction.followup.send(
                    "You don't have any cards to sell!",
                    ephemeral=True
                )
                return

            if start_id > end_id:
                start_id, end_id = end_id, start_id
            cards = user_data.get("cards", [])
            cards_to_sell = [card for card in cards if "_id" in card and start_id <= card["_id"] <= end_id]
            total_value = sum(card.get("sale_value", 0) for card in cards_to_sell)
            if not cards_to_sell:
                await interaction.followup.send(
                    f"No cards found in that range.",
                    ephemeral=True
                )
                return
            active_sell_transactions.add(user_id)
            card_count_by_type = {}
            card_total_by_rarities = {}
            for card in cards_to_sell:
                player_name = card.get("player_name", "Unknown")
                card_rarity = card.get("card_type", "Common")
                card_count_by_type[player_name] = card_count_by_type.get(player_name, 0) + 1
                card_total_by_rarities[card_rarity] = card_total_by_rarities.get(card_rarity, 0) + 1
            card_list = ""
            for player_name, count in card_count_by_type.items():
                card_list += f"• {player_name} (×{count})\n" if count > 1 else f"• {player_name}\n"
            rarity_distribution = ""
            for rarity, count in card_total_by_rarities.items():
                rarity_distribution += f"{rarity}: {count} cards\n"

            embed = discord.Embed(
                title=f"Confirm Multisell: Range {start_id}-{end_id}",
                description=f"Are you sure you want to sell **{len(cards_to_sell)} cards** for **{total_value:,}** <:wcoin:1345744175068352543>?",
                color=discord.Color.blue()
            )

            if card_list:
                if len(card_list) > 1024:
                    unique_cards = len(card_count_by_type)
                    embed.add_field(
                        name=f"Cards to Sell ({unique_cards} unique wrestlers)",
                        value=f"*Too many cards to display individually. Selling {len(cards_to_sell)} cards total.*",
                        inline=False
                    )
                else:
                    embed.add_field(name="Cards to Sell", value=card_list[:1024], inline=False)
            if len(card_total_by_rarities) > 0:
                embed.add_field(name="Rarity Distribution", value=rarity_distribution, inline=True)
            selected_cards = user_data.get("selected_cards", []) if isinstance(user_data, dict) else []
            selected_in_range = any(card in cards_to_sell for card in selected_cards)
            if selected_in_range:
                embed.add_field(
                    name="⚠️ Warning",
                    value="Some cards in this range are in your currently selected team. They will be removed from your team if sold.",
                    inline=False
                )
            view = ConfirmMultisellView(user_id, start_id, end_id, cards_to_sell, total_value)
            message = await interaction.followup.send(embed=embed, view=view)
            view.message = message

        except Exception as e:
            if user_id in active_sell_transactions:
                active_sell_transactions.remove(user_id)
            logger.error(f"Error in multisell command: {e}")
            logger.error(traceback.format_exc())
            try:
                await interaction.followup.send("An error occurred. Please try again.", ephemeral=True)
            except:
                try:
                    await interaction.response.send_message("An error occurred. Please try again.", ephemeral=True)
                except:
                    pass

async def setup(bot):
    await bot.add_cog(Multisell(bot))
    logger.info("Multisell cog loaded successfully")