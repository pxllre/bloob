"""Non-blocking command / guild activity logging to terminal + rotating file."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path

from discord.ext import commands

log = logging.getLogger("bloob.usage")

LOG_DIR = Path(__file__).resolve().parent.parent / "logs"
LOG_FILE = LOG_DIR / "usage.log"


class UsageLogger(commands.Cog):
    """Fire-and-forget usage logs - never await disk I/O on the command path."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._queue: asyncio.Queue[str] = asyncio.Queue(maxsize=5000)
        self._writer_task: asyncio.Task | None = None
        self._file_ok = False
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            with open(LOG_FILE, "a", encoding="utf-8"):
                pass
            self._file_ok = True
        except OSError:
            # Host-mounted logs dir often root-owned in Docker - stdout still works.
            self._file_ok = False

    async def cog_load(self):
        self._writer_task = asyncio.create_task(self._writer_loop(), name="usage-log-writer")

    async def cog_unload(self):
        if self._writer_task:
            self._writer_task.cancel()
            try:
                await self._writer_task
            except asyncio.CancelledError:
                pass

    async def _writer_loop(self):
        while True:
            line = await self._queue.get()
            batch = [line]
            # Drain a small batch to cut syscall count
            while len(batch) < 50:
                try:
                    batch.append(self._queue.get_nowait())
                except asyncio.QueueEmpty:
                    break
            payload = "".join(batch)
            if not self._file_ok:
                continue
            try:
                await asyncio.to_thread(self._append_file, payload)
            except Exception as exc:
                self._file_ok = False
                log.debug("usage log write failed: %s", exc)

    @staticmethod
    def _append_file(payload: str) -> None:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(payload)

    def _enqueue(self, line: str) -> None:
        # Print immediately (sync, cheap) then queue for disk
        print(line.rstrip(), flush=True)
        try:
            self._queue.put_nowait(line if line.endswith("\n") else line + "\n")
        except asyncio.QueueFull:
            pass  # drop rather than block the bot

    @staticmethod
    def _ts() -> str:
        return datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")

    @commands.Cog.listener()
    async def on_command_completion(self, ctx: commands.Context):
        if not ctx.command:
            return
        guild = ctx.guild.name if ctx.guild else "DM"
        guild_id = ctx.guild.id if ctx.guild else 0
        cmd = ctx.command.qualified_name
        self._enqueue(f"{self._ts()} [Invoke] {ctx.author} ({ctx.author.id}) invoked '{cmd}' in {guild} ({guild_id})\n")

    @commands.Cog.listener()
    async def on_guild_join(self, guild):
        owner = guild.owner
        owner_str = f"{owner} ({owner.id})" if owner else "unknown"
        self._enqueue(
            f"{self._ts()} [GuildJoin] {guild.name} ({guild.id}) owner={owner_str} members={guild.member_count}\n"
        )

    @commands.Cog.listener()
    async def on_guild_remove(self, guild):
        self._enqueue(f"{self._ts()} [GuildLeave] {guild.name} ({guild.id}) members={guild.member_count}\n")


async def setup(bot: commands.Bot):
    await bot.add_cog(UsageLogger(bot))
