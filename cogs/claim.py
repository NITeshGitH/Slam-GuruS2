import discord
from discord.ext import commands
from discord import app_commands
from datetime import datetime, timedelta
from config import claim_cooldowns, users_collection, cards_collection
import json
import random
import logging
from discord.ui import Button, View
logger = logging.getLogger(__name__)
class ClaimView(View):
    def __init__(self, card, interaction, embed):
        super().__init__(timeout=60)
        self.card = card
        self.original_interaction = interaction
        self.embed = embed
        self.claimed = False
        self.sold = False
        self.message = None
        
        # Add buttons
        self.claim_button = Button(label="Claim", style=discord.ButtonStyle.gray, emoji="<:claim:1345629396215791616>")
        self.sell_button = Button(label="Sell", style=discord.ButtonStyle.gray, emoji="<:sell:1345627441351360574>")
        
        self.claim_button.callback = self.claim_callback
        self.sell_button.callback = self.sell_callback
        
        self.add_item(self.claim_button)
        self.add_item(self.sell_button)
    async def claim_callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.original_interaction.user.id:
            await interaction.response.send_message("You cannot claim someone else's card!", ephemeral=True)
            return
        user_id = str(interaction.user.id)

        # Fetch user's existing cards to determine the highest _id
        user_data = await users_collection.find_one({"user_id": user_id})
        existing_cards = user_data.get("cards", [])
        
        # Determine the next _id
        next_id = 0
        if existing_cards:
            next_id = max(card.get("_id", 0) for card in existing_cards) + 1  # Increment from the highest existing _id

        # Create a new card data dictionary with the unique _id
        new_card_data = {
            "_id": next_id,  # Set the new _id
            "player_name": self.card["player_name"],
            "ovr": self.card["ovr"],
            "pow": self.card["pow"],
            "tgh": self.card["tgh"],
            "spd": self.card["spd"],
            "cha": self.card["cha"],
            "value": self.card["value"],
            "sale_value": self.card["sale_value"],
            "total_attribute": self.card["total_attribute"],
            "card_image_url": self.card["card_image_url"],
            "card_type": self.card["card_type"],
            "level": self.card.get("potential_level", self.get_weighted_random_level()),
            "style": self.card["style"],
            "moves": []  # Initialize empty moves array
        }

        await users_collection.update_one(
            {"user_id": user_id},
            {
                "$push": {"cards": new_card_data},
                "$inc": {"total_cards": 1}
            },
            upsert=True
        )
        self.claimed = True
        await interaction.response.edit_message(content=f"{interaction.user.mention} has claimed **{self.card['player_name']}**", view=None)
    async def sell_callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.original_interaction.user.id:
            await interaction.response.send_message("You cannot sell someone else's card!", ephemeral=True)
            return
        user_id = str(interaction.user.id)
        selling_price = self.card['sale_value']
        await users_collection.update_one(
            {"user_id": user_id},
            {"$inc": {"balance": selling_price}},
            upsert=True
        )
        self.sold = True
        await interaction.response.edit_message(content=f"{interaction.user.mention} has decided to sell **{self.card['player_name']}**", view=None)
    async def on_timeout(self):
        if not self.claimed and not self.sold and self.message:
            try:
                user_id = str(self.original_interaction.user.id)

                # Fetch user's existing cards to determine the highest _id
                user_data = await users_collection.find_one({"user_id": user_id})
                existing_cards = user_data.get("cards", [])
                
                # Determine the next _id
                next_id = 0
                if existing_cards:
                    next_id = max(card.get("_id", 0) for card in existing_cards) + 1

                # Create a new card data dictionary with the unique ID
                new_card_data = {
                    "_id": next_id,
                    "player_name": self.card["player_name"],
                    "ovr": self.card["ovr"],
                    "pow": self.card["pow"],
                    "tgh": self.card["tgh"],
                    "spd": self.card["spd"],
                    "cha": self.card["cha"],
                    "value": self.card["value"],
                    "sale_value": self.card["sale_value"],
                    "total_attribute": self.card["total_attribute"],
                    "card_image_url": self.card["card_image_url"],
                    "card_type": self.card["card_type"],
                    "level": self.card.get("potential_level", self.get_weighted_random_level()),
                    "style": self.card["style"],
                    "moves": []  # Initialize empty moves array
                }

                await users_collection.update_one(
                    {"user_id": user_id},
                    {
                        "$push": {"cards": new_card_data},
                        "$inc": {"total_cards": 1}
                    },
                    upsert=True
                )
                await self.message.edit(content=f"{self.original_interaction.user.mention} has claimed **{self.card['player_name']}**", view=None)
            except Exception as e:
                logger.error(f"Error in claim timeout: {e}")
    @staticmethod
    def get_weighted_random_level():
        """Returns a random level with weighted probabilities:
        - Levels 0-10: 70% chance
        - Levels 11-20: 25% chance
        - Levels 21-25: 5% chance
        """
        # Create pools of levels
        low_levels = list(range(0, 11))      # 0-10
        mid_levels = list(range(11, 21))     # 11-20
        high_levels = list(range(21, 26))    # 21-25
        
        # Select which pool to draw from based on weighted probabilities
        pool = random.choices(
            [low_levels, mid_levels, high_levels],
            weights=[70, 25, 5],  # 70% for low, 25% for mid, 5% for high
            k=1
        )[0]
        
        # Select a random level from the chosen pool
        return random.choice(pool)
