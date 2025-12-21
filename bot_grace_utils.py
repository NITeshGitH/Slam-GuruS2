from datetime import datetime, timezone, timedelta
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

async def record_announcement_time():
    """Records when the restart announcement was last sent."""
    try:
        announcement_time = datetime.now(timezone.utc).isoformat() # type: ignore
        await db.bot_status.update_one(
            {"_id": "last_announcement"},
            {"$set": {"time": announcement_time}},
            upsert=True
        )
        logger.info(f"Announcement time recorded: {announcement_time}")
    except Exception as e:
        logger.error(f"Failed to record announcement time: {e}")

async def get_last_announcement_time() -> datetime | None:
    """Fetches the last time a restart announcement was sent."""
    doc = await db.bot_status.find_one({"_id": "last_announcement"})
    announcement_time_str = doc.get("time") if isinstance(doc, dict) else None
    if announcement_time_str:
        return datetime.fromisoformat(announcement_time_str)
    return None

async def get_shutdown_time() -> datetime | None:
    """Fetches the bot's last shutdown time from the database."""
    doc = await db.bot_status.find_one({"_id": "shutdown_time"})
    shutdown_time_str = doc.get("time") if isinstance(doc, dict) else None
    if shutdown_time_str:
        return datetime.fromisoformat(shutdown_time_str)
    return None

async def record_shutdown_time():
    """Records when the bot is shutting down."""
    try:
        shutdown_time = datetime.now(timezone.utc).isoformat() # type: ignore
        await db.bot_status.update_one(
            {"_id": "shutdown_time"},
            {"$set": {"time": shutdown_time}},
            upsert=True
        )
        logger.info(f"Bot shutdown time recorded: {shutdown_time}")
    except Exception as e:
        logger.error(f"Failed to record bot shutdown time: {e}")

def format_downtime(downtime_duration: timedelta) -> str:
    """Formats a timedelta into a human-readable downtime string."""
    total_seconds = int(downtime_duration.total_seconds())
    
    if total_seconds < 60:
        return f"{total_seconds} seconds"
    elif total_seconds < 3600:
        minutes = total_seconds // 60
        seconds = total_seconds % 60
        return f"{minutes} minute{'s' if minutes != 1 else ''}" + (f" {seconds} second{'s' if seconds != 1 else ''}" if seconds > 0 else "")
    else:
        hours = total_seconds // 3600
        minutes = (total_seconds % 3600) // 60
        return f"{hours} hour{'s' if hours != 1 else ''}" + (f" {minutes} minute{'s' if minutes != 1 else ''}" if minutes > 0 else "")