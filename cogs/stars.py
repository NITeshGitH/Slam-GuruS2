import discord
from discord.ext import commands
from discord import app_commands
from operator import itemgetter
from db import db
from config import check_rate_limit
from discord.ui import Button, View
import logging
import traceback
import asyncio
from functools import wraps
from utils import synchronize_selected_cards
from typing import Optional

# Set up logging with proper format
logger = logging.getLogger(__name__)

# Constants
COMMAND_COOLDOWN = 5  # seconds between stars command uses
PAGINATION_TIMEOUT = 180  # seconds for pagination view timeout
CARDS_PER_PAGE = 10  # number of cards to show per page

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

# Decorator for database operation retries
def with_database_retry(max_retries=3, retry_delay=1.0):
    def decorator(func):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            for attempt in range(max_retries):
                try:
                    return await func(*args, **kwargs)
                except Exception as e:
                    if attempt < max_retries - 1:
                        logger.warning(f"Database operation failed, retrying ({attempt+1}/{max_retries}): {e}")
                        await asyncio.sleep(retry_delay)
                    else:
                        logger.error(f"Database operation failed after {max_retries} attempts: {e}")
                        logger.error(traceback.format_exc())
                        raise
        return wrapper
    return decorator

# Database service class
class StarsDatabaseService:
    @staticmethod
    @with_database_retry()
    async def get_user_data(user_id): # type: ignore
        """Get user data with retry mechanism"""
        return await db.users.find_one({"user_id": user_id})

class CardPaginationView(View):
    def __init__(self, cards, user_id, timeout=PAGINATION_TIMEOUT):
        super().__init__(timeout=timeout)
        self.cards = cards
        self.user_id = user_id
        self.current_page = 0
        self.cards_per_page = CARDS_PER_PAGE
        self.total_pages = (len(cards) - 1) // self.cards_per_page + 1
        self.message: Optional[discord.Message] = None

        # add buttons
        self.prev_button = Button(label="⬅️", style=discord.ButtonStyle.gray)
        self.next_button = Button(label="➡️", style=discord.ButtonStyle.gray)

        self.prev_button.callback = self.prev_callback
        self.next_button.callback = self.next_callback

        self.update_buttons()
        self.add_item(self.prev_button)
        self.add_item(self.next_button)

    def update_buttons(self):
        # Disable/Enable buttons based on current page
        self.prev_button.disabled = self.current_page == 0
        self.next_button.disabled = self.current_page >= self.total_pages - 1

    def get_current_page_embed(self, user_name):
        try:
            start_idx = self.current_page * self.cards_per_page
            page_cards = self.cards[start_idx:start_idx + self.cards_per_page]

            embed = discord.Embed(
                title=f"{user_name}'s Card Collection",
                description=f"Total Cards: {len(self.cards)} | Page {self.current_page + 1}/{self.total_pages}",
                color=discord.Color.blue()
            )

            # Create a table header
            table_header = "```ID|Name|Type|Style|OVR|Value|Bin|Level```"
            table_content = "\n"

            # Add each card as a row in the table
            for i, card in enumerate(page_cards):
                # Use incremental ID instead of database ID
                card_id = card.get("_id","?")
                
                # Format name to show only first name and pad to exactly 12 characters
                full_name = card.get('player_name', 'Unknown')
                # Split the name and take only the first part
                first_name = full_name.split()[0] if full_name else ""
                
                name = first_name[:12].ljust(12)
                
                # Get type emoji
                card_type_text = card.get('card_type', 'N/A')
                card_type = TYPE_EMOJIS.get(card_type_text, card_type_text)
                
                # Get style emoji only
                style_text = card.get('style', 'N/A')
                style = STYLE_EMOJIS.get(style_text, style_text)
                
                rating = card.get('ovr', 'N/A')
                def format_number(num):
                    if num >= 1000000:
                        return f"{num/1000000:.1f}M".rjust(6)
                    elif num >= 1000:
                        return f"{num/1000:.1f}K".rjust(6)
                    else:
                        return str(num).rjust(6)

                value = format_number(card.get('value', 0))
                sale_value = format_number(card.get('sale_value', 0))
                level = str(card.get('level', 0)).rjust(3)
                
                # Add row to table
                table_content += f"{card_id}|{name}|{card_type}|{style}|{rating}|{value}|{sale_value}|{level}\n"

            embed.add_field(name=f"{table_header}\n", value=f"```yaml\n{table_content}\n```", inline=False)
            
            # Add note about using train command
            embed.set_footer(text="Use /train command to teach moves to your cards")
            
            return embed
        except Exception as e:
            logger.error(f"Error creating card page embed: {e}")
            logger.error(traceback.format_exc())
            # Return a simple error embed if something goes wrong
            error_embed = discord.Embed(
                title="Error Displaying Cards",
                description="An error occurred while displaying your cards. Please try again.",
                color=discord.Color.red()
            )
            return error_embed

    async def prev_callback(self, interaction: discord.Interaction):
        try:
            # Check if the interaction user is the command user
            if str(interaction.user.id) != self.user_id:
                await interaction.response.send_message(
                    "You cannot use these controls on someone else's card collection!",
                    ephemeral=True
                )
                logger.warning(f"User {interaction.user.id} attempted to use pagination controls belonging to {self.user_id}")
                return
                
            if self.current_page > 0:
                self.current_page -= 1
                self.update_buttons()
                embed = self.get_current_page_embed(interaction.user.name)
                await interaction.response.edit_message(embed=embed, view=self)
                logger.debug(f"User {self.user_id} navigated to page {self.current_page + 1} of cards")
        except Exception as e:
            logger.error(f"Error in pagination prev callback: {e}")
            logger.error(traceback.format_exc())
            try:
                await interaction.response.send_message(
                    "An error occurred while navigating pages. Please try again.",
                    ephemeral=True
                )
            except:
                pass

    async def next_callback(self, interaction: discord.Interaction):
        try:
            # Check if the interaction user is the command user
            if str(interaction.user.id) != self.user_id:
                await interaction.response.send_message(
                    "You cannot use these controls on someone else's card collection!",
                    ephemeral=True
                )
                logger.warning(f"User {interaction.user.id} attempted to use pagination controls belonging to {self.user_id}")
                return
                
            if self.current_page < self.total_pages - 1:
                self.current_page += 1
                self.update_buttons()
                embed = self.get_current_page_embed(interaction.user.name)
                await interaction.response.edit_message(embed=embed, view=self)
                logger.debug(f"User {self.user_id} navigated to page {self.current_page + 1} of cards")
        except Exception as e:
            logger.error(f"Error in pagination next callback: {e}")
            logger.error(traceback.format_exc())
            try:
                await interaction.response.send_message(
                    "An error occurred while navigating pages. Please try again.",
                    ephemeral=True
                )
            except:
                pass

    async def on_timeout(self):
        try:
            # disable all buttons when timeout occurs
            for child in self.children:
                if isinstance(child, discord.ui.Button):
                    child.disabled = True
                
            if self.message:
                await self.message.edit(view=self)
                logger.debug(f"Pagination view timed out for user {self.user_id}")
        except Exception as e:
            logger.error(f"Error in pagination timeout: {e}")
            logger.error(traceback.format_exc())

