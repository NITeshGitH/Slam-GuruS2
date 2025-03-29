import discord
from discord.ui import Button, View, Select
from config import users_collection

class SelectCardView(View):
    def __init__(self, selected_card, user_id):
        super().__init__(timeout=60.0)
        self.card_data = selected_card
        self.selected = False
        self.user_id = user_id  # Store the user ID for validation

    @discord.ui.button(label="Select", style=discord.ButtonStyle.green)
    async def select_button(self, interaction: discord.Interaction, button: Button):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("You cannot use this button!", ephemeral=True)
            return
        
        # Check if a card is already selected
        current_selection = await users_collection.find_one({"user_id": str(interaction.user.id)}, {"selected_card": 1})
        
        if current_selection and current_selection.get("selected_card"):
            # Remove the previously selected card
            await users_collection.update_one(
                {"user_id": str(interaction.user.id)},
                {"$set": {"selected_card": None}}  # Clear the previous selection
            )

        # Update the user's selected card in the database
        await users_collection.update_one(
            {"user_id": str(interaction.user.id)},
            {"$set": {"selected_card": self.card_data}}
        )

        embed = discord.Embed(
            title="Card Selected!",
            description=f"You selected {self.card_data['player_name']} as your battle card!",
            color=discord.Color.green()
        )
        
        button.disabled = True
        self.selected = True
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.red)
    async def cancel_button(self, interaction: discord.Interaction, button: Button):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("You cannot use this button!", ephemeral=True)
            return
        
        embed = discord.Embed(
            title="Selection Cancelled",
            description="You have cancelled the card selection.",
            color=discord.Color.red()
        )
        
        self.selected = True  # Mark as selected to prevent further actions
        await interaction.response.edit_message(embed=embed, view=None)

    async def on_timeout(self):
        if not self.selected:
            embed = discord.Embed(
                title="Selection Timed Out!",
                description="You took too long to make a selection. Please try again.",
                color=discord.Color.red()
            )
            await self.message.edit(embed=embed, view=None)

class MultipleCardSelect(Select):
    def __init__(self, cards, user_id):
        options = []
        for i, card in enumerate(cards):
            options.append(discord.SelectOption(
                label=f"{card['player_name']} (Power: {card['pow']})",
                description=f"Type: {card['card_type']} | Total: {card['total_attribute']}",
                value=str(i)
            ))
        
        super().__init__(
            placeholder="Choose a card...",
            options=options,
            min_values=1,
            max_values=1
        )
        self.cards = cards
        self.user_id = user_id  # Store the user ID for validation

    async def callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("You cannot use this selection!", ephemeral=True)
            return
        
        selected_card = self.cards[int(self.values[0])]
        
        # Check if a card is already selected
        current_selection = await users_collection.find_one({"user_id": str(interaction.user.id)}, {"selected_card": 1})
        
        if current_selection and current_selection.get("selected_card"):
            # Remove the previously selected card
            await users_collection.update_one(
                {"user_id": str(interaction.user.id)},
                {"$set": {"selected_card": None}}  # Clear the previous selection
            )

        # Update the user's selected card in the database
        await users_collection.update_one(
            {"user_id": str(interaction.user.id)},
            {"$set": {"selected_card": selected_card}}
        )

        embed = discord.Embed(
            title="Card Selected!",
            description=f"You selected {selected_card['player_name']} as your battle card!",
            color=discord.Color.green()
        )
        
        self.view.selected = True  # Mark as selected
        self.disabled = True  # Disable the select menu
        await interaction.response.edit_message(embed=embed, view=self.view)

class MultipleCardView(View):
    def __init__(self, cards, user_id):
        super().__init__(timeout=60.0)
        self.selected = False
        self.add_item(MultipleCardSelect(cards, user_id))

    async def on_timeout(self):
        if not self.selected:
            embed = discord.Embed(
                title="Selection Timed Out!",
                description="You took too long to make a selection. Please try again.",
                color=discord.Color.red()
            )
            await self.message.edit(embed=embed, view=None)
