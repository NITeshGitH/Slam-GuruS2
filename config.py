from motor.motor_asyncio import AsyncIOMotorClient
import os
from dotenv import load_dotenv
from datetime import datetime, timedelta
from collections import defaultdict
load_dotenv()
MONGODB_URI = os.getenv('MONGODB_URI')
client = AsyncIOMotorClient(MONGODB_URI)
db = client["test"]
users_collection = db["users"]
cards_collection = db["cards"]
bans_collection = db["bans"]
maintenance_collection = db["maintenance"]
claim_cooldowns = {}
slots_cooldowns = {}
active_buy_transactions = set()
active_sell_transactions = set()
banned_users = set()

# Gameplay constants
CARD_INVENTORY_LIMIT = 20
MAX_DROPDOWN_OPTIONS = 25
DAILY_COOLDOWN_HOURS = 24
DAILY_REWARD_COINS = 5000
DAILY_REWARD_XP = 10
STREAK_BREAK_HOURS = DAILY_COOLDOWN_HOURS * 2
STREAK_BONUS_MIN_OVR = 82
STREAK_BONUS_MAX_OVR = 84
rate_limits = defaultdict(lambda: defaultdict(list))

async def init_db():
   try:
       # Create indexes
       await users_collection.create_index("user_id", unique=True)
       await bans_collection.create_index("user_id", unique=True)
       await cards_collection.create_index("ovr")
       return True
   except Exception as e:
       print(f"Error initializing database: {e}")
       return False
   
   
async def cleanup_cooldowns():
    """Clean up expired cooldowns"""
    global claim_cooldowns, slots_cooldowns
    current_time = datetime.now()
    
    claim_cooldowns = {
        user_id: time 
        for user_id, time in claim_cooldowns.items() 
        if (current_time - time) < timedelta(hours=2)
    }
    
    slots_cooldowns = {
        user_id: time 
        for user_id, time in slots_cooldowns.items() 
        if (current_time - time) < timedelta(hours=1)
    }

async def check_rate_limit(user_id: str, command: str, limit: int, window: int) -> bool:
    """Check if user has exceeded rate limit"""
    current = datetime.now()
    if user_id not in rate_limits:
        rate_limits[user_id] = defaultdict(list)
    
    user_limits = rate_limits[user_id]
    if command in user_limits:
        user_limits[command] = [
            time for time in user_limits[command] 
            if (current - time) < timedelta(seconds=window)
        ]
    
    # Check if limit is reached
    if len(user_limits.get(command, [])) >= limit:
        return False
    
    # Add current timestamp to the list
    user_limits[command].append(current)
    return True