import asyncio
import logging
import random
import traceback
from datetime import datetime, timedelta, timezone
from functools import wraps
from typing import Any, Dict, List, Optional, cast
from pymongo.results import UpdateResult
import discord
from motor.motor_asyncio import AsyncIOMotorCursor
from db import db
from config import (
    check_rate_limit,
    MAX_DROPDOWN_OPTIONS,
)
from discord import app_commands
from discord.ext import commands
from utils import synchronize_selected_cards
from utilss.checks import check_maintenance

logger = logging.getLogger(__name__)

# --- Constants ---
PACK_COST_XP = 999
CARDS_IN_PACK = 3
COMMAND_COOLDOWN = 10
DEFAULT_CARD_MOVES = []

# --- Helper Functions ---
def create_card_dict(base_card, card_id, level):
    """Creates a new card dictionary. Should be moved to a central utility later."""
    return {
        "_id": card_id,
        "player_name": base_card["player_name"],
        "ovr": base_card["ovr"],
        "pow": base_card["pow"],
        "tgh": base_card["tgh"],
        "spd": base_card["spd"],
        "cha": base_card["cha"],
        "value": base_card["value"],
        "sale_value": base_card["sale_value"],
        "total_attribute": base_card["total_attribute"],
        "card_image_url": base_card["card_image_url"],
        "card_type": base_card["card_type"],
        "level": level,
        "style": base_card["style"],
        "moves": DEFAULT_CARD_MOVES,
    }

def get_drop_rate(ovr):
    """Determines card drop rate. Should be moved to a central utility later."""
    if 50 <= ovr <= 60: return 0.01
    elif 61 <= ovr <= 69: return 0.09
    elif 70 <= ovr <= 75: return 0.3
    elif 76 <= ovr <= 79: return 0.4
    elif 80 <= ovr <= 82: return 0.1
    elif 83 <= ovr <= 85: return 0.1
    else: return 0

# --- Database Service ---
class PackDatabaseService:
    @staticmethod
    async def get_user_data(user_id: str):
        return await db.users.find_one({"user_id": user_id})

    @staticmethod
    async def fetch_all_cards():
        cursor = cast(AsyncIOMotorCursor, await db.cards.find())
        return await cursor.to_list(length=None)

    @staticmethod
    async def process_pack_purchase(user_id: str, cards_to_add: List[Dict[str, Any]], cost: int):
        try:
            user_data = await db.users.find_one({"user_id": user_id})
            existing_cards = user_data.get("cards", []) if isinstance(user_data, dict) else []
            
            next_id = max([c.get("_id", 0) for c in existing_cards]) + 1 if existing_cards else 0
            
            for i, card in enumerate(cards_to_add):
                card["_id"] = next_id + i

            all_cards = existing_cards + cards_to_add
            sorted_cards = sorted(all_cards, key=lambda x: (-x.get('ovr', 0), x.get('player_name', '').lower()))
            
            for i, card in enumerate(sorted_cards):
                card['_id'] = i

            result = await db.users.update_one(
                {"user_id": user_id},
                {
                    "$set": {
                        "cards": sorted_cards,
                        "total_cards": len(sorted_cards)
                    },
                    "$inc": {"xp_star": -cost}
                },
                upsert=True
            )
            
            await synchronize_selected_cards(user_id, sorted_cards)
            return isinstance(result, UpdateResult) and result.modified_count > 0
        except Exception as e:
            logger.error(f"Error processing pack purchase for {user_id}: {e}")
            return False

# --- UI View ---
class PackOpeningView(discord.ui.View):
    """
    A view for opening card packs.
    Reveals all cards at once when the button is clicked.
    """
    def __init__(self, user_id: str, cards: List[Dict[str, Any]]):
        super().__init__(timeout=180.0)
        self.user_id = user_id
        self.cards = cards
        self.opened = False
        self.message: Optional[discord.Message] = None

        # Simple button with one word and emoji
        self.open_button = discord.ui.Button(label="Open", style=discord.ButtonStyle.green, emoji="🎁")
        self.open_button.callback = self.open_callback
        self.add_item(self.open_button)

    async def open_callback(self, interaction: discord.Interaction):
        """Handles opening the pack and revealing all cards at once."""
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("This isn't your pack to open!", ephemeral=True)
            return

        if self.opened:
            await interaction.response.send_message("This pack has already been opened!", ephemeral=True)
            return

        await interaction.response.defer()

        # Mark as opened and disable button
        self.opened = True
        self.open_button.disabled = True
        self.open_button.label = "Opened"
        
        # Update initial message to show pack was opened
        summary_embed = discord.Embed(
            title="`📦 Pack Opened!`",
            description=f"All **{len(self.cards)}** cards have been revealed below and added to your collection!",
            color=discord.Color.green()
        )
        await interaction.edit_original_response(embed=summary_embed, view=self)

        # Send each card as a separate embed to display all at once
        for i, card in enumerate(self.cards, 1):
            card_embed = discord.Embed(
                title=f"`{card['player_name']}`",
                description=f"**Level:** {card.get('level', 100)} <:levelup:1345742085944246322> | **OVR:** {card.get('ovr', 'N/A')}",
                color=discord.Color.gold()
            )
            
            # Add card image if available
            if card.get("card_image_url"):
                card_embed.set_image(url=card["card_image_url"])
            
            # Add card stats
            stats_value = (
                f"**POW:** {card.get('pow', 0)} | **TGH:** {card.get('tgh', 0)}\n"
                f"**SPD:** {card.get('spd', 0)} | **CHA:** {card.get('cha', 0)}"
            )
            card_embed.add_field(name="Attributes", value=stats_value, inline=False)
            
            # Add style and type
            card_embed.add_field(name="Style", value=f"`{card.get('style', 'N/A')}`", inline=True)
            card_embed.add_field(name="Type", value=f"`{card.get('card_type', 'N/A')}`", inline=True)
            
            # Add value information
            value_info = (
                f"Value: {card.get('value', 0):,} <:wcoin:1345744175068352543>\n"
                f"Sale: {card.get('sale_value', 0):,} <:wcoin:1345744175068352543>"
            )
            card_embed.add_field(name="Card Value", value=value_info, inline=False)
            
            card_embed.set_footer(text=f"Card {i} of {len(self.cards)}")
            
            # Send the card embed
            await interaction.followup.send(embed=card_embed)

        self.stop()

    async def on_timeout(self):
        """Disables the view and buttons if the user doesn't interact in time."""
        if self.message and not self.opened:
            self.open_button.disabled = True
            self.open_button.label = "Expired"
            await self.message.edit(view=self)

