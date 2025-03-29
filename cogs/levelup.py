import discord
from discord.ext import commands
from discord import app_commands
from discord.ui import Select, View, Button
from config import users_collection
import logging

logger = logging.getLogger(__name__)

class CardSelect(Select):
    def __init__(self, cards, user_id):
        options = []
        for card in cards:
            # Only show cards that aren't max level
            if card.get('level', 0) < 100:
                options.append(discord.SelectOption(
                    label=f"{card['player_name']} (Level {card.get('level', 0)})",
                    description=f"Next level requires {card.get('level', 0) + 1} XP Stars",
                    value=str(card['_id']),
                    default=False
                ))
        
        super().__init__(
            placeholder="Choose a card to level up...",
            options=options,
            min_values=1,
            max_values=1
        )
        self.cards = cards
        self.user_id = user_id

    async def callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("You cannot use this selection!", ephemeral=True)
            return

        selected_card = next(card for card in self.cards if str(card['_id']) == self.values[0])
        current_level = selected_card.get('level', 0)
        next_level = current_level + 1
        xp_stars_needed = next_level

        # Get user's current XP Stars
        user_data = await users_collection.find_one({"user_id": self.user_id})
        current_xp_stars = user_data.get('xp_star', 0)

        if current_xp_stars < xp_stars_needed:
            await interaction.response.send_message(
                f"You need {xp_stars_needed} XP Stars to level up this card, but you only have {current_xp_stars} XP Stars!",
                ephemeral=True
            )
            return
            
        # Show confirmation
        confirm_view = ConfirmLevelUpView(self.user_id, selected_card, current_level, next_level, xp_stars_needed, current_xp_stars)
        
        embed = discord.Embed(
            title="Confirm Level Up",
            description=f"Are you sure you want to level up **{selected_card['player_name']}** from level {current_level} to level {next_level}?\nThis will cost {xp_stars_needed} XP Stars.",
            color=discord.Color.gold()
        )
        embed.add_field(name="Current XP Stars", value=str(current_xp_stars), inline=True)
        embed.add_field(name="Remaining After Level Up", value=str(current_xp_stars - xp_stars_needed), inline=True)
        
        if selected_card.get("card_image_url"):
            embed.set_image(url=selected_card["card_image_url"])
        
        await interaction.response.edit_message(embed=embed, view=confirm_view)
        confirm_view.message = await interaction.original_response()

