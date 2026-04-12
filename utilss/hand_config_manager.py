import asyncio
import logging
from datetime import datetime, timezone, timedelta
from typing import Any, Optional, cast
from pymongo.results import UpdateResult
from db import db

logger = logging.getLogger(__name__)

# ── Fallback defaults (used when DB is unreachable) ───────────────────────────
DEFAULT_CONFIG: dict[str, Any] = {
    "_id":                   "hand_settings",
    "turn_timeout":          30,
    "toss_timeout":          30,
    "auto_win_score":        80,
    "min_pin_score":         30,
    "max_recovery_uses":     2,
    "recovery_debuff":       10,
    "bar_length":            10,
    "lobby_timeout_singles": 120,
    "lobby_timeout_tag":     180,
    "flag_cache_ttl":        60,
    "stats_cache_ttl":       1800,
    "max_afk_warnings":      2,
    "gap_table": {
        "0": {"name": "Blocked",  "points": 0},
        "1": {"name": "Punch",    "points": 2},
        "2": {"name": "Kick",     "points": 4},
        "3": {"name": "Grapple",  "points": 6},
        "4": {"name": "RKO",      "points": 8},
        "5": {"name": "Finisher", "points": 10},
    },
    "pin_thresholds": {
        "30": 3,
        "40": 4,
        "50": 5,
        "60": 6,
    },
    "last_updated": None,
}

# ── Keys editable via /handadmin config set, with their validation ranges ─────
EDITABLE_KEYS: dict[str, dict[str, Any]] = {
    "turn_timeout":          {"type": int, "min": 10,  "max": 120},
    "toss_timeout":          {"type": int, "min": 10,  "max": 120},
    "auto_win_score":        {"type": int, "min": 40,  "max": 200},
    "min_pin_score":         {"type": int, "min": 10,  "max": 60},
    "max_recovery_uses":     {"type": int, "min": 0,   "max": 5},
    "recovery_debuff":       {"type": int, "min": 0,   "max": 30},
    "bar_length":            {"type": int, "min": 5,   "max": 20},
    "lobby_timeout_singles": {"type": int, "min": 30,  "max": 600},
    "lobby_timeout_tag":     {"type": int, "min": 30,  "max": 600},
    "flag_cache_ttl":        {"type": int, "min": 10,  "max": 300},
    "stats_cache_ttl":       {"type": int, "min": 60,  "max": 7200},
    "max_afk_warnings":      {"type": int, "min": 1,   "max": 5},
}