# --- Cog ---
class Packs(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.card_cache: List[Dict[str, Any]] = []
        self.last_cache_update: Optional[datetime] = None
        self.cache_duration = timedelta(hours=1)

    async def get_cards(self) -> List[Dict[str, Any]]:
        if self.card_cache and self.last_cache_update and (datetime.now() - self.last_cache_update < self.cache_duration):
            return self.card_cache
        
        cards = await PackDatabaseService.fetch_all_cards()
        if cards:
            self.card_cache = cards
            self.last_cache_update = datetime.now()
        return self.card_cache

    async def select_random_card(self) -> Optional[Dict[str, Any]]:
        cards = await self.get_cards()
        if not cards: return None
        
        eligible_cards = [card for card in cards if 50 <= card.get('ovr', 0) <= 85]
        if not eligible_cards: return None
        
        weights = [get_drop_rate(card.get('ovr', 0)) for card in eligible_cards]
        if all(w == 0 for w in weights):
            weights = [1] * len(eligible_cards)
            
        return random.choices(eligible_cards, weights=weights, k=1)[0]

    @app_commands.command(name="pack", description=f"Buy a pack of {CARDS_IN_PACK} random cards for {PACK_COST_XP} XP Stars.")
    @check_maintenance()
    async def pack(self, interaction: discord.Interaction):
        user_id = str(interaction.user.id)

        if not await check_rate_limit(user_id, "pack", 1, COMMAND_COOLDOWN):
            await interaction.response.send_message("You're opening packs too quickly! Please wait a moment.", ephemeral=True)
            return

        await interaction.response.defer(thinking=True)

        loading_steps = [
            ("🔄 Checking inventory...", 0.6),
            ("📦 Preparing your pack...", 0.6),
            ("⚡ Selecting cards...", 0.8),
        ]
        loading_embed = discord.Embed(color=discord.Color.purple())
        for msg, delay in loading_steps:
            loading_embed.description = msg
            await interaction.edit_original_response(embed=loading_embed)
            await asyncio.sleep(delay)

        user_data = await PackDatabaseService.get_user_data(user_id)
        if not user_data:
            await interaction.followup.send("You don't have an account. Use `/reset` to create one.", ephemeral=True)
            return

        user_xp = user_data.get("xp_star", 0) if isinstance(user_data, dict) else 0
        if user_xp < PACK_COST_XP:
            await interaction.followup.send(f"You don't have enough XP Stars! You need **{PACK_COST_XP}** <:xpstar:1345629215088836669> but you only have **{user_xp}**.", ephemeral=True)
            return

        user_cards = user_data.get("cards", []) if isinstance(user_data, dict) else []
        if len(user_cards) + CARDS_IN_PACK > MAX_DROPDOWN_OPTIONS:
            await interaction.followup.send(
                f"Your inventory is too full to open a pack! You have {len(user_cards)} cards, and a pack adds {CARDS_IN_PACK}. This would exceed the display limit of {MAX_DROPDOWN_OPTIONS}. Please sell some cards first.",
                ephemeral=True
            )
            return

        pack_contents = []
        for _ in range(CARDS_IN_PACK):
            base_card = await self.select_random_card()
            if base_card:
                # We pass a dummy ID and level, as they get reassigned properly in the DB service
                new_card = create_card_dict(base_card, 0, 100)
                pack_contents.append(new_card)
        
        if not pack_contents:
            await interaction.followup.send("Sorry, we couldn't generate a pack at this time. Please try again later.", ephemeral=True)
            return

        success = await PackDatabaseService.process_pack_purchase(user_id, pack_contents, PACK_COST_XP)

        if not success:
            await interaction.followup.send("An error occurred while processing your purchase. Please try again.", ephemeral=True)
            return

        view = PackOpeningView(user_id, pack_contents)
        embed = discord.Embed(
            title="`📦 Standard Pack`",
            description=f"You purchased a pack for **{PACK_COST_XP}** <:xpstar:1345629215088836669>.\n\nClick the button below to reveal your **{CARDS_IN_PACK}** cards!",
            color=discord.Color.purple()
        )
        embed.set_footer(text="All cards will be revealed at once and added to your collection")
        embed.timestamp = datetime.now(timezone.utc)
        message = await interaction.followup.send(embed=embed, view=view)
        view.message = message

async def setup(bot: commands.Bot):
    await bot.add_cog(Packs(bot))
    logger.info("Packs cog loaded successfully")