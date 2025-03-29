import discord
from discord.ext import commands
from discord import app_commands
from operator import itemgetter
from config import users_collection
from discord.ui import Button, View
import logging

logger = logging.getLogger(__name__)

# Style emoji mapping
STYLE_EMOJIS = {
    "High Flyer": "▲",
    "Brawler": "▼",
    "Heavyweight": "▶",
    "Technician": "◀"
}

# Type emoji mapping
TYPE_EMOJIS = {
    "Alumni": "🅐",
    "Legendary": "🅛",
    "Special": "🅢",
    "Base": "🅑"
}

class CardPaginationView(View):
    def __init__(self, cards, timeout = 180):
        super().__init__(timeout=timeout)
        self.cards = cards
        self.current_page = 0
        self.cards_per_page = 10
        self.total_pages = (len(cards) - 1) // self.cards_per_page + 1

        # add buttons
        self.prev_button = Button(label="⬅️", style=discord.ButtonStyle.gray)
        self.next_button = Button(label="➡️", style=discord.ButtonStyle.gray)

        self.prev_button.callback = self.prev_callback
        self.next_button.callback = self.next_callback

        self.update_buttons()
        self.add_item(self.prev_button)
        self.add_item(self.next_button)
    def update_buttons(self):
        # Disble/Enable buttons based on current page
        self.prev_button.disabled = self.current_page == 0
        self.next_button.disabled = self.current_page >= self.total_pages - 1
    def get_current_page_embed(self, user_name):
        start_idx = self.current_page * self.cards_per_page
        page_cards = self.cards[start_idx:start_idx + self.cards_per_page]

        embed = discord.Embed(
            title=f"{user_name}'s Card Collection",
            description=f"Total Cards: {len(self.cards)} | Page {self.current_page + 1}/{self.total_pages}",
            color=discord.Color.blue()
        )

        # Create a table header
        table_header = "ID | Name | Type | Style | Rating | Value | Bin | Level"
        table_content = "\n"

        # Add each card as a row in the table
        for i, card in enumerate(page_cards):
            # Use incremental ID instead of database ID
            card_id = start_idx + i + 1
            
            # Format name to show only first name and pad to exactly 12 characters
            full_name = card['player_name']
            # Split the name and take only the first part
            first_name = full_name.split()[0] if full_name else ""
            if len(first_name) > 12:
                first_name = first_name[:12]
            # Pad with spaces to make exactly 12 characters
            name = first_name.ljust(12)
            
            # Get type emoji
            card_type_text = card.get('card_type', 'N/A')
            card_type = TYPE_EMOJIS.get(card_type_text, card_type_text)
            
            # Get style emoji only
            style_text = card.get('style', 'N/A')
            style = STYLE_EMOJIS.get(style_text, style_text)
            
            rating = card.get('ovr', 'N/A')
            value = f"{card.get('value', 0):,}"
            sale_value = f"{card.get('sale_value', 0):,}"
            level = card.get('level', 0)
            
            # Add row to table
            table_content += f"{card_id} | {name} | {card_type} | {style} | {rating} | {value} | {sale_value} | {level}\n"

        embed.add_field(name=f"{table_header}\n", value=f"\n{table_content}\n", inline=False)
        
        # Add note about using train command
        embed.set_footer(text="Use /train command to teach moves to your cards")
        
        return embed
    async def prev_callback(self, interaction: discord.Interaction):
        if self.current_page > 0:
            self.current_page -= 1
            self.update_buttons()
            embed = self.get_current_page_embed(interaction.user.name)
            await interaction.response.edit_message(embed=embed, view=self)
    async def next_callback(self, interaction: discord.Interaction):
        if self.current_page < self.total_pages - 1:
            self.current_page += 1
            self.update_buttons()
            embed = self.get_current_page_embed(interaction.user.name)
            await interaction.response.edit_message(embed=embed, view=self)
    async def on_timeout(self):
        # disable all buttons when timeout occurs
        for child in self.children:
            child.disabled = True
        try:
            await self.message.edit(view=self)
        except Exception as e:
            logger.error(f"Error in pagination timeout: {e}")
class Stars(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="stars", description="Show your card collection")
    async def stars(self, interaction: discord.Interaction):
        user_id = str(interaction.user.id)

        # Check if the user exists in the database
        user_data = await users_collection.find_one({"user_id": user_id})

        if not user_data:
            await interaction.response.send_message("You don't have an account. Please use the `/reset` command to create one.", ephemeral=True)
            return
        
        if "cards" not in user_data or not user_data["cards"]:
            await interaction.response.send_message("You don't have any cards in your collection!", ephemeral=True)
            return
        
        try:
            # Sort cards by power in descending order
            sorted_cards = sorted(user_data["cards"], key=itemgetter("ovr"), reverse=True)
            
            # Create pagination view
            view = CardPaginationView(sorted_cards)
            embed = view.get_current_page_embed(interaction.user.name)

            await interaction.response.send_message(embed=embed, view=view)
            view.message = await interaction.original_response()

        except Exception as e:
            logger.error(f"Error in stars command: {e}")
            await interaction.response.send_message(
                "An error occurred while showing your card collection. Please try again.",
                ephemeral=True
            )

async def setup(bot):
    await bot.add_cog(Stars(bot))