class HandConfigManager:
    """
    Singleton config manager for Hand Match game settings.

    Reads from and writes to the `hand_settings` MongoDB document.
    5-minute TTL in-memory cache avoids a DB round-trip on every turn.
    Falls back to DEFAULT_CONFIG if the DB is unreachable.
    """

    _instance: Optional["HandConfigManager"] = None
    _lock = asyncio.Lock()

    def __new__(cls) -> "HandConfigManager":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self) -> None:
        if self._initialized:
            return
        self._config_cache: Optional[dict[str, Any]] = None
        self._cache_timestamp: Optional[datetime]    = None
        self._cache_duration = timedelta(minutes=5)
        self._initialized    = True

    # ── Internal ──────────────────────────────────────────────────────────────

    async def _ensure_exists(self) -> None:
        existing = await db.hand_settings.find_one({"_id": "hand_settings"})
        if not existing:
            logger.info("[HandConfig] No settings doc found — inserting defaults")
            doc = {k: v for k, v in DEFAULT_CONFIG.items() if k != "last_updated"}
            doc["last_updated"] = datetime.now(timezone.utc)
            await db.hand_settings.insert_one(doc)

    # ── Public: read ──────────────────────────────────────────────────────────

    async def get_config(self, force_refresh: bool = False) -> dict[str, Any]:
        async with self._lock:
            now = datetime.now(timezone.utc)
            cache_valid = (
                not force_refresh
                and self._config_cache is not None
                and self._cache_timestamp is not None
                and (now - self._cache_timestamp) < self._cache_duration
            )
            if cache_valid:
                logger.debug("[HandConfig] Returning cached config")
                return dict(self._config_cache)  # type: ignore[arg-type]

            try:
                await self._ensure_exists()
                doc = await db.hand_settings.find_one({"_id": "hand_settings"})
                if doc:
                    self._config_cache    = cast(dict[str, Any], doc)
                    self._cache_timestamp = now
                    logger.info("[HandConfig] Config loaded from DB")
                    return dict(self._config_cache)
            except Exception as e:
                logger.error(f"[HandConfig] DB read failed: {e}", exc_info=True)
                if self._config_cache:
                    logger.warning("[HandConfig] Using stale cache (DB error)")
                    return dict(self._config_cache)

            logger.warning("[HandConfig] Using hardcoded defaults (DB unavailable)")
            return dict(DEFAULT_CONFIG)

    async def refresh_cache(self) -> dict[str, Any]:
        return await self.get_config(force_refresh=True)

    # ── Public: write ─────────────────────────────────────────────────────────

    async def update_config(self, updates: dict[str, Any]) -> bool:
        try:
            updates["last_updated"] = datetime.now(timezone.utc)
            result = cast(UpdateResult, await db.hand_settings.update_one(
                {"_id": "hand_settings"},
                {"$set": updates},
                upsert=True,
            ))
            if result.modified_count > 0 or result.upserted_id:
                logger.info(f"[HandConfig] Updated: {updates}")
                await self.refresh_cache()
                return True
            # No change — key was already at that value; still refresh
            await self.refresh_cache()
            return True
        except Exception as e:
            logger.error(f"[HandConfig] Update failed: {e}", exc_info=True)
            return False

    async def reset_key(self, key: str) -> bool:
        """Reset a single editable key to its default."""
        if key not in EDITABLE_KEYS:
            return False
        return await self.update_config({key: DEFAULT_CONFIG[key]})

    async def reset_all(self) -> bool:
        """Reset all editable keys to defaults."""
        resets = {k: DEFAULT_CONFIG[k] for k in EDITABLE_KEYS}
        return await self.update_config(resets)

    # ── Typed getters ─────────────────────────────────────────────────────────

    async def get_turn_timeout(self) -> int:
        return (await self.get_config()).get("turn_timeout", DEFAULT_CONFIG["turn_timeout"])

    async def get_toss_timeout(self) -> int:
        return (await self.get_config()).get("toss_timeout", DEFAULT_CONFIG["toss_timeout"])

    async def get_auto_win_score(self) -> int:
        return (await self.get_config()).get("auto_win_score", DEFAULT_CONFIG["auto_win_score"])

    async def get_min_pin_score(self) -> int:
        return (await self.get_config()).get("min_pin_score", DEFAULT_CONFIG["min_pin_score"])

    async def get_max_recovery_uses(self) -> int:
        return (await self.get_config()).get("max_recovery_uses", DEFAULT_CONFIG["max_recovery_uses"])

    async def get_recovery_debuff(self) -> int:
        return (await self.get_config()).get("recovery_debuff", DEFAULT_CONFIG["recovery_debuff"])

    async def get_bar_length(self) -> int:
        return (await self.get_config()).get("bar_length", DEFAULT_CONFIG["bar_length"])

    async def get_lobby_timeout(self, mode: str) -> float:
        key = "lobby_timeout_singles" if mode == "singles" else "lobby_timeout_tag"
        return float((await self.get_config()).get(key, DEFAULT_CONFIG[key]))

    async def get_flag_cache_ttl(self) -> int:
        return (await self.get_config()).get("flag_cache_ttl", DEFAULT_CONFIG["flag_cache_ttl"])

    async def get_stats_cache_ttl(self) -> int:
        return (await self.get_config()).get("stats_cache_ttl", DEFAULT_CONFIG["stats_cache_ttl"])

    async def get_gap_table(self) -> dict[int, tuple[str, int]]:
        """Return gap table as {gap_int: (move_name, points)}."""
        raw: dict = (await self.get_config()).get("gap_table", DEFAULT_CONFIG["gap_table"])
        return {int(k): (v["name"], v["points"]) for k, v in raw.items()}

    async def get_pin_thresholds(self) -> dict[int, int]:
        """Return pin thresholds as {score_floor_int: kickout_ceiling_int}."""
        raw: dict = (await self.get_config()).get("pin_thresholds", DEFAULT_CONFIG["pin_thresholds"])
        return {int(k): int(v) for k, v in raw.items()}


# ── Module-level singleton ────────────────────────────────────────────────────
hand_config_mgr = HandConfigManager()
