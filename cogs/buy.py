import discord
from discord.ext import commands
from discord import app_commands
import logging
from config import users_collection, active_buy_transactions, cards_collection
from views.buy_view import BuyCardView, MultipleCardBuyView

logger = logging.getLogger(__name__)

class Buy(commands.Cog):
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
            
    @app_commands.command(name="buy", description="Buy a WWE superstar card")
    async def buy(self, interaction: discord.Interaction, player_name: str):
        # Defer the response to handle longer operations
        await interaction.response.defer(thinking=True)
        
        user_id = str(interaction.user.id)
        
        # Check if the user exists in the database
        user_data = await users_collection.find_one({"user_id": user_id})

        if not user_data:
            await interaction.followup.send("You don't have an account. Please use the `/reset` command to create one.")
            return
        
        # Check if user has an active buy transaction
        if user_id in active_buy_transactions:
            await interaction.followup.send(
                "You already have an active buy transaction! Please complete or cancel it before starting another."
            )
            return
        
        # Add user to active transactions
        active_buy_transactions.add(user_id)

        try:
            # Fetch cards from MongoDB
            cards = await self.fetch_cards_from_db()
            if not cards:
                active_buy_transactions.remove(user_id)
                await interaction.followup.send(
                    "No cards available for purchase at the moment. Please try again later."
                )
                return
                
            # Find all cards with matching player name (case insensitive)
            matching_cards = [
                selected_card for selected_card in cards 
                if selected_card['player_name'].lower() == player_name.lower()
            ]
            
            if not matching_cards:
                active_buy_transactions.remove(user_id)
                await interaction.followup.send(
                    f"No cards found with the name '{player_name}'!"
                )
                return
            
            # Get user's current cards
            user_cards = user_data.get("cards", [])
            
            if len(matching_cards) == 1:
                selected_card = matching_cards[0]
                
                # Check if user already has this card
                already_owns = False
                for card in user_cards:
                    if (card["player_name"].lower() == selected_card["player_name"].lower() and 
                        card["card_type"] == selected_card["card_type"]):
                        already_owns = True
                        break
                
                # Check if user has enough balance
                if user_data.get("balance", 0) < selected_card["value"]:
                    active_buy_transactions.remove(user_id)
                    await interaction.followup.send(
                        f"You don't have enough coins to buy this card! You need {selected_card['value']:,} <:wcoin:1345744175068352543>"
                    )
                    return
                
                embed = discord.Embed(
                    description=f"**Price**: `{selected_card['value']:,}` <:wcoin:1345744175068352543>",
                    color=discord.Color.blue()
                )
                
                # Create embed with image from card data
                if selected_card.get("card_image_url"):
                    embed.set_image(url=selected_card["card_image_url"])
                
                if already_owns:
                    embed.set_footer(text="⭐ Player is already exist in stars")
                    # Create disabled view
                    view = discord.ui.View()
                    buy_button = discord.ui.Button(style=discord.ButtonStyle.gray, label="Buy", emoji="<:claim:1345629396215791616>", disabled=True)
                    cancel_button = discord.ui.Button(style=discord.ButtonStyle.gray, label="Cancel", emoji="<:sell:1345627441351360574>", disabled=True)
                    view.add_item(buy_button)
                    view.add_item(cancel_button)
                    active_buy_transactions.remove(user_id)
                else:
                    view = BuyCardView(selected_card, user_data.get("balance", 0), user_id)
                
                message = await interaction.followup.send(embed=embed, view=view)
                if not already_owns:
                    view.message = message
            else:
                # Check if user already owns any of the matching cards
                for card in matching_cards:
                    card["already_owns"] = False
                    for user_card in user_cards:
                        if (user_card["player_name"].lower() == card["player_name"].lower() and 
                            user_card["card_type"] == card["card_type"]):
                            card["already_owns"] = True
                            break
                
                embed = discord.Embed(
                    title=f"Multiple {player_name} Cards Found",
                    description="Please select which card you want to buy. You have 60 seconds to make your selection.",
                    color=discord.Color.blue()
                )
                
                for i, selected_card in enumerate(matching_cards, 1):
                    ownership_status = " (Already owned)" if selected_card.get("already_owns", False) else ""
                    embed.add_field(
                        name=f"Card {i} ({selected_card['card_type']}){ownership_status}",
                        value=f"Buying Price: {selected_card['value']:,} <:wcoin:1345744175068352543>\n"
                                f"Ovr: {selected_card['ovr']}\n"
                                f"Total Attributes: {selected_card['total_attribute']}",
                        inline=True
                    )
                
                view = MultipleCardBuyView(matching_cards, user_data.get("balance", 0), user_id, user_cards)
                message = await interaction.followup.send(embed=embed, view=view)
                view.message = message
               
        except Exception as e:
            if user_id in active_buy_transactions:
                active_buy_transactions.remove(user_id)
            logger.error(f"Error in buy command: {e}")
            await interaction.followup.send("An error occurred while processing your purchase. Please try again.")
            
async def setup(bot):
    await bot.add_cog(Buy(bot))

