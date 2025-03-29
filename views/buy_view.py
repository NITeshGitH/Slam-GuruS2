import discord
from discord.ui import Button, View, Select
from config import users_collection, active_buy_transactions
from bson import ObjectId  # Import ObjectId for generating unique IDs

class BuyCardView(View):
    def __init__(self, card_data, user_balance, user_id):
        super().__init__(timeout=60.0)
        self.card_data = card_data
        self.user_balance = user_balance
        self.user_id = user_id
        self.purchased = False
        self.cancelled = False
        
        # Replace default buttons with custom emoji buttons
        self.clear_items()
        
        # Add buy button with claim emoji
        buy_button = Button(style=discord.ButtonStyle.gray, label="Buy", emoji="<:claim:1345629396215791616>", row=0)
        buy_button.callback = self.buy_button_callback
        self.add_item(buy_button)
        
        # Add cancel button with sell emoji
        cancel_button = Button(style=discord.ButtonStyle.gray, label="Cancel", emoji="<:sell:1345627441351360574>", row=0)
        cancel_button.callback = self.cancel_button_callback
        self.add_item(cancel_button)
        
    async def on_timeout(self):
        if not self.purchased and not self.cancelled:
            # Just remove the buttons without changing the embed
            await self.message.edit(view=None)
            if self.user_id in active_buy_transactions:
                active_buy_transactions.remove(self.user_id)
    
    async def buy_button_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("This is not your purchase!", ephemeral=True)
            return

        try:
            # Get user's current balance
            user_data = await users_collection.find_one({"user_id": self.user_id})
            if not user_data:
                await interaction.response.send_message("User data not found!", ephemeral=True)
                return

            current_balance = user_data.get("balance", 0)
            if current_balance < self.card_data["value"]:
                await interaction.response.send_message(
                    f"You don't have enough coins! You need {self.card_data['value']:,} <:wcoin:1345744175068352543>",
                    ephemeral=True
                )
                return

            # Update user's balance and add card to collection
            new_balance = current_balance - self.card_data["value"]
            
            # Get the next unique ID for the new card
            user_cards = user_data.get("cards", [])
            next_id = 1
            if user_cards:
                next_id = max(int(card.get("_id", 0)) for card in user_cards) + 1
            
            # Create new card with unique ID at the top of the document
            new_card = {"_id": next_id}  # Start with _id field
            # Add the rest of the fields from card_data
            for key, value in self.card_data.items():
                if key != "_id":  # Skip _id if it exists in original data
                    new_card[key] = value
            new_card["level"] = 0
            new_card["moves"] = []  # Initialize empty moves array
            
            # Update user's data
            await users_collection.update_one(
                {"user_id": self.user_id},
                {
                    "$set": {"balance": new_balance},
                    "$push": {"cards": new_card},
                    "$inc": {"total_cards": 1}
                }
            )
            
            # Update the message content directly with the purchase confirmation
            await interaction.response.edit_message(
                content=f"{interaction.user.mention} purchased **{self.card_data['player_name']}**", 
                view=None
            )
            
            self.purchased = True
            if self.user_id in active_buy_transactions:
                active_buy_transactions.remove(self.user_id)
            
        except Exception as e:
            await interaction.response.send_message("An error occurred while processing your purchase.", ephemeral=True)
            
    async def cancel_button_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("This is not your purchase!", ephemeral=True)
            return
            
        # Remove all buttons by setting view to None
        await interaction.response.edit_message(view=None)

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
                default=False,
                disabled=already_owns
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
                await interaction.response.edit_message(embed=embed, view=None)
                if self.view.user_id in active_buy_transactions:
                    active_buy_transactions.remove(self.view.user_id)
                return

        self.view.cancelled = True
        
        if self.user_balance < selected_card["value"]:
            await interaction.response.send_message(
                f"You don't have enough coins to buy this card! You need {selected_card['value']:,} <:wcoin:1345744175068352543>", 
                ephemeral=True
            )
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
            await self.message.edit(embed=embed, view=None) 
            if self.user_id in active_buy_transactions:
                active_buy_transactions.remove(self.user_id)