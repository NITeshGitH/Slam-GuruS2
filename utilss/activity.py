from db import db

# Title progression — based on total ring wins
TITLES = [
    {"name": "🟢 Rookie",        "emoji": "🟢", "ring_wins": 0},
    {"name": "🔵 Mid-Carder",    "emoji": "🔵", "ring_wins": 10},
    {"name": "🟣 Main Eventer",  "emoji": "🟣", "ring_wins": 25},
    {"name": "🟡 Living Legend", "emoji": "🟡", "ring_wins": 50},
    {"name": "🔴 Icon",          "emoji": "🔴", "ring_wins": 100},
    {"name": "👑 Hall of Famer", "emoji": "👑", "ring_wins": 200},
]


def get_title(ring_wins: int) -> dict:
    """Return the highest title achieved for the given ring win count."""
    current_title = TITLES[0]
    for title in TITLES:
        if ring_wins >= title["ring_wins"]:
            current_title = title
        else:
            break
    return current_title


def get_next_title(ring_wins: int) -> dict | None:
    """Return the next title to unlock, or None if at max."""
    for title in TITLES:
        if ring_wins < title["ring_wins"]:
            return title
    return None


class UserActivity:
    def __init__(self, user_id: str):
        self.user_id = user_id

    async def update_activity(self, activity_type: str, value: int):
        await db.users.update_one(
            {"user_id": self.user_id},
            {"$inc": {f"activity.{activity_type}": value}},
            upsert=True
        )

    async def get_activity(self):
        user_data = await db.users.find_one({"user_id": self.user_id})
        if isinstance(user_data, dict):
            return user_data.get("activity", {})
        return {}

    # — Convenience methods for ring tracking —

    async def increment_ring_matches(self):
        """Increment total ring matches played."""
        await self.update_activity("ring_matches", 1)

    async def increment_ring_wins(self):
        """Increment total ring wins."""
        await self.update_activity("ring_wins", 1)

    async def increment_ring_losses(self):
        """Increment total ring losses."""
        await self.update_activity("ring_losses", 1)

    async def record_ring_result(self, is_win: bool):
        """Record a ring match result — increments matches + win or loss."""
        await self.increment_ring_matches()
        if is_win:
            await self.increment_ring_wins()
        else:
            await self.increment_ring_losses()
