import logging
import traceback
from config import users_collection

logger = logging.getLogger(__name__)

async def synchronize_selected_cards(user_id, sorted_cards):
    """Synchronize selected_cards IDs with the main cards array after sorting"""
    try:
        # Get user data to access selected cards
        user_data = await users_collection.find_one({"user_id": user_id})
        if not user_data or "selected_cards" not in user_data or not user_data["selected_cards"]:
            return  # No selected cards to update
            
        selected_cards = user_data["selected_cards"]
        updated_selected = []
        
        # Create a lookup dictionary for the new _id values using comprehensive attribute matching
        card_id_map = {}
        for card in sorted_cards:
            # Create a unique key using all relevant attributes except _id
            key = (
                card.get("player_name", "").lower(),
                card.get("ovr", 0),
                card.get("pow", 0),
                card.get("tgh", 0),
                card.get("spd", 0),
                card.get("cha", 0),
                card.get("value", 0),
                card.get("sale_value", 0),
                card.get("total_attribute", 0),
                card.get("card_image_url", "").lower(),
                card.get("card_type", "").lower(),
                card.get("level", 0),
                card.get("style", "").lower(),
                # For moves (which is an array), we'll use its length as part of the key
                len(card.get("moves", []))
            )
            card_id_map[key] = card.get("_id")

        # Update each selected card's _id to match the main cards array
        for sel_card in selected_cards:
            key = (
                sel_card.get("player_name", "").lower(),
                sel_card.get("ovr", 0),
                sel_card.get("pow", 0),
                sel_card.get("tgh", 0),
                sel_card.get("spd", 0),
                sel_card.get("cha", 0),
                sel_card.get("value", 0),
                sel_card.get("sale_value", 0),
                sel_card.get("total_attribute", 0),
                sel_card.get("card_image_url", "").lower(),
                sel_card.get("card_type", "").lower(),
                sel_card.get("level", 0),
                sel_card.get("style", "").lower(),
                len(sel_card.get("moves", []))
            )
            
            if key in card_id_map:
                # Update the _id to match the card in the main array
                sel_card["_id"] = card_id_map[key]
                updated_selected.append(sel_card)
            # If card not found in main array, don't include it in selected cards
        
        # Update the selected_cards in database
        if updated_selected:
            await users_collection.update_one(
                {"user_id": user_id},
                {"$set": {"selected_cards": updated_selected}}
            )
            
    except Exception as e:
        logger.error(f"Error synchronizing selected cards: {e}")
        logger.error(traceback.format_exc())