class ConfirmLevelUpView(View):
    def __init__(self, user_id, card, current_level, next_level, xp_stars_needed, current_xp_stars):
        super().__init__(timeout=60.0)
        self.user_id = user_id
        self.card = card
        self.current_level = current_level
        self.next_level = next_level
        self.xp_stars_needed = xp_stars_needed
        self.current_xp_stars = current_xp_stars
        self.message = None
        
        # Add confirm button
        confirm_button = Button(style=discord.ButtonStyle.gray, label="Confirm", emoji="<:claim:1345629396215791616>", custom_id="confirm")
        confirm_button.callback = self.confirm_callback
        self.add_item(confirm_button)
        
        # Add cancel button
        cancel_button = Button(style=discord.ButtonStyle.gray, label="Cancel", emoji="<:sell:1345627441351360574>", custom_id="cancel")
        cancel_button.callback = self.cancel_callback
        self.add_item(cancel_button)
    
    async def confirm_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("You cannot use this button!", ephemeral=True)
            return
            
        # Get the user's data to check if the card is in selected_cards
        user_data = await users_collection.find_one({"user_id": self.user_id})
        selected_cards = user_data.get("selected_cards", [])
        
        # Check if the card is in the selected_cards array
        is_selected = False
        selected_card_index = -1
        for i, card in enumerate(selected_cards):
            if str(card.get('_id', '')) == str(self.card['_id']):
                is_selected = True
                selected_card_index = i
                break
                
        # Prepare update operations
        update_operations = {
            "$inc": {
                "cards.$.level": 1,
                "xp_star": -self.xp_stars_needed
            }
        }
        
        # If the card is in selected_cards, update it there too
        if is_selected:
            update_operations["$inc"][f"selected_cards.{selected_card_index}.level"] = 1
            
        # Update card level and deduct XP Stars
        result = await users_collection.update_one(
            {
                "user_id": self.user_id,
                "cards._id": self.card['_id']
            },
            update_operations
        )

        if result.modified_count > 0:
            embed = discord.Embed(
                title="Card Leveled Up!",
                description=f"**{self.card['player_name']}** has reached level {self.next_level}!",
                color=discord.Color.green()
            )
            embed.add_field(name="XP Stars Used", value=f"{self.xp_stars_needed}", inline=True)
            embed.add_field(name="Remaining XP Stars", value=f"{self.current_xp_stars - self.xp_stars_needed}", inline=True)
            
            # Add a note if the card is in selected team
            if is_selected:
                embed.add_field(name="Team Status", value="✅ This card is in your team and has been updated.", inline=False)
            
            if self.card.get("card_image_url"):
                embed.set_image(url=self.card["card_image_url"])
            
            await interaction.response.edit_message(embed=embed, view=None)
        else:
            await interaction.response.send_message(
                "Failed to level up the card. Please try again.",
                ephemeral=True
            )
    
    async def cancel_callback(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message("You cannot use this button!", ephemeral=True)
            return
            
        embed = discord.Embed(
            title="Level Up Cancelled",
            description="You decided not to level up this card.",
            color=discord.Color.red()
        )
        await interaction.response.edit_message(embed=embed, view=None)

    async def on_timeout(self):
        if self.message:
            embed = discord.Embed(
                title="Level Up Timed Out",
                description="You took too long to confirm. Level up cancelled.",
                color=discord.Color.red()
            )
            await self.message.edit(embed=embed, view=None)

class CardSelectView(View):
    def __init__(self, cards, user_id):
        super().__init__(timeout=60.0)
        self.add_item(CardSelect(cards, user_id))
        self.message = None
        
    async def on_timeout(self):
        if self.message:
            embed = discord.Embed(
                title="Selection Timed Out",
                description="You took too long to select a card. Please try again.",
                color=discord.Color.red()
            )
            await self.message.edit(embed=embed, view=None)

class LevelUp(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="levelup", description="Level up a card using XP Stars")
    async def levelup(self, interaction: discord.Interaction, card_name: str):
        user_id = str(interaction.user.id)
        
        # Check if the user exists in the database
        user_data = await users_collection.find_one({"user_id": user_id})
        if not user_data:
            await interaction.response.send_message(
                "You don't have an account. Please use the `/reset` command to create one.",
                ephemeral=True
            )
            return

        # Get all cards matching the name (case insensitive)
        cards = [
            card for card in user_data.get("cards", [])
            if card["player_name"].lower() == card_name.lower()
        ]

        if not cards:
            await interaction.response.send_message(
                f"You don't have any cards named '{card_name}'!",
                ephemeral=True
            )
            return

        # Filter out max level cards
        available_cards = [card for card in cards if card.get('level', 0) < 100]
        
        if not available_cards:
            await interaction.response.send_message(
                f"All your '{card_name}' cards are already at max level (100)!",
                ephemeral=True
            )
            return

        if len(available_cards) == 1:
            # If only one card, proceed directly to level up confirmation
            card = available_cards[0]
            current_level = card.get('level', 0)
            next_level = current_level + 1
            xp_stars_needed = next_level

            # Check if user has enough XP Stars
            current_xp_stars = user_data.get('xp_star', 0)
            if current_xp_stars < xp_stars_needed:
                await interaction.response.send_message(
                    f"You need {xp_stars_needed} XP Stars to level up this card, but you only have {current_xp_stars} XP Stars!",
                    ephemeral=True
                )
                return
                
            # Show confirmation
            confirm_view = ConfirmLevelUpView(user_id, card, current_level, next_level, xp_stars_needed, current_xp_stars)
            
            embed = discord.Embed(
                title="Confirm Level Up",
                description=f"Are you sure you want to level up **{card['player_name']}** from level {current_level} to level {next_level}?\nThis will cost {xp_stars_needed} XP Stars.",
                color=discord.Color.gold()
            )
            embed.add_field(name="Current XP Stars", value=str(current_xp_stars), inline=True)
            embed.add_field(name="Remaining After Level Up", value=str(current_xp_stars - xp_stars_needed), inline=True)
            
            if card.get("card_image_url"):
                embed.set_image(url=card["card_image_url"])
            
            await interaction.response.send_message(embed=embed, view=confirm_view)
            confirm_view.message = await interaction.original_response()
        else:
            # If multiple cards, show selection menu
            embed = discord.Embed(
                title=f"Multiple {card_name} Cards Found",
                description="Please select which card you want to level up.",
                color=discord.Color.blue()
            )
            
            for card in available_cards:
                current_level = card.get('level', 0)
                next_level = current_level + 1
                embed.add_field(
                    name=f"Level {current_level} → {next_level}",
                    value=f"Requires {next_level} XP Stars",
                    inline=True
                )
            
            view = CardSelectView(available_cards, user_id)
            await interaction.response.send_message(embed=embed, view=view)
            view.message = await interaction.original_response()

async def setup(bot):
    await bot.add_cog(LevelUp(bot)) 