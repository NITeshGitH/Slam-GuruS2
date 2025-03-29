import discord
from discord.ext import commands
from discord import app_commands
from config import users_collection, cards_collection
import logging

logger = logging.getLogger(__name__)

class Select(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def fetch_cards_from_db(self):
        """Fetch all cards from the MongoDB collection."""
        try:
            cards = await cards_collection.find().to_list(length=None)
            logger.info("Cards fetched successfully from MongoDB")
            return cards
        except Exception as e:
            logger.error(f"Error fetching cards from MongoDB: {e}")
            return []

    @app_commands.command(name="select", description="Select up to 3 cards for battles")
    async def select(self, interaction: discord.Interaction):
        # Defer the response to avoid timeout
        await interaction.response.defer(thinking=True)
        
        user_id = str(interaction.user.id)

        # Check if the user exists in the database
        user_data = await users_collection.find_one({"user_id": user_id})

        if not user_data:
            await interaction.followup.send("You don't have an account. Please use the `/reset` command to create one.")
            return

        if "cards" not in user_data or not user_data["cards"]:
            await interaction.followup.send("You don't have any cards to select!")
            return

        # Get the user's cards
        user_cards = user_data["cards"]

        # Check how many unique player names are available
        unique_player_names = {card['player_name'] for card in user_cards}
        if len(unique_player_names) < 3:
            await interaction.followup.send("You don't have enough unique cards for selection. You need at least 3 unique cards.")
            return

        # Start the selection process
        selected_cards = []
        await self.select_card(interaction, user_cards, selected_cards, 1)

    async def select_card(self, interaction, user_cards, selected_cards, selection_number):
        if selection_number > 3:
            # If 3 cards have been selected, save the selection to the database
            user_id = str(interaction.user.id)
            await users_collection.update_one(
                {"user_id": user_id},
                {"$set": {"selected_cards": selected_cards}}
            )

            # Confirm the selection
            embed = discord.Embed(
                title="Cards Selected",
                description="You have successfully selected the following cards:",
                color=discord.Color.green()
            )
            for card in selected_cards:
                embed.add_field(
                    name=card['player_name'],
                    value=f"Level: {card.get('level', 0)} | OVR: {card['ovr']} | Type: {card['card_type']}",
                    inline=False
                )
                
            # Use the right method to send a message depending on the interaction state
            try:
                # Try to use edit_message if we're in a callback
                await interaction.response.edit_message(content="", embed=embed, view=None)
            except:
                try:
                    # Try to use response.send_message as a fallback
                    await interaction.response.send_message(embed=embed)
                except:
                    # Last resort: try to use channel.send if we can get the channel
                    try:
                        await interaction.channel.send(f"<@{user_id}> Selected cards saved!", embed=embed)
                    except Exception as e:
                        logger.error(f"Failed to send confirmation message: {e}")
            return

        # Filter out previously selected cards and similar cards with the same player_name
        available_cards = [card for card in user_cards if card['player_name'] not in {c['player_name'] for c in selected_cards}]

        # Create options for the dropdown
        options = [
            discord.SelectOption(
                label=card['player_name'],
                description=f"Level: {card.get('level', 0)} | OVR: {card['ovr']} | Type: {card['card_type']}",
                value=f"{card['player_name']}_{i}"
            )
            for i, card in enumerate(available_cards)
        ]

        if not options:
            await interaction.followup.send("No more unique cards available for selection.")
            return

        # Create a dropdown for card selection
        select = discord.ui.Select(
            placeholder=f"Select Card {selection_number}",
            options=options
        )

        async def select_callback(interaction: discord.Interaction):
            # First acknowledge the interaction to keep it alive
            try:
                await interaction.response.defer()
            except:
                pass
                
            selected_value = select.values[0]
            selected_index = int(selected_value.split('_')[1])
            selected_card = available_cards[selected_index]
            selected_cards.append(selected_card)

            # If this is the last selection, display the confirmation right away
            if selection_number == 3:
                # If this was the third card, update the database
                user_id = str(interaction.user.id)
                await users_collection.update_one(
                    {"user_id": user_id},
                    {"$set": {"selected_cards": selected_cards}}
                )
                
                # Create confirmation embed
                embed = discord.Embed(
                    title="Cards Selected",
                    description="You have successfully selected the following cards:",
                    color=discord.Color.green()
                )
                for card in selected_cards:
                    embed.add_field(
                        name=card['player_name'],
                        value=f"Level: {card.get('level', 0)} | OVR: {card['ovr']} | Type: {card['card_type']}",
                        inline=False
                    )
                
                # Show confirmation right here
                await interaction.edit_original_response(content="", embed=embed, view=None)
            else:
                # Otherwise, continue to the next card selection
                await self.select_card(interaction, user_cards, selected_cards, selection_number + 1)

        select.callback = select_callback

        # Create a view and add the select dropdown
        view = discord.ui.View(timeout=60)
        view.add_item(select)

        if selection_number == 1:
            await interaction.followup.send(view=view)
        else:
            try:
                # Try to edit the original message if possible
                await interaction.edit_original_response(content="", view=view)
            except:
                # Fallback to sending a new message
                await interaction.response.send_message(view=view)

async def setup(bot):
    await bot.add_cog(Select(bot))
