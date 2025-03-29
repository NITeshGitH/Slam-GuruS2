import discord
from discord.ext import commands
from discord import app_commands
from config import users_collection
import logging

logger = logging.getLogger(__name__)

class Leaderboard(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="lb", description="Show the balance leaderboard")
    async def leaderboard(self, interaction: discord.Interaction):
        user_id = str(interaction.user.id)

        # Check if the user exists in the database
        user_data = await users_collection.find_one({"user_id": user_id})

        if not user_data:
            await interaction.response.send_message("You don't have an account. Please use the `/reset` command to create one.", ephemeral=True)
            return

        try:
            # Get all users sorted by balance in descending order for ranking
            all_users_cursor = users_collection.find(
                {},
                {"user_id": 1, "balance": 1}
            )
            
            # Convert cursor to list and handle missing balances
            all_users = []
            async for user in all_users_cursor:
                all_users.append({
                    "user_id": user["user_id"],
                    "balance": user.get("balance", 0)  # Default to 0 if balance doesn't exist
                })
           
            # Sort users by balance after handling missing values
            all_users.sort(key=lambda x: x["balance"], reverse=True)
            
            if not all_users:
                await interaction.response.send_message("No users found in the leaderboard!", ephemeral=True)
                return
                
            # Find command user's rank
            user_rank = None
            user_data = None
            for index, data in enumerate(all_users, 1):
                if data["user_id"] == str(interaction.user.id):
                    user_rank = index
                    user_data = data
                    break
            # If user not found, create entry with 0 balance
            if not user_data:
                user_data = {"user_id": str(interaction.user.id), "balance": 0}
                user_rank = len(all_users) + 1
            # Get top 10 users
            top_users = all_users[:10]
            
            # Add rank emojis
            rank_emojis = ["🥇", "🥈", "🥉", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]

            # Add top 10 users in a single field
            leaderboard_text = "`Top 10 Richest Players`\n**`Rank   Owner             Balance    `**\n"
            
            for index, user_data in enumerate(top_users, 0):
                try:
                    # Fetch Discord user object
                    user = await interaction.client.fetch_user(int(user_data["user_id"]))
                    
                    # Format username to be 15 characters, pad with spaces
                    username = f"{user.name[:15]:<15}"
                    
                    # Add user to leaderboard text
                    leaderboard_text += f"`{rank_emojis[index]}     {username} {user_data.get('balance', 0):,}`\n"
                        
                except (discord.NotFound, discord.HTTPException) as e:
                    logger.error(f"Error fetching user {user_data['user_id']}: {e}")
                    continue
            # Add separator if user is not in top 10
            if user_rank and user_rank > 10:
                leaderboard_text += f"`#{user_rank}    {interaction.user.name[:15]:<15} {user_data.get('balance', 0):,}`\n"
            
            # Create embed with the complete leaderboard text
            embed = discord.Embed(
                title= "`🏆 Balance Leaderboard`",
                description=leaderboard_text,
                color=discord.Color.gold()
            )
        
            # Add footer with total users
            embed.set_footer(text=f"Total Users: {len(all_users)}")
            
            await interaction.response.send_message(embed=embed)

        except Exception as e:
            logger.error(f"Error in leaderboard command: {e}")
            await interaction.response.send_message(
                "An error occurred while showing the leaderboard. Please try again.",
                ephemeral=True
            )

async def setup(bot):
    await bot.add_cog(Leaderboard(bot))
