import logging
from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorCollection
from config import MONGODB_URI
import functools
import inspect

logger = logging.getLogger(__name__)

class LoggingCollectionProxy:
    """A proxy for an AsyncIOMotorCollection that logs all method calls."""
    def __init__(self, collection: AsyncIOMotorCollection):
        self._collection = collection

    def __getattr__(self, name):
        # Get the original attribute (e.g., find_one, update_one) from the real collection
        original_attr = getattr(self._collection, name)

        # If the attribute is a callable method, we wrap it in our logging logic
        if callable(original_attr):
            @functools.wraps(original_attr)
            async def wrapper(*args, **kwargs):
                # Log the database call before it happens
                # Using DEBUG level to avoid spamming logs in production
                logger.debug(f"DB CALL: {self._collection.name}.{name}(args={args!r}, kwargs={kwargs!r})")
                
                # Call the original motor method first
                result = original_attr(*args, **kwargs)

                # Now, check if the *result* is awaitable
                if inspect.isawaitable(result):
                    return await result
                else:
                    # If not awaitable (like a cursor), return it directly
                    return result
            return wrapper
        else:
            # If it's not a method (e.g., collection.name), just return it directly
            return original_attr

class Database:
    """A class to manage the bot's database connection and collections."""
    def __init__(self, uri):
        self._client = AsyncIOMotorClient(uri)
        self._db = self._client["test"]

        # Define collections as attributes, wrapped by our logging proxy
        self.users = LoggingCollectionProxy(self._db["users"])
        self.cards = LoggingCollectionProxy(self._db["cards"])
        self.bans = LoggingCollectionProxy(self._db["bans"])
        self.maintenance = LoggingCollectionProxy(self._db["maintenance"])
        self.bot_status = LoggingCollectionProxy(self._db["bot_status"])

    async def init_indexes(self):
        """Creates necessary indexes for the collections."""
        try:
            await self.users.create_index("user_id", unique=True)
            await self.bans.create_index("user_id", unique=True)
            await self.cards.create_index("ovr")
            logger.info("Database indexes created successfully.")
            return True
        except Exception as e:
            logger.error(f"Error initializing database indexes: {e}")
            return False

# Create a single, importable instance of the Database class
if not MONGODB_URI:
    logger.critical("MONGODB_URI is not defined. The bot cannot connect to the database.")
    db = None
else:
    db = Database(MONGODB_URI)
