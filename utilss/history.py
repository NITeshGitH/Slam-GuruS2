from datetime import datetime
from config import users_collection

async def log_claim_action(user_id: str, claim_details: str):
    
    log_entry = {
        "timestamp": datetime.now(),
        "details": claim_details
    }
    await users_collection.update_one(
        {"user_id": user_id},
        {
            "$push": {
                "claim_history": {
                    "$each": [log_entry],
                    "$slice": -10
                }
            }
        },
        upsert=True
    )

async def log_battle_result(user_id: str, opponent_name: str, result: str):
    
    log_entry = {
        "timestamp": datetime.now(),
        "opponent": opponent_name,
        "result": result
    }
    await users_collection.update_one(
        {"user_id": user_id},
        {
            "$push": {
                "battle_history": {
                    "$each": [log_entry],
                    "$slice": -5
                }
            }
        },
        upsert=True
    )
