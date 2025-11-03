import discord
from config import users_collection

class UserActivity:
    def __init__(self, user_id: str):
        self.user_id = user_id

    async def update_activity(self, activity_type: str, value: int):
        await users_collection.update_one(
            {"user_id": self.user_id},
            {"$inc": {f"activity.{activity_type}": value}},
            upsert=True
        )

    async def get_activity(self):
        user_data = await users_collection.find_one({"user_id": self.user_id})
        # Handle the case where the user might not be in the database yet
        if user_data:
            return user_data.get("activity", {})
        return {}
