import discord
from discord.ui import Button, View, Select
from db import db
from config import active_buy_transactions, CARD_INVENTORY_LIMIT
from utils import synchronize_selected_cards
from typing import Optional


def create_card_dict(base_card, card_id, level):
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
        "moves": []
    }


class BuyCardView(View):
    def __init__(self, card_data, user_balance, user_id):
        super().__init__(timeout=60.0)
        self.card_data = card_data
        self.user_balance = user_balance
        self.user_id = user_id
        self.purchased = False
        self.message: Optional[discord.Message] = None
        self.cancelled = False
        self.clear_items()
        
        buy_button = Button(style=discord.ButtonStyle.gray, label="Buy", emoji="<:claim:1345629396215791616>", row=0)
        buy_button.callback = self.buy_button_callback
        self.add_item(buy_button)
        
        cancel_button = Button(style=discord.ButtonStyle.gray, label="Cancel", emoji="<:sell:1345627441351360574>", row=0)
        cancel_button.callback = self.cancel_button_callback
        self.add_item(cancel_button)
        
    async def on_timeout(self):
        if not self.purchased and not self.cancelled:
            # Create empty view instead of None
            if self.message:
                empty_view = discord.ui.View()
                # Just remove the buttons without changing the embed
                await self.message.edit(view=empty_view)
            if self.user_id in active_buy_transactions:
                active_buy_transactions.remove(self.user_id)
    
    async def buy_button_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("This is not your purchase!", ephemeral=True)
            return

        # Disable buttons to prevent multiple clicks
        for item in self.children:
            if isinstance(item, Button):
                item.disabled = True
        await interaction.response.edit_message(view=self)

        try:
            # Get user's current balance
            user_data = await db.users.find_one({"user_id": self.user_id})
            if not user_data:
                await interaction.response.send_message("User data not found!", ephemeral=True)
                return

            current_balance = user_data.get("balance", 0) if isinstance(user_data, dict) else 0
            if current_balance < self.card_data["value"]:
                await interaction.followup.send(
                    f"You don't have enough coins! You need {self.card_data['value']:,} <:wcoin:1345744175068352543>",
                    ephemeral=True
                )
                return
            new_balance = current_balance - self.card_data["value"]
            
            # Get the next unique ID for the new card
            user_cards = user_data.get("cards", []) if isinstance(user_data, dict) else []
            next_id = 1
            if user_cards:
                next_id = max(int(card.get("_id", 0)) for card in user_cards) + 1
            
            
            if len(user_cards) >= CARD_INVENTORY_LIMIT:
                if self.message:
                    await self.message.edit(
                        content=f"{interaction.user.mention} stars limit has been reached!",
                        view=None
                    )
                return

            new_card = create_card_dict(self.card_data, next_id, 100)
            user_cards.append(new_card)
            # Sort by OVR descending, then by player_name
            sorted_cards = sorted(user_cards, key=lambda x: (-x.get('ovr', 0), x.get('player_name', '').lower()))

            # Reassign _id values sequentially
            for i, card in enumerate(sorted_cards):
                card["_id"] = i

            # Synchronize selected_cards with the updated card IDs
            await synchronize_selected_cards(self.user_id, sorted_cards)

            await db.users.update_one(
                {"user_id": self.user_id},
                {
                    "$set": {
                        "balance": new_balance,
                        "cards": sorted_cards,
                        "total_cards": len(sorted_cards)
                    },
                }
            )
            
            # Update the message content directly with the purchase confirmation
            await interaction.edit_original_response(
                content=f"{interaction.user.mention} purchased **{self.card_data['player_name']}**", 
                view=None
            )
            
            self.purchased = True
            if self.user_id in active_buy_transactions:
                active_buy_transactions.remove(self.user_id)
            
        except Exception as e:
            await interaction.followup.send("An error occurred while processing your purchase.", ephemeral=True)
            
    async def cancel_button_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("This is not your purchase!", ephemeral=True)
            return
            
        # Remove all buttons by setting view to empty view
        empty_view = discord.ui.View()
        await interaction.response.edit_message(view=empty_view)
        
        # Set cancelled flag and remove from active transactions
        self.cancelled = True
        if self.user_id in active_buy_transactions:
            active_buy_transactions.remove(self.user_id)

