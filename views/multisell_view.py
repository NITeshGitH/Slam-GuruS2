import discord
from discord.ui import Button, View
from db import db
from config import active_sell_transactions
import logging
import traceback
from pymongo.results import UpdateResult
import asyncio
from functools import wraps
from utils import synchronize_selected_cards

logger = logging.getLogger(__name__)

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

class MultisellDatabaseService:
    @staticmethod
    @with_database_retry()
    async def get_user_data(user_id):
        """Get user data with retry mechanism"""
        return await db.users.find_one({"user_id": user_id})
    
    @staticmethod
    @with_database_retry()
    async def sell_cards_in_range(
        user_id, 
        start_id, 
        end_id
    ):
        """Sell all cards within the specified _id range"""
        try:
            # Get user data first
            user_data = await db.users.find_one({"user_id": user_id})
            if not isinstance(user_data, dict) or not user_data.get("cards"):
                return {"success": False, "error": "User data not found or no cards available"}
            
            cards = user_data.get("cards", [])
            selected_cards = user_data.get("selected_cards", [])
            
            # Ensure start_id is less than or equal to end_id
            if start_id > end_id:
                start_id, end_id = end_id, start_id
                
            # Find cards within the range
            cards_to_sell = []
            cards_to_keep = []
            total_value = 0
            
            for card in cards:
                card_id = card.get("_id")
                if card_id is not None and start_id <= card_id <= end_id:
                    cards_to_sell.append(card)
                    total_value += card.get("sale_value", 0)
                else:
                    cards_to_keep.append(card)
            
            if not cards_to_sell:
                return {"success": False, "error": "No cards found in the specified range"}
            
            # Filter out the sold cards from selected cards too
            updated_selected_cards = []
            for card in selected_cards:
                card_id = card.get("_id")
                if card_id is None or not (start_id <= card_id <= end_id):
                    updated_selected_cards.append(card)
            
            # Update database
            result = await db.users.update_one(
                {"user_id": user_id},
                {
                    "$set": {
                        "cards": cards_to_keep,
                        "selected_cards": updated_selected_cards,
                        "total_cards": len(cards_to_keep)
                    },
                    "$inc": {
                        "balance": total_value
                    }
                }
            )
            
            if not (isinstance(result, UpdateResult) and result.modified_count > 0):
                return {"success": False, "error": "Failed to update database"}
            
            # Reindex all remaining cards
            try:
                # Get the updated user data
                updated_user_data = await db.users.find_one({"user_id": user_id})
                if isinstance(updated_user_data, dict) and "cards" in updated_user_data:
                    updated_cards = sorted(updated_user_data.get("cards", []), 
                        key=lambda x: (-x.get('ovr', 0), x.get('player_name', '').lower()))
                    # Reindex cards after sorting
                    for i, card in enumerate(updated_cards):
                        card["_id"] = i
                    
                    # Update the user document with reindexed cards
                    await db.users.update_one(
                        {"user_id": user_id},
                        {"$set": {"cards": updated_cards}}
                    )
                    
                    # Synchronize selected_cards with the updated card IDs
                    await synchronize_selected_cards(user_id, updated_cards)
            except Exception as e:
                logger.error(f"Error reindexing cards: {e}")
                logger.error(traceback.format_exc())
                # Don't fail the sale if reindexing fails, just log the error
            
            return {
                "success": True, 
                "cards_sold": len(cards_to_sell), 
                "total_value": total_value,
                "cards": cards_to_sell
            }
            
        except Exception as e:
            logger.error(f"Error in sell_cards_in_range: {e}")
            logger.error(traceback.format_exc())
            return {"success": False, "error": str(e)}

