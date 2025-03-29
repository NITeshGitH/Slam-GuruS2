import discord
from config import users_collection

class UserActivity:
    def __init__(self, user_id: str):
        self.user_id = user_id
        self.activity_data = {}

    async def update_activity(self, activity_type: str, value: int):
        if self.user_id not in self.activity_data:
            self.activity_data[self.user_id] = {}
        if activity_type not in self.activity_data[self.user_id]:
            self.activity_data[self.user_id][activity_type] = 0
        self.activity_data[self.user_id][activity_type] += value

        # Update the database
        await users_collection.update_one(
            {"user_id": self.user_id},
            {"$set": {f"activity.{activity_type}": self.activity_data[self.user_id][activity_type]}}
        )

    async def get_activity(self):
        user_data = await users_collection.find_one({"user_id": self.user_id})
        return user_data.get("activity", {})
