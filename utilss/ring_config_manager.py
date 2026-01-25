import logging
import asyncio
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict, Any
from db import db

logger = logging.getLogger(__name__)

# Default configuration values
DEFAULT_CONFIG = {
    "_id": "ring_settings",
    "auto_win_trophies": 50,
    "penalty_trophies": 15,
    "win_calculation": {
        "base_gain": 50,
        "min_gain": 30,
        "max_gain": 50,
        "ovr_multiplier": 0.5,
        "random_variation": 2
    },
    "loss_calculation": {
        "base_loss": -20,
        "min_loss": -30,
        "max_loss": -10,
        "ovr_multiplier": 0.5,
        "random_variation": 2
    },
    "last_updated": datetime.now(timezone.utc)
}

class RingConfigManager:
    """
    Singleton configuration manager for ring match settings.
    Provides caching with TTL to minimize database calls.
    """
    _instance: Optional['RingConfigManager'] = None
    _lock = asyncio.Lock()
    
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance
    
    def __init__(self):
        if self._initialized:
            return
        
        self._config_cache: Optional[Dict[str, Any]] = None
        self._cache_timestamp: Optional[datetime] = None
        self._cache_duration = timedelta(minutes=5)  # 5 minute cache
        self._initialized = True
    
    async def _ensure_config_exists(self) -> None:
        """Ensure the configuration document exists in the database."""
        existing_config = await db.ring_config.find_one({"_id": "ring_settings"})
        if not existing_config:
            logger.info("Ring configuration not found, creating default configuration")
            await db.ring_config.insert_one(DEFAULT_CONFIG.copy())
            logger.info("Default ring configuration created successfully")
    
    async def get_config(self, force_refresh: bool = False) -> Dict[str, Any]:
        """
        Retrieve ring configuration with caching.
        
        Args:
            force_refresh: If True, bypass cache and fetch from database
            
        Returns:
            Configuration dictionary
        """
        async with self._lock:
            current_time = datetime.now(timezone.utc)
            
            # Check if cache is valid
            if (not force_refresh and 
                self._config_cache is not None and 
                self._cache_timestamp is not None and 
                current_time - self._cache_timestamp < self._cache_duration):
                logger.debug("Using cached ring configuration")
                return self._config_cache.copy()
            
            # Fetch from database
            try:
                await self._ensure_config_exists()
                config = await db.ring_config.find_one({"_id": "ring_settings"})
                
                if config:
                    # Remove MongoDB _id field for cleaner usage
                    config_copy = dict(config)
                    self._config_cache = config_copy
                    self._cache_timestamp = current_time
                    logger.info("Ring configuration loaded from database")
                    return config_copy.copy()
                else:
                    # Fallback to default if somehow still not found
                    logger.warning("Ring configuration not found after creation attempt, using defaults")
                    self._config_cache = DEFAULT_CONFIG.copy()
                    self._cache_timestamp = current_time
                    return DEFAULT_CONFIG.copy()
                    
            except Exception as e:
                logger.error(f"Error fetching ring configuration: {e}", exc_info=True)
                # If we have cached data, return it even if expired
                if self._config_cache:
                    logger.warning("Using stale cache due to database error")
                    return self._config_cache.copy()
                # Otherwise, return defaults
                logger.warning("Using default configuration due to database error")
                return DEFAULT_CONFIG.copy()
    
    async def refresh_cache(self) -> Dict[str, Any]:
        """Force refresh the configuration cache."""
        logger.info("Forcing ring configuration cache refresh")
        return await self.get_config(force_refresh=True)
    
    async def update_config(self, updates: Dict[str, Any]) -> bool:
        """
        Update ring configuration in database.
        
        Args:
            updates: Dictionary of fields to update
            
        Returns:
            True if successful, False otherwise
        """
        try:
            updates["last_updated"] = datetime.now(timezone.utc)
            result = await db.ring_config.update_one(
                {"_id": "ring_settings"},
                {"$set": updates},
                upsert=True
            )
            
            if result.modified_count > 0 or result.upserted_id:
                logger.info(f"Ring configuration updated: {updates}")
                # Invalidate cache
                await self.refresh_cache()
                return True
            return False
            
        except Exception as e:
            logger.error(f"Error updating ring configuration: {e}", exc_info=True)
            return False
    
    async def get_auto_win_trophies(self) -> int:
        """Get auto win trophy reward."""
        config = await self.get_config()
        return config.get("auto_win_trophies", 15)
    
    async def get_penalty_trophies(self) -> int:
        """Get penalty trophy loss."""
        config = await self.get_config()
        return config.get("penalty_trophies", 15)
    
    async def calculate_trophy_change(self, is_win: bool, user_ovr: int, opponent_ovr: int) -> int:
        """
        Calculate trophy change for a match result.
        
        Args:
            is_win: Whether the user won
            user_ovr: User's card OVR
            opponent_ovr: Opponent's card OVR
            
        Returns:
            Trophy change (positive for gain, negative for loss)
        """
        import random
        
        config = await self.get_config()
        ovr_diff = user_ovr - opponent_ovr
        
        if is_win:
            win_calc = config.get("win_calculation", DEFAULT_CONFIG["win_calculation"])
            base_gain = win_calc.get("base_gain", 30)
            min_gain = win_calc.get("min_gain", 20)
            max_gain = win_calc.get("max_gain", 40)
            ovr_multiplier = win_calc.get("ovr_multiplier", 0.5)
            random_variation = win_calc.get("random_variation", 2)
            
            adjustment = -int(ovr_diff * ovr_multiplier)
            trophy_change = base_gain + adjustment
            return random.randint(
                max(min_gain, trophy_change - random_variation),
                min(max_gain, trophy_change + random_variation)
            )
        else:
            loss_calc = config.get("loss_calculation", DEFAULT_CONFIG["loss_calculation"])
            base_loss = loss_calc.get("base_loss", -20)
            min_loss = loss_calc.get("min_loss", -30)
            max_loss = loss_calc.get("max_loss", -10)
            ovr_multiplier = loss_calc.get("ovr_multiplier", 0.5)
            random_variation = loss_calc.get("random_variation", 2)
            
            adjustment = -int(ovr_diff * ovr_multiplier)
            trophy_change = base_loss - adjustment
            return random.randint(
                max(min_loss, trophy_change - random_variation),
                min(max_loss, trophy_change + random_variation)
            )

# Global instance
ring_config = RingConfigManager()
