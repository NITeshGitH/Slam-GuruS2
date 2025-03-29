import discord
from discord.ui import Button, View, Select
from config import users_collection, active_sell_transactions
from bson import ObjectId
import logging

logger = logging.getLogger(__name__)

class SellCardView(View):
    def __init__(self, card_data, user_id):
        super().__init__(timeout=60.0)
        self.card_data = card_data
        self.user_id = user_id
        self.sold = False
        self.cancelled = False
        
        # Replace default buttons with custom emoji buttons
        self.clear_items()
        
        # Add sell button with sell emoji
        sell_button = Button(style=discord.ButtonStyle.gray, label="Sell", emoji="<:claim:1345629396215791616>", row=0)
        sell_button.callback = self.sell_button_callback
        self.add_item(sell_button)
        
        # Add cancel button with cancel emoji
        cancel_button = Button(style=discord.ButtonStyle.gray, label="Cancel", emoji="<:sell:1345627441351360574>", row=0)
        cancel_button.callback = self.cancel_button_callback
        self.add_item(cancel_button)

    async def on_timeout(self):
        if not self.sold and not self.cancelled:
            # Just remove the buttons without changing the embed
            await self.message.edit(view=None)
            if self.user_id in active_sell_transactions:
                active_sell_transactions.remove(self.user_id)

    async def sell_button_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("This is not your sale!", ephemeral=True)
            return
        
        try:
            user_id = str(interaction.user.id)

            # Fetch the user's current cards
            user_data = await users_collection.find_one({"user_id": user_id})
            if not user_data:
                await interaction.response.send_message("User data not found!", ephemeral=True)
                return
                
            # Get key card attributes for precise matching
            card_id = self.card_data.get("_id")
            player_name = self.card_data.get("player_name")
            card_style = self.card_data.get("style", "")
            card_type = self.card_data.get("card_type", "")
            
            # Find the card with matching attributes
            card_to_sell = None
            for card in user_data.get("cards", []):
                if (card.get("_id") == card_id and 
                    card.get("player_name") == player_name and
                    card.get("style", "") == card_style and
                    card.get("card_type", "") == card_type):
                    card_to_sell = card
                    break
                    
            if not card_to_sell:
                await interaction.response.send_message("Card not found in your collection!", ephemeral=True)
                return

            # Create the pull filter with multiple fields for precise matching
            pull_filter = {
                "_id": card_id,
                "player_name": player_name,
                "style": card_style,
                "card_type": card_type
            }
            
            # Try the $pull operation with multiple field matching
            try:
                # First attempt with MongoDB $pull using multiple fields
                result = await users_collection.update_one(
                    {"user_id": user_id},
                    {
                        "$pull": {"cards": pull_filter},
                        "$inc": {
                            "balance": self.card_data["sale_value"],
                            "total_cards": -1
                        }
                    }
                )
                
                # Also try to remove from selected_cards
                await users_collection.update_one(
                    {"user_id": user_id},
                    {"$pull": {"selected_cards": pull_filter}}
                )
                
                if result.modified_count == 0:
                    # If MongoDB $pull failed, use the Python filtering approach
                    cards = user_data.get("cards", [])
                    original_count = len(cards)
                    
                    # Filter out the card with matching criteria
                    updated_cards = [
                        card for card in cards 
                        if not (card.get("_id") == card_id and 
                               card.get("player_name") == player_name and
                               card.get("style", "") == card_style and
                               card.get("card_type", "") == card_type)
                    ]
                    
                    new_count = len(updated_cards)
                    
                    if original_count == new_count:
                        await interaction.response.send_message("Could not find the card to remove!", ephemeral=True)
                        return
                        
                    # Update the user document with the filtered cards
                    result = await users_collection.update_one(
                        {"user_id": user_id},
                        {
                            "$set": {"cards": updated_cards},
                            "$inc": {
                                "balance": self.card_data["sale_value"],
                                "total_cards": -1
                            }
                        }
                    )
                    
                    # Also remove from selected_cards if needed
                    selected_cards = user_data.get("selected_cards", [])
                    updated_selected = [
                        card for card in selected_cards 
                        if not (card.get("_id") == card_id and 
                               card.get("player_name") == player_name and
                               card.get("style", "") == card_style and
                               card.get("card_type", "") == card_type)
                    ]
                    
                    if len(selected_cards) != len(updated_selected):
                        await users_collection.update_one(
                            {"user_id": user_id},
                            {"$set": {"selected_cards": updated_selected}}
                        )
                    
                    if result.modified_count == 0:
                        await interaction.response.send_message("Failed to update your account. Please try again.", ephemeral=True)
                        return
                    
                    # Reindex all remaining cards
                    try:
                        # Get the updated user data
                        updated_user_data = await users_collection.find_one({"user_id": user_id})
                        if updated_user_data and "cards" in updated_user_data:
                            cards = updated_user_data["cards"]
                            # Reindex all cards starting from 0
                            for i, card in enumerate(cards):
                                card["_id"] = i
                            
                            # Update the user document with reindexed cards
                            await users_collection.update_one(
                                {"user_id": user_id},
                                {"$set": {"cards": cards}}
                            )
                            
                            # Also reindex selected cards if they exist
                            if "selected_cards" in updated_user_data:
                                selected_cards = updated_user_data["selected_cards"]
                                for i, card in enumerate(selected_cards):
                                    card["_id"] = i
                                await users_collection.update_one(
                                    {"user_id": user_id},
                                    {"$set": {"selected_cards": selected_cards}}
                                )
                    except Exception as e:
                        logger.error(f"Error reindexing cards: {e}")
                        # Don't fail the sale if reindexing fails, just log the error
            
            except Exception as e:
                await interaction.response.send_message(f"Database error: {str(e)}", ephemeral=True)
                return
                
            # Update the message content directly with the sale confirmation
            await interaction.response.edit_message(
                content=f"{interaction.user.mention} sold **{self.card_data['player_name']}**", 
                view=None
            )
            
            self.sold = True
            if self.user_id in active_sell_transactions:
                active_sell_transactions.remove(self.user_id)
                
        except Exception as e:
            await interaction.response.send_message("An error occurred while processing your sale.", ephemeral=True)
            
    async def cancel_button_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("This is not your sale!", ephemeral=True)
            return
            
        # Remove all buttons by setting view to None
        await interaction.response.edit_message(view=None)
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
        selected_card = self.cards[int(self.values[0])]

        self.view.cancelled = True
        
        # Create confirmation embed
        embed = discord.Embed(
            description=f"**Sale Value**: `{selected_card['sale_value']:,}` <:wcoin:1345744175068352543>",
            color=discord.Color.blue()
        )
        
        # Use the card image URL directly instead of file attachment
        if selected_card.get("card_image_url"):
            embed.set_image(url=selected_card["card_image_url"])
        
        # Create new view with sell button
        new_view = SellCardView(selected_card, str(interaction.user.id))
        new_view.message = self.view.message
        if new_view.sold:
            self.view.sold = True
        await interaction.response.edit_message(embed=embed, view=new_view)

class MultipleCardSellView(View):
    def __init__(self, cards, user_id):
        super().__init__(timeout=60.0)
        self.cards = cards
        self.user_id = user_id  # Store user_id if needed for further processing
        self.sold = False
        self.cancelled = False
        self.add_item(MultipleCardSellSelect(cards))
        
    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("You cannot use this selection!", ephemeral=True)
            return False
        return True

    async def on_timeout(self):
        if not self.sold and not self.cancelled:
            # Just remove the buttons without changing the embed
            await self.message.edit(view=None)
            if self.user_id in active_sell_transactions:
                active_sell_transactions.remove(self.user_id)