class Stars(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="stars", description="View your entire collection of superstar cards.")
    async def stars(self, interaction: discord.Interaction):
        user_id = str(interaction.user.id)
        
        try:
            # Check rate limit
            if not await check_rate_limit(user_id, "stars", 1, COMMAND_COOLDOWN):
                await interaction.response.send_message(
                    f"Please wait before using this command again.",
                    ephemeral=True
                )
                logger.warning(f"Rate limit hit for user {user_id} on stars command")
                return
                
            # Defer response due to potential database operations
            await interaction.response.defer(thinking=True)
            
            try:
                # Check if the user exists in the database
                user_data = await StarsDatabaseService.get_user_data(user_id)
            except Exception as e:
                logger.error(f"Error fetching user data: {e}")
                logger.error(traceback.format_exc())
                await interaction.followup.send(
                    "An error occurred while checking your account. Please try again.",
                    ephemeral=True
                )
                return

            if not user_data:
                await interaction.followup.send(
                    "You don't have an account. Please use the `/reset` command to create one.",
                    ephemeral=True
                )
                logger.info(f"User {user_id} attempted to view stars without an account")
                return
            
            if not isinstance(user_data, dict) or not user_data.get("cards"):
                await interaction.followup.send(
                    "You don't have any cards in your collection!",
                    ephemeral=True
                )
                logger.info(f"User {user_id} attempted to view stars with no cards")
                return
            
            try:
                # Sort cards by power in descending order
                sorted_cards = sorted(user_data.get("cards", []), key=lambda x: (-x.get("ovr", 0), x.get("player_name", "").lower())) if isinstance(user_data, dict) else []

                for i, card in enumerate(sorted_cards):
                    card['_id'] = i

                await db.users.update_one(
                    {"user_id": user_id},
                    {"$set": {"cards": sorted_cards}},
                    upsert=True
                )
                
                await synchronize_selected_cards(user_id, sorted_cards)
                
                # Create pagination view
                view = CardPaginationView(sorted_cards, user_id)
                embed = view.get_current_page_embed(interaction.user.display_name)

                message = await interaction.followup.send(embed=embed, view=view)
                view.message = message
                logger.info(f"Successfully displayed card collection for user {user_id} with {len(sorted_cards)} cards")

            except Exception as e:
                logger.error(f"Error displaying cards: {e}")
                logger.error(traceback.format_exc())
                await interaction.followup.send(
                    "An error occurred while showing your card collection. Please try again.",
                    ephemeral=True
                )
                
        except Exception as e:
            logger.error(f"Error in stars command: {e}")
            logger.error(traceback.format_exc())
            
            # Handle errors differently based on whether we've already deferred
            try:
                await interaction.followup.send(
                    "An error occurred while showing your card collection. Please try again.",
                    ephemeral=True
                )
            except:
                try:
                    await interaction.response.send_message(
                        "An error occurred while showing your card collection. Please try again.",
                        ephemeral=True
                    )
                except:
                    pass  # Last resort if all else fails

async def setup(bot):
    await bot.add_cog(Stars(bot))
    logger.info("Stars cog loaded successfully")