class ConfirmMultisellView(View):
    def __init__(self, user_id, start_id, end_id, cards_to_sell, total_value):
        super().__init__(timeout=60.0)
        self.user_id = user_id
        self.start_id = start_id
        self.end_id = end_id
        self.cards_to_sell = cards_to_sell
        self.total_value = total_value
        self.completed = False
        self.message = None
        
        # Add confirm button with check emoji
        confirm_button = Button(style=discord.ButtonStyle.gray, label="Yes", emoji="<:claim:1345629396215791616>", custom_id="confirm", row=0)
        confirm_button.callback = self.confirm_callback
        self.add_item(confirm_button)
        
        # Add cancel button with cancel emoji
        cancel_button = Button(style=discord.ButtonStyle.gray, label="No", emoji="<:sell:1345627441351360574>", custom_id="cancel", row=0)
        cancel_button.callback = self.cancel_callback
        self.add_item(cancel_button)
        
        logger.debug(f"ConfirmMultisellView initialized for user {user_id} with {len(cards_to_sell)} cards")
    
    async def confirm_callback(self, interaction: discord.Interaction):
        try:
            if str(interaction.user.id) != self.user_id:
                await interaction.response.send_message("You cannot use this button!", ephemeral=True)
                logger.warning(f"User {interaction.user.id} attempted to use confirmation for user {self.user_id}")
                return
                
            # Disable buttons to prevent multiple clicks
            for item in self.children:
                if isinstance(item, Button):
                    item.disabled = True
            await interaction.response.edit_message(view=self)

            # Defer the response to avoid timeouts during DB operations
            await interaction.response.defer(thinking=True)
                
            # Execute the sale
            result = await MultisellDatabaseService.sell_cards_in_range(
                self.user_id,
                self.start_id,
                self.end_id
            )
            
            if not result["success"]:
                await interaction.followup.send(f"Failed to sell cards: {result.get('error', 'Unknown error')}", ephemeral=True)
                logger.error(f"Failed to sell cards for user {self.user_id}: {result.get('error', 'Unknown error')}")
                return
                
            # Create success embed
            embed = discord.Embed(
                title="Cards Sold Successfully!",
                description=f"You sold **{result['cards_sold']} cards** for a total of **{result['total_value']:,}** <:wcoin:1345744175068352543>",
                color=discord.Color.green()
            )
            
            # Add a summary of sold cards
            card_names = {}  # Use a dictionary to track count of each card type
            for card in self.cards_to_sell:
                name = card.get('player_name', 'Unknown')
                if name in card_names:
                    card_names[name] += 1
                else:
                    card_names[name] = 1
            
            # Format the card summary
            cards_summary = ""
            for name, count in card_names.items():
                if count > 1:
                    cards_summary += f"• {name} (×{count})\n"
                else:
                    cards_summary += f"• {name}\n"
                    
            if cards_summary:
                if len(cards_summary) > 1024:
                    unique_cards = len(card_names)
                    embed.add_field(
                        name=f"Cards Sold ({unique_cards} unique wrestlers)",
                        value=f"*Too many cards to display individually. Sold {result['cards_sold']} cards total.*",
                        inline=False
                    )
                else:
                    embed.add_field(name="Cards Sold", value=cards_summary[:1024], inline=False)
            
            await interaction.followup.send(embed=embed)
            
            # Remove from active transactions
            if self.user_id in active_sell_transactions:
                active_sell_transactions.remove(self.user_id)
                
            # Mark as completed to disable timeout handling
            self.completed = True
            
            # Remove the buttons by updating the original message
            embed_original = discord.Embed(
                title="Sale Completed",
                description=f"You sold **{result['cards_sold']} cards** for a total of **{result['total_value']:,}** <:wcoin:1345744175068352543>",
                color=discord.Color.green()
            )
            await interaction.edit_original_response(embed=embed_original, view=None)
                
            logger.info(f"User {self.user_id} successfully sold {result['cards_sold']} cards for {result['total_value']} coins")
            
        except Exception as e:
            logger.error(f"Error in confirm_callback: {e}")
            logger.error(traceback.format_exc())
            try:
                await interaction.followup.send(
                    "An error occurred while processing your request. Please try again later.",
                    ephemeral=True
                )
            except:
                try:
                    await interaction.response.send_message(
                        "An error occurred while processing your request. Please try again later.",
                        ephemeral=True
                    )
                except:
                    pass
            
            # Remove from active transactions in case of error
            if self.user_id in active_sell_transactions:
                active_sell_transactions.remove(self.user_id)
     
    async def cancel_callback(self, interaction: discord.Interaction):
        try:
            if str(interaction.user.id) != self.user_id:
                await interaction.response.send_message("You cannot use this button!", ephemeral=True)
                logger.warning(f"User {interaction.user.id} attempted to cancel for user {self.user_id}")
                return
                
            # Disable buttons to prevent multiple clicks
            for item in self.children:
                if isinstance(item, Button):
                    item.disabled = True

            embed = discord.Embed(
                title="Sale Cancelled",
                description="You decided not to sell these cards.",
                color=discord.Color.red()
            )
            await interaction.response.edit_message(embed=embed, view=None)
            
            # Remove from active transactions
            if self.user_id in active_sell_transactions:
                active_sell_transactions.remove(self.user_id)
                
            # Mark as completed to disable timeout handling
            self.completed = True
            
            logger.info(f"User {self.user_id} cancelled multisell transaction")
            
        except Exception as e:
            logger.error(f"Error in cancel_callback: {e}")
            logger.error(traceback.format_exc())
            try:
                await interaction.response.send_message(
                    "An error occurred while cancelling. Please try again.",
                    ephemeral=True
                )
            except:
                pass
            
            # Remove from active transactions in case of error
            if self.user_id in active_sell_transactions:
                active_sell_transactions.remove(self.user_id)

    async def on_timeout(self):
        try:
            if not self.completed and self.message:
                embed = discord.Embed(
                    title="Sale Cancelled",
                    description="You took too long to confirm. Sale cancelled.",
                    color=discord.Color.red()
                )
                await self.message.edit(embed=embed, view=None) # type: ignore
                
                # Remove from active transactions
                if self.user_id in active_sell_transactions:
                    active_sell_transactions.remove(self.user_id)
                    
                logger.info(f"Multisell confirmation timed out for user {self.user_id}")
        except Exception as e:
            logger.error(f"Error in multisell confirmation timeout: {e}")
            logger.error(traceback.format_exc())
            
            # Remove from active transactions in case of error
            if self.user_id in active_sell_transactions:
                active_sell_transactions.remove(self.user_id) 