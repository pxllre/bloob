import json
import os
from pathlib import Path

import asyncpg

from .pool_manager import ShardPoolManager


class PostgresDB:
    """PostgreSQL database connection using asyncpg connection pool."""

    def __init__(self, config=None):
        self._single_pool: asyncpg.Pool | None = None
        self.pool_manager: ShardPoolManager | None = None
        self.config = config  # Store config for later use

    @property
    def pool(self) -> asyncpg.Pool | None:
        if self.pool_manager:
            return self.pool_manager.fallback_pool
        return self._single_pool

    def get_pool(self, guild_id=None) -> asyncpg.Pool:
        """Get the appropriate connection pool for the given guild."""
        if self.pool_manager:
            return self.pool_manager.get_pool(guild_id)
        if not self.pool:
            raise ReferenceError("Database pool not initialized.")
        return self.pool

    async def connect(self, host=None, port=None, database=None, user=None, password=None, ssl=None, shard_count=None):
        """Create connection pool. Uses passed params, then config, then environment variables."""
        cfg = self.config or {}

        resolved_host = (host or cfg.get("postgres_host") or os.getenv("POSTGRES_HOST") or "localhost").strip()
        if not resolved_host:
            resolved_host = "localhost"

        try:
            resolved_port = int(port or cfg.get("postgres_port") or os.getenv("POSTGRES_PORT") or 5432)
        except (ValueError, TypeError):
            resolved_port = 5432

        resolved_db = (database or cfg.get("postgres_db") or os.getenv("POSTGRES_DB") or "adore").strip() or "adore"
        resolved_user = (user or cfg.get("postgres_user") or os.getenv("POSTGRES_USER") or "adore").strip() or "adore"
        resolved_password = (
            password
            if password is not None
            else (
                cfg.get("postgres_password")
                if cfg.get("postgres_password") is not None
                else os.getenv("POSTGRES_PASSWORD", "")
            )
        )
        resolved_ssl = ssl or cfg.get("postgres_ssl") or os.getenv("POSTGRES_SSL") or "disable"

        ssl_val = False if resolved_ssl in ("disable", "false", "0", False, None) else resolved_ssl

        conn_params = {
            "host": resolved_host,
            "port": resolved_port,
            "database": resolved_db,
            "user": resolved_user,
            "password": resolved_password,
            "ssl": ssl_val,
        }

        if shard_count:
            self.pool_manager = ShardPoolManager(conn_params, shard_count=shard_count)
            # Initialize all shard pools and the fallback pool
            for i in range(shard_count + 1):
                await self.pool_manager.init_pool(i)
        else:

            async def init_connection(conn):
                """Initialize each connection with JSON codec."""
                await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
                await conn.set_type_codec("json", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")

            try:
                self._single_pool = await asyncpg.create_pool(
                    min_size=5,
                    max_size=20,
                    max_inactive_connection_lifetime=300,
                    command_timeout=30,
                    init=init_connection,
                    **conn_params,
                )
            except (OSError, Exception):
                if conn_params["host"] != "localhost":
                    conn_params["host"] = "localhost"
                    self._single_pool = await asyncpg.create_pool(
                        min_size=5,
                        max_size=20,
                        max_inactive_connection_lifetime=300,
                        command_timeout=30,
                        init=init_connection,
                        **conn_params,
                    )
                else:
                    raise
        # Initialize schema
        await self.init_schema()

    @staticmethod
    def _split_statements(sql: str) -> list:
        """Split a SQL script into statements, ignoring semicolons in literals."""
        statements = []
        current = []
        in_string = False
        in_line_comment = False
        i = 0
        while i < len(sql):
            char = sql[i]
            if in_line_comment:
                if char == "\n":
                    in_line_comment = False
                    current.append(char)
                i += 1
                continue
            if not in_string and sql[i : i + 2] == "--":
                in_line_comment = True
                i += 2
                continue
            if char == "'":
                in_string = not in_string
            if char == ";" and not in_string:
                statements.append("".join(current))
                current = []
                i += 1
                continue
            current.append(char)
            i += 1
        statements.append("".join(current))
        return [s.strip() for s in statements if s.strip()]

    async def init_schema(self):
        """Initialize the database schema from scheme.sql and indexes.sql.

        scheme.sql is fatal: without its tables and columns nothing works.
        indexes.sql is applied statement by statement and only warns on
        failure, since a single unusable index must never stop the bot booting.
        """
        schema_dir = Path(__file__).parent

        async with self.pool.acquire() as conn:
            # Run scheme.sql
            schema_file = schema_dir / "scheme.sql"
            if schema_file.exists():
                schema_sql = schema_file.read_text()
                await conn.execute(schema_sql)

            # Run indexes.sql
            indexes_file = schema_dir / "indexes.sql"
            if indexes_file.exists():
                failed = 0
                for statement in self._split_statements(indexes_file.read_text()):
                    try:
                        await conn.execute(statement)
                    except Exception as exc:
                        failed += 1
                        first_line = statement.splitlines()[0][:100]
                        print(f"  ! Skipped index ({exc}): {first_line}")
                if failed:
                    print(f"  ! {failed} index statement(s) skipped; see warnings above")

    async def close(self):
        """Close the connection pool(s)."""
        if self.pool_manager:
            await self.pool_manager.close_all()
        elif self._single_pool:
            await self._single_pool.close()

    async def execute(self, query: str, *args, guild_id=None):
        """Execute a query without returning results."""
        async with self.get_pool(guild_id).acquire() as conn:
            return await conn.execute(query, *args)

    async def fetch(self, query: str, *args, guild_id=None):
        """Execute a query and return all results."""
        async with self.get_pool(guild_id).acquire() as conn:
            return await conn.fetch(query, *args)

    async def fetchrow(self, query: str, *args, guild_id=None):
        """Execute a query and return a single row."""
        async with self.get_pool(guild_id).acquire() as conn:
            return await conn.fetchrow(query, *args)

    async def fetchval(self, query: str, *args, guild_id=None):
        """Execute a query and return a single value."""
        async with self.get_pool(guild_id).acquire() as conn:
            return await conn.fetchval(query, *args)

    async def executemany(self, query: str, args_list, guild_id=None):
        """Execute a query with multiple sets of arguments."""
        async with self.get_pool(guild_id).acquire() as conn:
            return await conn.executemany(query, args_list)
