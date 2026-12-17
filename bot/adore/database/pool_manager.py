import json
import logging

import asyncpg

log = logging.getLogger(__name__)


class ShardPoolManager:
    """Manages multiple asyncpg pools for shard-aware database routing."""

    def __init__(self, target, *, shard_count, min_size=4, max_size=15, fallback_min_size=5, fallback_max_size=25):
        self.target = target
        self.shard_count = shard_count
        self.min_size = min_size
        self.max_size = max_size
        self.fallback_min_size = fallback_min_size
        self.fallback_max_size = fallback_max_size
        self._pools: dict[int, asyncpg.Pool] = {}

    @property
    def fallback_pool(self) -> asyncpg.Pool:
        """Get the fallback database pool for queries not tied to a specific shard."""
        pool = self._pools.get(self.shard_count)  # uses shard_count as key for fallback
        if not pool:
            raise ReferenceError("Cannot access fallback pool before initialization")
        return pool

    @property
    def pool(self) -> asyncpg.Pool:
        """Alias for fallback_pool for backward compatibility."""
        return self.fallback_pool

    def calculate_shard_id(self, guild) -> int:
        """Calculate the shard ID for a given guild or guild ID."""
        if isinstance(guild, (int, str)):
            guild_id = int(guild)
        else:
            guild_id = getattr(guild, "id", None)
        if guild_id is None:
            raise ValueError(f"Invalid guild object or ID: {guild}")
        return (guild_id >> 22) % self.shard_count

    def get_pool(self, guild=None) -> asyncpg.Pool:
        """Get the appropriate database pool for a guild, or the fallback pool if not provided."""
        if guild is None:
            return self.fallback_pool
        shard_id = self.calculate_shard_id(guild)
        pool = self._pools.get(shard_id)
        if not pool:
            raise ReferenceError(f"Cannot access pool for shard_id '{shard_id}' before initialization")
        return pool

    @classmethod
    async def create_pool(cls, target, min_size=1, max_size=10, name=None) -> asyncpg.Pool:
        """Create a new asyncpg connection pool with automatic localhost fallback on resolution failures."""

        async def init(conn):
            for pg_type in ("json", "jsonb"):
                await conn.set_type_codec(
                    pg_type, schema="pg_catalog", encoder=json.dumps, decoder=json.loads, format="text"
                )
            await conn.execute("SET TIME ZONE 'UTC'")
            if name:
                await conn.execute(f"SET application_name = '{name}'")

        log.info(f"Creating database pool '{name}' (min: {min_size}, max: {max_size})")

        if isinstance(target, dict):
            kwargs = target.copy()
            host = kwargs.get("host", "localhost")
            try:
                return await asyncpg.create_pool(min_size=min_size, max_size=max_size, init=init, **kwargs)
            except (OSError, Exception) as exc:
                if host != "localhost":
                    log.warning(f"Database connection to '{host}' failed ({exc}). Retrying with host='localhost'...")
                    kwargs["host"] = "localhost"
                    return await asyncpg.create_pool(min_size=min_size, max_size=max_size, init=init, **kwargs)
                raise
        else:
            try:
                return await asyncpg.create_pool(dsn=target, min_size=min_size, max_size=max_size, init=init)
            except (OSError, Exception) as exc:
                if "postgres" in str(target):
                    log.warning(f"Database connection to DSN failed ({exc}). Retrying with host='localhost'...")
                    fallback_dsn = str(target).replace("@postgres:", "@localhost:").replace("@postgres/", "@localhost/")
                    return await asyncpg.create_pool(dsn=fallback_dsn, min_size=min_size, max_size=max_size, init=init)
                raise

    async def init_pool(self, shard_id) -> asyncpg.Pool:
        """Initialize and return the pool for a specific shard (or fallback)."""
        pool = self._pools.get(shard_id)
        if pool is None:
            if shard_id == self.shard_count:
                name = "bot_shard_fallback"
                min_size = self.fallback_min_size
                max_size = self.fallback_max_size
            else:
                name = f"bot_shard_{shard_id}"
                min_size = self.min_size
                max_size = self.max_size

            pool = await self.create_pool(self.target, min_size, max_size, name=name)
            self._pools[shard_id] = pool
        return pool

    async def close_all(self):
        """Close all initialized database pools."""
        log.info(f"Closing {len(self._pools)} database pools")
        for pool in self._pools.values():
            await pool.close()
        self._pools.clear()
