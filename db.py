import logging
from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorCollection
from config import MONGODB_URI
import functools
import inspect

logger = logging.getLogger(__name__)

class LoggingCollectionProxy:
    def __init__(self, collection: AsyncIOMotorCollection):
        self._collection = collection

    def __getattr__(self, name):
        original_attr = getattr(self._collection, name)

        if callable(original_attr):
            @functools.wraps(original_attr)
            async def wrapper(*args, **kwargs):
                logger.debug(f"DB CALL: {self._collection.name}.{name}(args={args!r}, kwargs={kwargs!r})")
                
                result = original_attr(*args, **kwargs)

                if inspect.isawaitable(result):
                    return await result
                else:
                    return result
            return wrapper
        else:
            return original_attr

class Database:
    def __init__(self, uri):
        self._client = AsyncIOMotorClient(uri)
        self._db = self._client["SlamGuruS2"]
        self.users = LoggingCollectionProxy(self._db["users"])
        self.cards = LoggingCollectionProxy(self._db["cards"])
        self.bans = LoggingCollectionProxy(self._db["bans"])
        self.maintenance = LoggingCollectionProxy(self._db["maintenance"])
        self.bot_status = LoggingCollectionProxy(self._db["bot_status"])
        self.lfam_config = LoggingCollectionProxy(self._db["lfam_config"])
        self.ring_config = LoggingCollectionProxy(self._db["ring_config"])
        self.announcements = LoggingCollectionProxy(self._db["announcements"])
        self.hand_matches  = LoggingCollectionProxy(self._db["hand_matches"])
        self.hand_flag     = LoggingCollectionProxy(self._db["hand_flag"])
        self.hand_settings = LoggingCollectionProxy(self._db["hand_settings"])

    async def init_indexes(self):
        try:
            await self.users.create_index("user_id", unique=True)
            await self.bans.create_index("user_id", unique=True)
            await self.cards.create_index("ovr")
            logger.info("Database indexes created successfully.")
            return True
        except Exception as e:
            logger.error(f"Error initializing database indexes: {e}")
            return False

if not MONGODB_URI:
    logger.critical("MONGODB_URI is not defined. The bot cannot connect to the database.")
    db = None
else:
    db = Database(MONGODB_URI)
