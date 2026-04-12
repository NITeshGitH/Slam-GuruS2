from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from db import db
from utilss.hand_config_manager import hand_config_mgr

logger = logging.getLogger(__name__)

_FLAG_DOC_ID      = "hand_flag_state"
_WHITELIST_DOC_ID = "hand_whitelist"

# Fallback TTLs — used before the first DB read completes
_DEFAULT_FLAG_CACHE_TTL  = 60
_DEFAULT_STATS_CACHE_TTL = 1800


@dataclass
class _CacheEntry:
    data: dict
    expires_at: float   # monotonic timestamp


class HandStatsCache:
    """
    In-memory TTL store for Hand Match stats during dev/testing mode.

    Namespace: dev:handmatch:user:{user_id}

    No data ever reaches MongoDB when this cache is active.
    Entries auto-expire — no manual cleanup required.
    """

    def __init__(self, ttl: int = _DEFAULT_STATS_CACHE_TTL):
        self._ttl = ttl
        self._store: dict[str, _CacheEntry] = {}

    def _key(self, user_id: str) -> str:
        return f"dev:handmatch:user:{user_id}"

    def _evict_expired(self) -> None:
        now = time.monotonic()
        expired = [k for k, v in self._store.items() if v.expires_at <= now]
        for k in expired:
            del self._store[k]

    def get(self, user_id: str) -> Optional[dict]:
        """Return cached stats for user, or None if missing/expired."""
        self._evict_expired()
        entry = self._store.get(self._key(user_id))
        if entry is None:
            logger.debug(f"[HandCache] MISS for user {user_id}")
            return None
        logger.debug(f"[HandCache] HIT for user {user_id}")
        return dict(entry.data)

    def update(self, user_id: str, increment: dict[str, int]) -> None:
        """
        Increment stat fields for a user.
        Creates an entry if not present (with full TTL).
        Refreshes TTL on every write.
        """
        self._evict_expired()
        key = self._key(user_id)
        existing = self._store.get(key)
        data = dict(existing.data) if existing else {}

        for stat_key, delta in increment.items():
            data[stat_key] = data.get(stat_key, 0) + delta

        self._store[key] = _CacheEntry(
            data=data,
            expires_at=time.monotonic() + self._ttl,
        )
        logger.info(
            f"[HandCache] WRITE (dev-mode) — user={user_id} "
            f"delta={increment} ttl={self._ttl}s"
        )

    def flush(self) -> int:
        """Clear all cached entries. Returns count removed."""
        count = len(self._store)
        self._store.clear()
        logger.info(f"[HandCache] FLUSH — removed {count} entries")
        return count

    def stats_summary(self) -> dict:
        """Return observability snapshot for admin dashboards."""
        self._evict_expired()
        return {
            "active_entries":  len(self._store),
            "ttl_seconds":     self._ttl,
        }


