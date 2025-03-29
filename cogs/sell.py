import discord
from discord.ext import commands
from discord import app_commands
from config import users_collection, active_sell_transactions, cards_collection
from views.sell_view import SellCardView, MultipleCardSellView
import logging

logger = logging.getLogger(__name__)

class Sell(commands.Cog):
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

    @app_commands.command(name="sell", description="Sell a WWE superstar card")
    async def sell(self, interaction: discord.Interaction, player_name: str):
        # Defer the response to avoid timeout
        await interaction.response.defer(thinking=True)
        
        user_id = str(interaction.user.id)

        # Check if user has an active sell transaction
        if user_id in active_sell_transactions:
            await interaction.followup.send(
                "You already have an active sell transaction! Please complete or cancel it before starting another."
            )
            return

        # Get user data from database
        user_data = await users_collection.find_one({"user_id": user_id})

        if not user_data or "cards" not in user_data or not user_data["cards"]:
            await interaction.followup.send("You don't have any cards to sell!")
            return

        # Add user to active transactions
        active_sell_transactions.add(user_id)

        try:
            # Find all cards with matching player name (case insensitive)
            matching_cards = [
                card for card in user_data["cards"]
                if card["player_name"].lower() == player_name.lower()
            ]

            if not matching_cards:
                active_sell_transactions.remove(user_id)  # Remove from active transactions
                await interaction.followup.send(
                    f"You don't have a card with the name '{player_name}'!"
                )
                return

            if len(matching_cards) == 1:
                # If only one card, use the single card sell view
                card = matching_cards[0]
                embed = discord.Embed(
                    description=f"**Sale Value**: `{card['sale_value']:,}` <:wcoin:1345744175068352543>",
                    color=discord.Color.blue()
                )

                # Use card image URL instead of file attachment
                if card.get("card_image_url"):
                    embed.set_image(url=card["card_image_url"])

                view = SellCardView(card, user_id)  # Pass user_id to view
                await interaction.followup.send(embed=embed, view=view)
                view.message = await interaction.original_response()
            else:
                # If multiple cards, use the dropdown selection
                embed = discord.Embed(
                    title=f"Multiple {player_name} Cards Found",
                    description="Please select which card you want to sell. You have 60 seconds to make your selection.",
                    color=discord.Color.blue()
                )

                # We'll keep the dropdown options but simplify the display in embed
                view = MultipleCardSellView(matching_cards, user_id)  # Pass user_id to view
                await interaction.followup.send(embed=embed, view=view)
                view.message = await interaction.original_response()

        except Exception as e:
            # Remove from active transactions if any error occurs
            if user_id in active_sell_transactions:
                active_sell_transactions.remove(user_id)
            logger.error(f"Error in sell command: {e}")
            await interaction.followup.send(
                "An error occurred while processing your sell request. Please try again."
            )

async def setup(bot):
    await bot.add_cog(Sell(bot))