class Claim(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def get_drop_rate(self, ovr):
        """Determine the drop rate based on OVR."""
        if 50 <= ovr <= 75:
            return 0.9
        elif 76 <= ovr <= 80:
            return 0.09
        elif 81 <= ovr <= 83:
            return 0.01
        return 0  # Default drop rate if OVR is outside the defined ranges

    async def fetch_cards_from_db(self):
        """Fetch all cards from the MongoDB collection."""
        try:
            cards = list(await cards_collection.find().to_list(length=None))
            logger.info("Cards fetched successfully from MongoDB")
            return cards
        except Exception as e:
            logger.error(f"Error fetching cards from MongoDB: {e}")
            return []

    @app_commands.command(name="claim", description="Claim a card")
    async def claim(self, interaction: discord.Interaction):
        # Defer the response to handle longer operations
        await interaction.response.defer(thinking=True)
        
        user_id = str(interaction.user.id)
        
        # Check if the user exists in the database
        user_data = await users_collection.find_one({"user_id": user_id})

        if not user_data:
            await interaction.followup.send("You don't have an account. Please use the `/reset` command to create one.", ephemeral=True)
            return
        
        current_time = datetime.now()
        
        # Check cooldown
        if user_id in claim_cooldowns:
            time_diff = current_time - claim_cooldowns[user_id]
            if time_diff < timedelta(hours=1):
                remaining = timedelta(hours=1) - time_diff
                await interaction.followup.send(
                    f"You need to wait {int(remaining.total_seconds() / 60)} minutes before claiming again!",
                    ephemeral=True
                )
                return

        # Fetch cards from MongoDB
        cards = await self.fetch_cards_from_db()
        if not cards:
            await interaction.followup.send(
                "No cards available to claim at the moment. Please try again later.",
                ephemeral=True
            )
            return

        # Select a random card based on drop rates
        selected_card = None
        while selected_card is None:
            card = random.choice(cards)
            drop_rate = self.get_drop_rate(card['ovr'])
            if random.random() < drop_rate:  # Compare a random float to the drop rate
                selected_card = card

        # Create an embed message
        embed = discord.Embed(
            color=discord.Color.blue()
        )
        
        # Generate and display the potential level
        potential_level = ClaimView.get_weighted_random_level()
        selected_card['potential_level'] = potential_level
        
        # Add level
        embed.description = f"**Level :** {potential_level} <:levelup:1345742085944246322>"
        
        # Keep these other fields
        embed.add_field(name="Value", value=f"{selected_card['value']:,} <:wcoin:1345744175068352543>", inline=True)
        embed.add_field(name="Sale value", value=f"{selected_card['sale_value']:,} <:wcoin:1345744175068352543>", inline=True)
        
        try:
            # Set image in embed if available
            if selected_card.get("card_image_url"):
                embed.set_image(url=selected_card["card_image_url"])
            
            # Create and setup view
            view = ClaimView(selected_card, interaction, embed)
            message = await interaction.followup.send(embed=embed, view=view)
            view.message = message
            
            # Update cooldown
            claim_cooldowns[user_id] = current_time
           
        except Exception as e:
            logger.error(f"Error in claim command: {e}")
            await interaction.followup.send(
                "An error occurred while processing your claim. Please try again.",
                ephemeral=True
            )

async def setup(bot):
   await bot.add_cog(Claim(bot))