class MultipleCardBuySelect(Select):
    def __init__(self, cards, user_balance, user_cards):
        options = []
        for i, card in enumerate(cards):
            can_afford = user_balance >= card["value"]
            already_owns = card.get("already_owns", False)
            
            description_parts = []
            if already_owns:
                description_parts.append("Already owned")
            elif not can_afford:
                description_parts.append("Can't afford")
                
            price_text = f"Price: {card['value']:,}"
            if description_parts:
                description = f"{price_text} ({', '.join(description_parts)})"
            else:
                description = price_text
                
            options.append(discord.SelectOption(
                label=f"{card['player_name']} (Type: {card['card_type']})",
                description=description,
                value=str(i),
                default=False
            ))
        
        super().__init__(
            placeholder="Choose a card to buy...",
            options=options,
            min_values=1,
            max_values=1
        )
        self.cards = cards
        self.user_balance = user_balance
        self.user_cards = user_cards

    async def callback(self, interaction: discord.Interaction):
        if not self.view:
            return

        selected_card = self.cards[int(self.values[0])]
        
        # Check if user already owns this card (should be disabled in UI, but double-check)
        for card in self.user_cards:
            if (card["player_name"].lower() == selected_card["player_name"].lower() and 
                card["card_type"] == selected_card["card_type"]):
                embed = discord.Embed(
                    title="Card Already Owned",
                    description=f"You already own {selected_card['player_name']} ({selected_card['card_type']}).",
                    color=discord.Color.red()
                )
                embed.set_footer(text="⭐ Player is already exist in stars")
                # Use empty view instead of None
                empty_view = discord.ui.View()
                await interaction.response.edit_message(embed=embed, view=empty_view)
                if self.view.user_id in active_buy_transactions:
                    active_buy_transactions.remove(self.view.user_id)
                return

        self.view.cancelled = True
        
        if self.user_balance < selected_card["value"]:
            # Create insufficient balance embed with no buttons
            embed = discord.Embed(
                description=f"**Price**: `{selected_card['value']:,}` <:wcoin:1345744175068352543>",
                color=discord.Color.blue()
            )
            
            if selected_card.get("card_image_url"):
                embed.set_image(url=selected_card["card_image_url"])
                
            embed.set_footer(text=f"⚠️ Insufficient balance! You need {selected_card['value'] - self.user_balance:,} more coins.")
            
            # Remove from active transactions and use empty view
            if self.view.user_id in active_buy_transactions:
                active_buy_transactions.remove(self.view.user_id)
            
            # Use empty view instead of None
            empty_view = discord.ui.View()
            await interaction.response.edit_message(embed=embed, view=empty_view)
            return
        
        # Create embed
        embed = discord.Embed(
            description=f"**Price**: `{selected_card['value']:,}` <:wcoin:1345744175068352543>",
            color=discord.Color.blue()
        )
        
        # Use the URL for the image
        if selected_card.get("card_image_url"):
            embed.set_image(url=selected_card["card_image_url"])
            
        # Create new view with buy button
        new_view = BuyCardView(selected_card, self.user_balance, str(interaction.user.id))
        new_view.message = self.view.message

        #  When purchase is successful in BuyCardView
        if new_view.purchased:
            self.view.purchased = True
            
        await interaction.response.edit_message(embed=embed, view=new_view)

class MultipleCardBuyView(View):
    def __init__(self, cards, user_balance, user_id, user_cards):
        super().__init__(timeout=60.0)
        self.cards = cards
        self.user_balance = user_balance
        self.user_id = user_id
        self.user_cards = user_cards
        self.purchased = False
        self.cancelled = False
        self.message: Optional[discord.Message] = None
        self.add_item(MultipleCardBuySelect(cards, user_balance, user_cards))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        # Check if the user interacting is the one who initiated the command
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("You cannot use this selection!", ephemeral=True)
            return False
        return True
    
    async def on_timeout(self):
        # Only show timeout message if not cancelled purchase
        if not self.purchased and not self.cancelled:
            embed = discord.Embed(
                title="Selection Timed Out!",
                description="You took too long to select a card. Please try again.",
                color=discord.Color.red()
            )
            if self.message:
                # Create empty view instead of None
                empty_view = discord.ui.View()
                await self.message.edit(embed=embed, view=empty_view) 
            if self.user_id in active_buy_transactions:
                active_buy_transactions.remove(self.user_id)