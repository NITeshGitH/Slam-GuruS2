import discord
from discord.ui import Button, View, Select
from db import db
from config import active_sell_transactions
import logging
from utils import synchronize_selected_cards
from typing import Optional

logger = logging.getLogger(__name__)

class SellCardView(View):
    def __init__(self, card_data, user_id):
        super().__init__(timeout=60.0)
        self.card_data = card_data
        self.user_id = user_id
        self.sold = False
        self.cancelled = False
        self.message: Optional[discord.Message] = None

        self.clear_items()

        sell_button = Button(style=discord.ButtonStyle.gray, label="Sell", emoji="<:claim:1345629396215791616>", row=0)
        sell_button.callback = self.sell_button_callback
        self.add_item(sell_button)

        cancel_button = Button(style=discord.ButtonStyle.gray, label="Cancel", emoji="<:sell:1345627441351360574>", row=0)
        cancel_button.callback = self.cancel_button_callback
        self.add_item(cancel_button)

    async def on_timeout(self):
        if not self.sold and not self.cancelled:
            try:
                if self.message:
                    await self.message.edit(view=None) 
            except discord.NotFound:
                pass
            except Exception as e:
                logger.warning(f"Failed to clean up SellCardView message: {e}")
            if self.user_id in active_sell_transactions:
                active_sell_transactions.remove(self.user_id)

    async def sell_button_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("This is not your sale!", ephemeral=True)
            return

        # Disable buttons to prevent multiple clicks
        for item in self.children:
            if isinstance(item, Button):    
                item.disabled = True
        await interaction.response.edit_message(view=self)

        try:
            user_id = str(interaction.user.id)
            user_data = await db.users.find_one({"user_id": user_id})
            if not isinstance(user_data, dict):
                await interaction.followup.send("User data not found!", ephemeral=True)
                return

            card_id = self.card_data.get("_id")
            player_name = self.card_data.get("player_name")
            card_style = self.card_data.get("style", "")
            card_type = self.card_data.get("card_type", "")

            card_to_sell = next((card for card in user_data.get("cards", []) if card.get("_id") == card_id and card.get("player_name") == player_name and card.get("style", "") == card_style and card.get("card_type", "") == card_type), None) # type: ignore

            if not card_to_sell:
                await interaction.followup.send("Card not found in your collection!", ephemeral=True)
                return

            pull_filter = {
                "_id": card_id,
                "player_name": player_name,
                "style": card_style,
                "card_type": card_type
            }

            cards = user_data.get("cards", [])
            updated_cards = [card for card in cards if card.get("_id") != card_id]
                
            # Re-sort and re-index
            updated_cards = sorted(updated_cards, key=lambda x: (-x.get('ovr', 0), x.get('player_name', '').lower()))
            for i, card in enumerate(updated_cards):
                card["_id"] = i

            await db.users.update_one(
                {"user_id": user_id},
                {
                    "$set": {
                        "cards": updated_cards,
                        "total_cards": len(updated_cards)
                    },
                    "$inc": {"balance": self.card_data["sale_value"]},
                    "$pull": {"selected_cards": {"_id": card_id}}
                },
            )

            await synchronize_selected_cards(user_id, updated_cards)
                
            logger.info(f"[SELL] User {user_id} sold card '{player_name}' (ID: {card_id})")

            await interaction.edit_original_response(content=f"{interaction.user.mention} sold **{self.card_data['player_name']}**", view=None)
            self.sold = True

        except Exception as e:
            await interaction.followup.send("An error occurred while processing your sale.", ephemeral=True)
            logger.error(f"Error during sell_button_callback: {e}", exc_info=True)
        finally:
            if self.user_id in active_sell_transactions:
                active_sell_transactions.remove(self.user_id)

    async def cancel_button_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("This is not your sale!", ephemeral=True)
            return

        try:
            await interaction.response.edit_message(view=None)
        except Exception as e:
            logger.warning(f"Failed to remove view on cancel: {e}")
        self.cancelled = True
        if self.user_id in active_sell_transactions:
            active_sell_transactions.remove(self.user_id)


class MultipleCardSellSelect(Select):
    def __init__(self, cards):
        options = []
        for i, card in enumerate(cards):
            options.append(discord.SelectOption(
                label=f"{card['player_name']} (Type: {card['card_type']})",
                description=f"Sale Value: {card['sale_value']:,}",
                value=str(i),
                default=False
            ))

        super().__init__(
            placeholder="Choose a card to sell...",
            options=options,
            min_values=1,
            max_values=1
        )
        self.cards = cards

    async def callback(self, interaction: discord.Interaction):
        index = int(self.values[0])
        if index >= len(self.cards):
            await interaction.response.send_message("That card is no longer available.", ephemeral=True)
            return

        selected_card = self.cards[index]

        embed = discord.Embed(
            description=f"**Sale Value**: `{selected_card['sale_value']:,}` <:wcoin:1345744175068352543>",
            color=discord.Color.blue()
        )

        if selected_card.get("card_image_url"):
            embed.set_image(url=selected_card["card_image_url"])

        new_view = SellCardView(selected_card, str(interaction.user.id))
        new_view.message = interaction.message
        await interaction.response.edit_message(embed=embed, view=new_view)

class MultipleCardSellView(View):
    def __init__(self, cards, user_id):
        super().__init__(timeout=60.0)
        self.cards = cards
        self.user_id = user_id
        self.sold = False
        self.cancelled = False
        self.message: Optional[discord.Message] = None
        self.add_item(MultipleCardSellSelect(cards))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("You cannot use this selection!", ephemeral=True)
            return False
        return True

    async def on_timeout(self):
        if not self.sold and not self.cancelled:
            try:
                if self.message:
                    await self.message.edit(view=None) 
            except discord.NotFound:
                pass
            except Exception as e:
                logger.warning(f"Failed to clean up MultipleCardSellView message: {e}")
        if self.user_id in active_sell_transactions:
            active_sell_transactions.remove(self.user_id)