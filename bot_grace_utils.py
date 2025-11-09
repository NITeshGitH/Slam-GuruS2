from datetime import datetime, timezone
import logging
from db import db

logger = logging.getLogger(__name__)

async def record_restart_time():
    """Records the bot's restart time in the database."""
    try:
        restart_time = datetime.now(timezone.utc).isoformat() # type: ignore
        await db.bot_status.update_one(
            {"_id": "restart_time"},
            {"$set": {"time": restart_time}},
            upsert=True
        )
        logger.info(f"Bot restart time recorded: {restart_time}")
    except Exception as e:
        logger.error(f"Failed to record bot restart time: {e}")

async def get_restart_time() -> datetime | None:
    """Fetches the bot's last restart time from the database."""
    doc = await db.bot_status.find_one({"_id": "restart_time"})
    # Use isinstance to help the type checker understand that 'doc' is a dictionary.
    restart_time_str = doc.get("time") if isinstance(doc, dict) else None
    if restart_time_str:
        return datetime.fromisoformat(restart_time_str)
    return None