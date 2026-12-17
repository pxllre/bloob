"""
Redis caching layer for high-performance data access.

Provides Redis-based caching for:
- Leaderboards (sorted sets for O(log N) operations)
- Guild configurations
- User data
- Snipes
"""

import asyncio
import json
import logging
import os
from datetime import date, datetime
from typing import Any

import redis.asyncio as redis

log = logging.getLogger(__name__)


class DateTimeEncoder(json.JSONEncoder):
    """Custom JSON encoder that handles datetime and date objects."""

    def default(self, obj):
        if isinstance(obj, (datetime, date)):
            return obj.isoformat()
        return super().default(obj)


class RedisManager:
    """Redis cache manager with optimized leaderboard support."""

    def __init__(self):
        self.client: redis.Redis | None = None
        self.enabled = False
        self.reconnect_task = None  # Background reconnection task
        self.reconnect_interval = 60  # Retry every 60 seconds

        # Connection settings from environment
        self.host = os.getenv("REDIS_HOST", "localhost")
        self.port = int(os.getenv("REDIS_PORT", "6379"))
        self.password = os.getenv("REDIS_PASSWORD")
        self.db = int(os.getenv("REDIS_DB", "0"))

    async def connect(self):
        """Initialize Redis connection."""
        try:
            self.client = redis.Redis(
                host=self.host,
                port=self.port,
                password=self.password,
                db=self.db,
                decode_responses=True,
                socket_connect_timeout=5,
                socket_keepalive=True,
                health_check_interval=30,
            )

            # Test connection
            await self.client.ping()
            self.enabled = True
            print(f"✓ Redis connected ({self.host}:{self.port})")

        except Exception as e:
            print(f"✗ Redis connection failed: {e}")
            print("  Continuing without Redis cache")
            self.enabled = False
            self.client = None

            # Start reconnection task
            if not self.reconnect_task:
                import asyncio

                self.reconnect_task = asyncio.create_task(self._reconnection_loop())

    async def _reconnection_loop(self):
        """
        Background loop for automatic Redis reconnection.

        Attempts to reconnect every 60 seconds when Redis is unavailable.
        """
        import asyncio

        while not self.enabled:
            try:
                await asyncio.sleep(self.reconnect_interval)
                print("Attempting Redis reconnection...")

                # Try to reconnect
                self.client = redis.Redis(
                    host=self.host,
                    port=self.port,
                    password=self.password,
                    db=self.db,
                    decode_responses=True,
                    socket_connect_timeout=5,
                    socket_keepalive=True,
                    health_check_interval=30,
                )

                # Test connection
                await self.client.ping()
                self.enabled = True
                print(f"✓ Redis reconnected successfully ({self.host}:{self.port})")

                # Stop reconnection loop
                self.reconnect_task = None
                break

            except asyncio.CancelledError:
                break
            except Exception as e:
                print(f"  ✗ Reconnection failed: {e}")
                self.enabled = False
                self.client = None

    async def close(self):
        """Close Redis connection and stop reconnection task."""
        # Stop reconnection task if running
        if self.reconnect_task:
            self.reconnect_task.cancel()
            try:
                await self.reconnect_task
            except Exception:
                log.exception("close failed")
            self.reconnect_task = None

        # Close client connection
        if self.client:
            await self.client.close()
            print("✓ Redis connection closed")

    # =========================================================================
    # Leaderboard Operations (Sorted Sets)
    # =========================================================================

    async def set_leaderboard(self, guild_id: str, leaderboard_data: list[dict], ttl: int = 300):
        """
        Store leaderboard in Redis sorted set for fast rank queries.

        Args:
            guild_id: Guild ID
            leaderboard_data: List of {"user_id": str, "xp": int}
            ttl: Time to live in seconds (default 5 minutes)
        """
        if not self.enabled:
            return False

        try:
            key = f"leaderboard:xp:{guild_id}"

            # Use pipeline for atomic operations
            pipe = self.client.pipeline()

            # Delete old leaderboard
            pipe.delete(key)

            # Add all users to sorted set (score = xp)
            if leaderboard_data:
                mapping = {entry["user_id"]: entry["xp"] for entry in leaderboard_data}
                pipe.zadd(key, mapping)

            # Set expiration
            pipe.expire(key, ttl)

            await pipe.execute()
            return True

        except Exception as e:
            print(f"Redis leaderboard set error: {e}")
            return False

    async def get_leaderboard(self, guild_id: str, limit: int = 100) -> list[dict] | None:
        """
        Get leaderboard from Redis sorted set.

        Returns:
            List of {"user_id": str, "xp": int} sorted by XP descending
        """
        if not self.enabled:
            return None

        try:
            key = f"leaderboard:xp:{guild_id}"

            # Get top N users with scores (ZREVRANGE with WITHSCORES)
            results = await self.client.zrevrange(key, 0, limit - 1, withscores=True)

            if not results:
                return None

            # Convert to list of dicts
            leaderboard = [{"user_id": user_id, "xp": int(xp)} for user_id, xp in results]

            return leaderboard

        except Exception as e:
            print(f"Redis leaderboard get error: {e}")
            return None

    async def get_user_rank(self, guild_id: str, user_id: str) -> int | None:
        """
        Get user's rank in leaderboard (O(log N) operation).

        Returns:
            Rank (1-indexed) or None if not found
        """
        if not self.enabled:
            return None

        try:
            key = f"leaderboard:xp:{guild_id}"

            # ZREVRANK returns 0-indexed rank
            rank = await self.client.zrevrank(key, user_id)

            if rank is None:
                return None

            return rank + 1  # Convert to 1-indexed

        except Exception as e:
            print(f"Redis rank get error: {e}")
            return None

    async def update_user_xp(self, guild_id: str, user_id: str, xp: int):
        """
        Update single user's XP in leaderboard (O(log N) operation).
        Useful for incremental updates without full refresh.
        """
        if not self.enabled:
            return False

        try:
            key = f"leaderboard:xp:{guild_id}"

            # Check if leaderboard exists
            exists = await self.client.exists(key)
            if not exists:
                return False

            # Update score
            await self.client.zadd(key, {user_id: xp})
            return True

        except Exception as e:
            print(f"Redis XP update error: {e}")
            return False

    # =========================================================================
    # Gambling Leaderboard Operations (Sorted Sets)
    # =========================================================================

    async def set_gambling_leaderboard(self, leaderboard_data: list[dict], ttl: int = 300) -> bool:
        """
        Store gambling leaderboard in Redis sorted set for fast rank queries.

        Args:
            leaderboard_data: List of {"user_id": str, "total": int} (wallet + bank)
            ttl: Time to live in seconds (default 5 minutes)

        Returns:
            True if successful, False otherwise
        """
        if not self.enabled:
            return False

        try:
            key = "leaderboard:gambling"

            # Use pipeline for atomic operations
            pipe = self.client.pipeline()

            # Delete old leaderboard
            pipe.delete(key)

            # Add all users to sorted set (score = total coins)
            if leaderboard_data:
                mapping = {entry["user_id"]: entry["total"] for entry in leaderboard_data}
                pipe.zadd(key, mapping)

            # Set expiration
            pipe.expire(key, ttl)

            await pipe.execute()
            return True

        except Exception as e:
            print(f"Redis gambling leaderboard set error: {e}")
            return False

    async def get_gambling_leaderboard(self, limit: int = 10) -> list[dict] | None:
        """
        Get gambling leaderboard from Redis sorted set (instant O(log N + M) operation).

        Args:
            limit: Number of top users to retrieve

        Returns:
            List of {"user_id": str, "total": int, "rank": int} or None
        """
        if not self.enabled:
            return None

        try:
            key = "leaderboard:gambling"
            results = await self.client.zrevrange(key, 0, limit - 1, withscores=True)
            if not results:
                return None
            return [
                {"user_id": str(user_id), "total": int(score), "rank": i + 1}
                for i, (user_id, score) in enumerate(results)
            ]
        except Exception as e:
            print(f"Redis gambling leaderboard get error: {e}")
            return None

    # =========================================================================
    # User Statistics Operations
    # =========================================================================

    async def increment_user_stat(self, guild_id: str, user_id: str, stat_type: str, amount: int = 1) -> bool:
        """
        Atomically increment user statistic in Redis.

        Args:
            guild_id: Guild ID
            user_id: User ID
            stat_type: One of "messages", "voice", "invites"
            amount: Amount to increment by

        Returns:
            True if successful, False otherwise
        """
        if not self.enabled:
            return False

        try:
            key = f"stats:{stat_type}:{guild_id}:{user_id}"

            # Check if key exists
            exists = await self.client.exists(key)

            if exists:
                # Increment existing value
                await self.client.incrby(key, amount)
            else:
                # Initialize with amount and set TTL
                await self.client.setex(key, 1800, str(amount))

            return True

        except Exception as e:
            print(f"Redis user stat increment error: {e}")
            return False

    async def get_user_top_channels(self, guild_id: str, user_id: str) -> list[dict] | None:
        """
        Get user's top channels from Redis.

        Args:
            guild_id: Guild ID
            user_id: User ID

        Returns:
            List of {"channel_id": str, "count": int} or None if not cached
        """
        if not self.enabled:
            return None

        try:
            key = f"stats:top_channels:{guild_id}:{user_id}"
            value = await self.client.get(key)

            if value is None:
                return None

            return json.loads(value)

        except Exception as e:
            print(f"Redis top channels get error: {e}")
            return None

    async def set_user_top_channels(self, guild_id: str, user_id: str, channels: list[dict], ttl: int = 1800) -> bool:
        """
        Set user's top channels in Redis.

        Args:
            guild_id: Guild ID
            user_id: User ID
            channels: List of {"channel_id": str, "count": int} (max 5)
            ttl: Time to live in seconds (default 30 minutes)

        Returns:
            True if successful, False otherwise
        """
        if not self.enabled:
            return False

        try:
            key = f"stats:top_channels:{guild_id}:{user_id}"

            # Limit to 5 channels
            channels = channels[:5]

            await self.client.setex(key, ttl, json.dumps(channels))
            return True

        except Exception as e:
            print(f"Redis top channels set error: {e}")
            return False

    # =========================================================================
    # Daily Statistics Operations
    # =========================================================================

    # =========================================================================
    # Command Usage Statistics
    # =========================================================================

    async def increment_command_stats(
        self,
        global_counts: dict[str, int],
        guild_counts: dict[str, dict[str, int]],
    ) -> bool:
        """Batch-increment command usage counters."""
        if not self.enabled:
            return False

        if not global_counts and not guild_counts:
            return True

        try:
            pipe = self.client.pipeline()

            for command_name, amount in global_counts.items():
                if amount:
                    pipe.hincrby("stats:commands:global", command_name, amount)

            for guild_id, counts in guild_counts.items():
                key = f"stats:commands:guild:{guild_id}"
                for command_name, amount in counts.items():
                    if amount:
                        pipe.hincrby(key, command_name, amount)

            await pipe.execute()
            return True

        except Exception as e:
            print(f"Redis command stats increment error: {e}")
            return False

    async def get_command_stats(
        self,
        guild_id: str | None = None,
        limit: int | None = None,
    ) -> list[tuple]:
        """
        Get command usage counts sorted by popularity.

        Args:
            guild_id: Guild ID for per-guild stats, or None for global stats
            limit: Optional max number of results
        """
        if not self.enabled:
            return []

        try:
            key = f"stats:commands:guild:{guild_id}" if guild_id else "stats:commands:global"
            data = await self.client.hgetall(key)

            if not data:
                return []

            items = [(name, int(count)) for name, count in data.items()]
            items.sort(key=lambda item: item[1], reverse=True)

            if limit is not None:
                return items[:limit]
            return items

        except Exception as e:
            print(f"Redis command stats get error: {e}")
            return []

    # =========================================================================
    # Generic Key-Value Operations
    # =========================================================================

    async def get(self, key: str) -> Any | None:
        """Get value from Redis."""
        if not self.enabled:
            return None

        try:
            value = await self.client.get(key)

            if value is None:
                return None

            # Try to parse as JSON first
            try:
                return json.loads(value)
            except (json.JSONDecodeError, TypeError):
                # Handle boolean strings
                if isinstance(value, (str, bytes)):
                    value_str = value.decode() if isinstance(value, bytes) else value
                    if value_str.lower() == "true":
                        return True
                    elif value_str.lower() == "false":
                        return False

                return value

        except Exception as e:
            print(f"Redis get error: {e}")
            return None

    async def set(self, key: str, value: Any, ttl: int | None = None) -> bool:
        """Set value in Redis with optional TTL."""
        if not self.enabled:
            return False

        try:
            # Handle None values - Redis doesn't accept None
            if value is None:
                return False

            # Serialize complex objects and booleans
            if isinstance(value, (dict, list)):
                value = json.dumps(value, cls=DateTimeEncoder)
            elif isinstance(value, bool):
                # Convert boolean to string for Redis storage
                value = str(value).lower()

            if ttl:
                await self.client.setex(key, ttl, value)
            else:
                await self.client.set(key, value)

            return True

        except Exception as e:
            print(f"Redis set error: {e}")
            return False

    async def delete(self, key: str) -> bool:
        """Delete key from Redis."""
        if not self.enabled:
            return False

        try:
            await self.client.delete(key)

            return True
        except Exception as e:
            print(f"Redis delete error: {e}")
            return False

    async def delete_pattern(self, pattern: str) -> int:
        """Delete all keys matching pattern."""
        if not self.enabled:
            return 0

        try:
            keys = []
            async for key in self.client.scan_iter(match=pattern):
                keys.append(key)

            if keys:
                await self.client.delete(*keys)

            return len(keys)

        except Exception as e:
            print(f"Redis delete pattern error: {e}")
            return 0

    # =========================================================================
    # Hash Operations with Per-Field TTL (Redis 8+)
    # =========================================================================

    async def hsetex(self, key: str, field: str, value: Any, ttl: int) -> bool:
        """Set a hash field with expiration on the hash key.

        Uses a pipeline of HSET + EXPIRE for atomicity. Note: the TTL
        applies to the entire hash key, not per-field. If you need true
        per-field expiration, upgrade to redis-py >= 6.0 with Redis 8
        and use native HSETEX.

        Args:
            key: Hash key
            field: Field name within the hash
            value: Value to store (will be JSON-serialized)
            ttl: Time-to-live in seconds for the hash key
        """
        if not self.enabled:
            return False

        try:
            serialized = json.dumps(value, cls=DateTimeEncoder)
            pipe = self.client.pipeline()
            pipe.hset(key, field, serialized)
            pipe.expire(key, ttl)
            await pipe.execute()
            return True
        except Exception as e:
            print(f"Redis hsetex error: {e}")
            return False

    async def hgetex(self, key: str, field: str) -> Any | None:
        """Get a hash field value, JSON-deserialized.

        Args:
            key: Hash key
            field: Field name within the hash

        Returns:
            Deserialized value, or None if the field doesn't exist
        """
        if not self.enabled:
            return None

        try:
            raw = await self.client.hget(key, field)
            if raw is None:
                return None
            return json.loads(raw)
        except Exception as e:
            print(f"Redis hgetex error: {e}")
            return None

    async def hsetex_many(self, key: str, mapping: dict[str, Any], ttl: int) -> bool:
        """Set multiple hash fields with the same TTL using a pipeline.

        For multiple fields on the same hash, this batches individual HSETEX
        calls into a single pipeline round-trip.

        Args:
            key: Hash key
            mapping: Dict of field_name -> value (values will be JSON-serialized)
            ttl: Time-to-live in seconds for each field
        """
        if not self.enabled or not mapping:
            return False

        try:
            pipe = self.client.pipeline()
            for field, value in mapping.items():
                serialized = json.dumps(value, cls=DateTimeEncoder)
                pipe.hset(key, field, serialized)
            pipe.expire(key, ttl)
            await pipe.execute()
            return True
        except Exception as e:
            print(f"Redis hsetex_many error: {e}")
            return False

    async def hdel(self, key: str, *fields: str) -> bool:
        """Delete one or more fields from a hash.

        Args:
            key: Hash key
            fields: Field names to delete
        """
        if not self.enabled or not fields:
            return False

        try:
            await self.client.hdel(key, *fields)
            return True
        except Exception as e:
            print(f"Redis hdel error: {e}")
            return False

    # =========================================================================
    # Snipes Cache
    # =========================================================================

    # Retention per snipe type (in seconds)
    SNIPE_TTL = {
        "deleted": 7200,  # 2 hours
        "edited": 7200,  # 2 hours
        "reaction": 300,  # 5 minutes
    }

    async def add_snipe(self, guild_id: str, channel_id: str, snipe_type: str, data: dict) -> bool:
        """Add a snipe to Redis list."""
        if not self.enabled:
            return False

        try:
            key = f"snipe:{snipe_type}:{guild_id}:{channel_id}"

            # Add to front of list
            await self.client.lpush(key, json.dumps(data))

            # Trim to max 50 entries
            await self.client.ltrim(key, 0, 49)

            # Set expiration based on snipe type
            await self.client.expire(key, self.SNIPE_TTL.get(snipe_type, 3600))

            return True

        except Exception as e:
            print(f"Redis snipe add error: {e}")
            return False

    async def get_snipe(self, guild_id: str, channel_id: str, snipe_type: str, index: int = 0) -> dict | None:
        """Get a snipe from Redis list."""
        if not self.enabled:
            return None

        try:
            key = f"snipe:{snipe_type}:{guild_id}:{channel_id}"

            value = await self.client.lindex(key, index)
            if value:
                return json.loads(value)

            return None

        except Exception as e:
            print(f"Redis snipe get error: {e}")
            return None

    async def get_snipe_count(self, guild_id: str, channel_id: str, snipe_type: str) -> int:
        """Get count of snipes."""
        if not self.enabled:
            return 0

        try:
            key = f"snipe:{snipe_type}:{guild_id}:{channel_id}"
            return await self.client.llen(key)
        except Exception as e:
            print(f"Redis snipe count error: {e}")
            return 0

    async def clear_snipes(self, guild_id: str, channel_id: str):
        """Clear all snipes for a channel."""
        if not self.enabled:
            return

        try:
            pattern = f"snipe:*:{guild_id}:{channel_id}"
            await self.delete_pattern(pattern)
        except Exception as e:
            print(f"Redis snipe clear error: {e}")

    # =========================================================================
    # Invalidation Helpers
    # =========================================================================

    async def invalidate_pattern(self, pattern: str | list[str]) -> int:
        """
        Invalidate cache keys matching pattern(s).

        Args:
            pattern: Single pattern string or list of patterns

        Returns:
            Number of keys deleted
        """
        if not self.enabled:
            return 0

        try:
            # Handle single pattern or list of patterns
            patterns = [pattern] if isinstance(pattern, str) else pattern

            total = 0
            for p in patterns:
                deleted = await self.delete_pattern(p)
                total += deleted

            return total

        except Exception as e:
            print(f"Redis pattern invalidation error: {e}")
            return 0

    async def invalidate_guild(self, guild_id: str):
        """Invalidate all cache entries for a guild."""
        if not self.enabled:
            return 0

        patterns = [
            f"guild:{guild_id}:*",
            f"leaderboard:*{guild_id}*",
            f"prefix:{guild_id}",
            f"color:{guild_id}",
            f"stats:*:{guild_id}:*",
            f"stats:daily:*:{guild_id}",
        ]

        return await self.invalidate_pattern(patterns)

    # =========================================================================
    # Stats & Health
    # =========================================================================

    async def get_stats(self) -> dict[str, Any]:
        """Get Redis statistics."""
        if not self.enabled:
            return {"enabled": False}

        try:
            info = await self.client.info("stats")
            memory = await self.client.info("memory")

            return {
                "enabled": True,
                "connected": True,
                "total_keys": await self.client.dbsize(),
                "used_memory_human": memory.get("used_memory_human"),
                "total_commands_processed": info.get("total_commands_processed"),
                "keyspace_hits": info.get("keyspace_hits", 0),
                "keyspace_misses": info.get("keyspace_misses", 0),
            }
        except Exception as e:
            return {"enabled": True, "connected": False, "error": str(e)}

    # Redis Warming Methods

    async def start_warming(self, bot):
        """
        Start Redis warming background task.

        Args:
            bot: Bot instance with database connections
        """
        if not self.enabled:
            return

        self.bot = bot
        self.warming_task = asyncio.create_task(self._warming_loop())
        print("✓ Redis warming started")

    async def stop_warming(self):
        """Stop Redis warming background task."""
        if hasattr(self, "warming_task") and self.warming_task:
            self.warming_task.cancel()
            try:
                await self.warming_task
            except asyncio.CancelledError:
                pass
        print("✓ Redis warming stopped")

    async def _warming_loop(self):
        """
        Background loop for periodic Redis warming with retry logic.

        Implements retry logic:
        - Normal interval: 300 seconds (5 minutes)
        - Retry interval: 60 seconds (1 minute)
        """
        refresh_interval = 300  # 5 minutes
        retry_interval = 60  # 1 minute on failure

        # Initial warming on startup (with logs)
        print("Starting Redis warming...")
        success = await self.warm_leaderboards()
        if success:
            print("✓ Redis warming completed")

        # Periodic refresh with retry logic (silent)
        while True:
            try:
                # Wait for refresh interval or retry interval based on last result
                wait_time = refresh_interval if success else retry_interval
                await asyncio.sleep(wait_time)

                success = await self.warm_leaderboards()

            except asyncio.CancelledError:
                break
            except Exception as e:
                print(f"Redis warming loop error: {e}")
                success = False
                await asyncio.sleep(retry_interval)

    async def warm_leaderboards(self) -> bool:
        """
        Pre-cache all leaderboards for active guilds.

        This method orchestrates warming of all leaderboard types:
        - XP leaderboards (per guild)
        - Gambling leaderboard (global)
        - Voice leaderboards (per guild)

        Returns:
            True if warming succeeded, False if it failed
        """
        if not self.enabled:
            return False

        try:
            # Warm gambling leaderboard (global)
            await self.warm_gambling_leaderboard()

            # Warm per-guild leaderboards
            await self.warm_xp_leaderboards()
            await self.warm_voice_leaderboards()
            await self.warm_invite_leaderboards()

            return True

        except Exception as e:
            print(f"✗ Redis warming failed: {e}")
            return False

    async def warm_gambling_leaderboard(self):
        """
        Pre-cache gambling leaderboard (top 100 users).

        Caches the global gambling leaderboard sorted by total coins (wallet + bank).
        """
        try:
            if not hasattr(self, "bot") or not self.bot.pg:
                return

            # Get top 100 gambling users
            rows = await self.bot.pg.fetch(
                """SELECT user_id::text, (wallet + bank) as total
                   FROM user_gambling_economy
                   WHERE (wallet + bank) > 0
                   ORDER BY (wallet + bank) DESC
                   LIMIT 100"""
            )

            if rows:
                leaderboard_data = [{"user_id": str(row["user_id"]), "total": row["total"]} for row in rows]
                success = await self.set_gambling_leaderboard(leaderboard_data, ttl=300)
                if success:
                    print(f"  ✓ Warmed gambling leaderboard ({len(leaderboard_data)} users)")

        except Exception as e:
            print(f"  ✗ Gambling leaderboard warming failed: {e}")

    async def warm_xp_leaderboards(self):
        """
        Pre-cache XP leaderboards for all active guilds (top 250 per guild).

        Caches XP leaderboards for guilds that have leveling data.
        """
        try:
            if not hasattr(self, "bot") or not self.bot.pg:
                return

            # Get all guilds with leveling data
            guilds = await self.bot.pg.fetch(
                """SELECT DISTINCT guild_id 
                   FROM user_level_data 
                   WHERE xp > 0
                   LIMIT 100"""
            )

            warmed_count = 0
            for guild in guilds:
                guild_id = str(guild["guild_id"])

                # Get top 250 users for this guild
                rows = await self.bot.pg.fetch(
                    """SELECT user_id::text, xp
                       FROM user_level_data
                       WHERE guild_id = $1 AND xp > 0
                       ORDER BY xp DESC
                       LIMIT 250""",
                    int(guild_id),
                )

                if rows:
                    leaderboard_data = [{"user_id": str(row["user_id"]), "xp": row["xp"]} for row in rows]
                    success = await self.set_leaderboard(guild_id, leaderboard_data, ttl=300)
                    if success:
                        warmed_count += 1

            if warmed_count > 0:
                print(f"  ✓ Warmed {warmed_count} XP leaderboards")

        except Exception as e:
            print(f"  ✗ XP leaderboard warming failed: {e}")

    async def warm_voice_leaderboards(self):
        """
        Pre-cache voice leaderboards for all active guilds (top 250 per guild).

        Caches voice time leaderboards for guilds that have voice activity data.
        """
        try:
            if not hasattr(self, "bot") or not self.bot.pg:
                return

            # Get all guilds with voice activity
            guilds = await self.bot.pg.fetch(
                """SELECT DISTINCT guild_id 
                   FROM user_voice_time 
                   WHERE total_time > 0
                   LIMIT 100"""
            )

            warmed_count = 0
            for guild in guilds:
                guild_id = str(guild["guild_id"])

                # Get top 250 users for this guild
                rows = await self.bot.pg.fetch(
                    """SELECT user_id::text, total_time
                       FROM user_voice_time
                       WHERE guild_id = $1 AND total_time > 0
                       ORDER BY total_time DESC
                       LIMIT 250""",
                    int(guild_id),
                )

                if rows:
                    leaderboard_data = [
                        {"user_id": str(row["user_id"]), "total_time": row["total_time"]} for row in rows
                    ]
                    # Store as voice leaderboard
                    key = f"leaderboard:voice:{guild_id}"
                    await self.set(key, leaderboard_data, ttl=300)
                    warmed_count += 1

            if warmed_count > 0:
                print(f"  ✓ Warmed {warmed_count} voice leaderboards")

        except Exception as e:
            print(f"  ✗ Voice leaderboard warming failed: {e}")

    async def warm_invite_leaderboards(self):
        """
        Pre-cache invite leaderboards for all active guilds (top 250 per guild).

        Caches invite leaderboards for guilds that have invite data.
        """
        try:
            if not hasattr(self, "bot") or not self.bot.pg:
                return

            # Get all guilds with invite data
            guilds = await self.bot.pg.fetch(
                """SELECT DISTINCT guild_id 
                   FROM member_invites 
                   LIMIT 100"""
            )

            warmed_count = 0
            for guild in guilds:
                guild_id = str(guild["guild_id"])

                rows = await self.bot.pg.fetch(
                    """SELECT inviter_id, COUNT(*) as invite_count
                       FROM member_invites
                       WHERE guild_id = $1
                       GROUP BY inviter_id
                       ORDER BY invite_count DESC
                       LIMIT 250""",
                    int(guild_id),
                )

                if rows:
                    leaderboard_data = [
                        {"user_id": str(row["inviter_id"]), "invite_count": row["invite_count"]} for row in rows
                    ]
                    key = f"leaderboard:invites:{guild_id}:250"
                    await self.set(key, leaderboard_data, ttl=300)
                    warmed_count += 1

            if warmed_count > 0:
                print(f"  ✓ Warmed {warmed_count} invite leaderboards")

        except Exception as e:
            print(f"  ✗ Invite leaderboard warming failed: {e}")

    # =========================================================================
    # Markov Corpus Cache Operations
    # =========================================================================

    async def push_markov_message(
        self,
        guild_id: int,
        message: str,
        max_items: int = 500,
        ttl: int = 86400 * 14,
    ) -> bool:
        """Push a cleaned message to the guild's Markov list in Redis."""
        if not self.enabled or not self.client:
            return False
        try:
            key = f"markov:messages:{guild_id}"
            pipe = self.client.pipeline()
            pipe.lpush(key, message)
            pipe.ltrim(key, 0, max_items - 1)
            pipe.expire(key, ttl)
            await pipe.execute()
            return True
        except Exception as e:
            print(f"Redis push_markov_message error: {e}")
            return False

    async def set_markov_messages(
        self,
        guild_id: int,
        messages: list[str],
        ttl: int = 86400 * 14,
    ) -> bool:
        """Replace the guild's Markov message list in Redis (used when warming/backfilling)."""
        if not self.enabled or not self.client or not messages:
            return False
        try:
            key = f"markov:messages:{guild_id}"
            pipe = self.client.pipeline()
            pipe.delete(key)
            pipe.rpush(key, *messages)
            pipe.expire(key, ttl)
            await pipe.execute()
            return True
        except Exception as e:
            print(f"Redis set_markov_messages error: {e}")
            return False

    async def get_markov_messages(self, guild_id: int, limit: int = 500) -> list[str]:
        """Fetch the cached list of cleaned messages for a guild."""
        if not self.enabled or not self.client:
            return []
        try:
            key = f"markov:messages:{guild_id}"
            items = await self.client.lrange(key, 0, limit - 1)
            return items or []
        except Exception as e:
            print(f"Redis get_markov_messages error: {e}")
            return []

    async def set_markov_config(self, guild_id: int, config: dict, ttl: int = 86400 * 7) -> bool:
        """Cache Markov chatter configuration in Redis."""
        return await self.set(f"markov:config:{guild_id}", config, ttl=ttl)

    async def get_markov_config(self, guild_id: int) -> dict | None:
        """Fetch cached Markov chatter configuration from Redis."""
        return await self.get(f"markov:config:{guild_id}")

    async def get_markov_filters(self, guild_id: int) -> list[str] | None:
        """Fetch cached Markov filter blacklist from Redis."""
        return await self.get(f"markov:filters:{guild_id}")