class HandFeatureFlag:
    """
    Centralized feature flag for the Hand Match system.

    State is persisted in MongoDB (`hand_flag` collection) so it
    survives bot restarts. An in-memory cache avoids a DB round-trip
    on every command — the cache refreshes every FLAG_CACHE_TTL_SEC seconds.

    Fail-safe defaults:
      • If DB read fails  → flag treated as OFF (deny access)
      • If whitelist load fails → whitelist treated as empty (deny all)

    Dev-mode (flag ON):
      • Only whitelisted user IDs may run /hand commands
      • Stat writes are routed to HandStatsCache, NOT MongoDB
      • Audit log written to DB on every flag toggle
    """

    def __init__(self) -> None:
        # ── In-memory flag cache ──────────────────────────────
        self._flag_enabled: bool               = False
        self._whitelist: set[int]              = set()
        self._cache_expires_at: float          = 0.0   # monotonic; 0 = stale

        # ── Observability counters ────────────────────────────
        self._blocked_attempts: int            = 0
        self._allowed_attempts: int            = 0

        # ── Dev-mode stats cache ──────────────────────────────
        self.cache = HandStatsCache(ttl=_DEFAULT_STATS_CACHE_TTL)

        self._lock = asyncio.Lock()

    # ── Internal: load from DB ────────────────────────────────────────────────

    async def _load(self) -> None:
        """Read flag + whitelist from DB and refresh the in-memory cache."""
        try:
            flag_ttl = _DEFAULT_FLAG_CACHE_TTL
            try:
                flag_ttl = await hand_config_mgr.get_flag_cache_ttl()
                stats_ttl = await hand_config_mgr.get_stats_cache_ttl()
                self.cache._ttl = stats_ttl
            except Exception:
                pass

            doc    = await db.hand_flag.find_one({"_id": _FLAG_DOC_ID})
            wl_doc = await db.hand_flag.find_one({"_id": _WHITELIST_DOC_ID})

            self._flag_enabled = bool(doc.get("enabled", False)) if isinstance(doc, dict) else False
            raw_wl = wl_doc.get("user_ids", []) if isinstance(wl_doc, dict) else []
            self._whitelist = set(int(uid) for uid in raw_wl)

        except Exception as e:
            logger.error(f"[HandFlag] DB read failed — defaulting to OFF: {e}")
            self._flag_enabled = False
            self._whitelist    = set()
            flag_ttl           = _DEFAULT_FLAG_CACHE_TTL

        self._cache_expires_at = time.monotonic() + flag_ttl

    async def _ensure_fresh(self) -> None:
        """Refresh cache if stale."""
        if time.monotonic() >= self._cache_expires_at:
            async with self._lock:
                if time.monotonic() >= self._cache_expires_at:
                    await self._load()

    # ── Public read API ───────────────────────────────────────────────────────

    async def is_dev_mode(self) -> bool:
        """Return True if the feature flag is currently ON (dev/testing mode)."""
        await self._ensure_fresh()
        return self._flag_enabled

    async def is_user_allowed(self, user_id: int) -> bool:
        """
        Gate check:
          • Flag OFF → everyone allowed (normal production path).
          • Flag ON  → only whitelisted IDs allowed.
        """
        await self._ensure_fresh()

        if not self._flag_enabled:
            self._allowed_attempts += 1
            logger.debug(f"[HandFlag] ALLOW user={user_id} (flag=OFF, open access)")
            return True

        allowed = user_id in self._whitelist
        if allowed:
            self._allowed_attempts += 1
            logger.info(f"[HandFlag] ALLOW user={user_id} (flag=ON, whitelisted)")
        else:
            self._blocked_attempts += 1
            logger.warning(f"[HandFlag] BLOCK user={user_id} (flag=ON, not whitelisted)")
        return allowed

    def should_persist_to_db(self) -> bool:
        """Return True when it is safe to write stats to MongoDB."""
        return not self._flag_enabled

    # ── Stats routing ─────────────────────────────────────────────────────────

    async def record_stats(
        self,
        winner_id: str,
        loser_id: str,
        winner_inc: dict,
        loser_inc: dict,
        match_doc: dict,
    ) -> None:
        """
        Route stat writes to the correct backend:
          • Flag OFF → MongoDB (production)
          • Flag ON  → HandStatsCache (ephemeral, no DB writes)
        """
        if self.should_persist_to_db():
            # ── Production path ───────────────────────────────────
            await db.hand_matches.insert_one(match_doc)
            await db.users.update_one(
                {"user_id": winner_id}, {"$inc": winner_inc}, upsert=True
            )
            await db.users.update_one(
                {"user_id": loser_id}, {"$inc": loser_inc}, upsert=True
            )
            # push recent match outcomes (capped at last 10)
            await db.users.update_one(
                {"user_id": winner_id},
                {"$push": {"hand_stats.recent": {"$each": ["W"], "$slice": -10}}},
                upsert=True,
            )
            await db.users.update_one(
                {"user_id": loser_id},
                {"$push": {"hand_stats.recent": {"$each": ["L"], "$slice": -10}}},
                upsert=True,
            )
            logger.info(
                f"[HandFlag] DB WRITE — winner={winner_id} loser={loser_id} "
                f"env=production"
            )
        else:
            # ── Dev-mode path: cache only, NEVER touch production DB ──
            self.cache.update(winner_id, winner_inc)
            self.cache.update(loser_id, loser_inc)
            logger.info(
                f"[HandFlag] CACHE WRITE — winner={winner_id} loser={loser_id} "
                f"env=dev_mode (match_id={match_doc.get('match_id', '?')})"
            )

    async def get_cached_stats(self, user_id: str) -> dict:
        """Retrieve dev-mode cached stats for a user (empty dict if none)."""
        return self.cache.get(user_id) or {}

    # ── Admin: toggle flag ────────────────────────────────────────────────────

    async def set_flag(self, enabled: bool, toggled_by: int) -> None:
        """
        Enable or disable dev mode. Persists to DB, refreshes cache.
        Emits an audit log entry.
        """
        async with self._lock:
            await db.hand_flag.update_one(
                {"_id": _FLAG_DOC_ID},
                {"$set": {"enabled": enabled}},
                upsert=True,
            )
            await db.hand_flag.insert_one({
                "_id":        None,     # let MongoDB generate
                "event":      "flag_change",
                "enabled":    enabled,
                "toggled_by": str(toggled_by),
                "timestamp":  datetime.now(timezone.utc),
            })
            self._flag_enabled     = enabled
            flag_ttl               = _DEFAULT_FLAG_CACHE_TTL
            try:
                flag_ttl = await hand_config_mgr.get_flag_cache_ttl()
            except Exception:
                pass
            self._cache_expires_at = time.monotonic() + flag_ttl

        action = "ENABLED (dev mode ON)" if enabled else "DISABLED (production mode)"
        logger.warning(
            f"[HandFlag] FLAG TOGGLED → {action} by user_id={toggled_by}"
        )

    # ── Admin: whitelist management ───────────────────────────────────────────

    async def add_tester(self, user_id: int, added_by: int) -> bool:
        """Add a user to the tester whitelist. Returns False if already present."""
        await self._ensure_fresh()
        if user_id in self._whitelist:
            return False

        await db.hand_flag.update_one(
            {"_id": _WHITELIST_DOC_ID},
            {"$addToSet": {"user_ids": user_id}},
            upsert=True,
        )
        self._whitelist.add(user_id)
        logger.info(
            f"[HandFlag] WHITELIST ADD — user={user_id} added_by={added_by}"
        )
        return True

    async def remove_tester(self, user_id: int, removed_by: int) -> bool:
        """Remove a user from the whitelist. Returns False if not present."""
        await self._ensure_fresh()
        if user_id not in self._whitelist:
            return False

        await db.hand_flag.update_one(
            {"_id": _WHITELIST_DOC_ID},
            {"$pull": {"user_ids": user_id}},
        )
        self._whitelist.discard(user_id)
        logger.info(
            f"[HandFlag] WHITELIST REMOVE — user={user_id} removed_by={removed_by}"
        )
        return True

    async def get_whitelist(self) -> list[int]:
        """Return the current whitelist as a list of user IDs."""
        await self._ensure_fresh()
        return sorted(self._whitelist)

    # ── Admin: cache management ───────────────────────────────────────────────

    def flush_cache(self) -> int:
        """Flush all dev-mode stat cache entries (rollback dev data)."""
        count = self.cache.flush()
        logger.warning(f"[HandFlag] CACHE FLUSH — {count} dev-mode entries cleared")
        return count

    # ── Observability ─────────────────────────────────────────────────────────

    async def get_status(self) -> dict:
        """Return a full observability snapshot for admin dashboards."""
        await self._ensure_fresh()
        return {
            "dev_mode_enabled":    self._flag_enabled,
            "whitelist_size":      len(self._whitelist),
            "allowed_attempts":    self._allowed_attempts,
            "blocked_attempts":    self._blocked_attempts,
            "cache":               self.cache.stats_summary(),
            "cache_ttl_sec":       await hand_config_mgr.get_flag_cache_ttl(),
            "flag_cache_expires_in": max(
                0.0, self._cache_expires_at - time.monotonic()
            ),
        }


hand_flag = HandFeatureFlag()
