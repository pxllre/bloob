import logging
from collections import Counter
from datetime import UTC, datetime

import discord
from discord import app_commands
from discord.ext import commands, tasks

log = logging.getLogger("bloob.commandstats")


def _command_name(command: commands.Command | app_commands.Command | app_commands.ContextMenu) -> str:
    if isinstance(command, app_commands.ContextMenu):
        return f"{command.type.name.lower()}:{command.name}"
    return command.qualified_name


class CommandStatsTracker(commands.Cog):
    """Tracks successful command invocations with buffered Redis persistence."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.global_buffer: Counter = Counter()
        self.guild_buffer: dict[str, Counter] = {}
        # each use in a server, for the dashboard's command log: (guild, user, channel, command, slash, when)
        self.log_buffer: list[tuple[int, int, int | None, str, bool, datetime]] = []
        self.flushes = 0
        self.flush_command_buffer.start()

    def cog_unload(self):
        self.flush_command_buffer.cancel()

    async def flush_now(self):
        """Flush pending counts immediately (e.g. on shutdown)."""
        await self._flush_buffers()

    def _record(self, name: str, guild_id: str | None):
        self.global_buffer[name] += 1

        if guild_id:
            if guild_id not in self.guild_buffer:
                self.guild_buffer[guild_id] = Counter()
            self.guild_buffer[guild_id][name] += 1

    @staticmethod
    def _merge_counters(*counters: Counter) -> Counter:
        merged = Counter()
        for counter in counters:
            merged.update(counter)
        return merged

    async def get_stats(
        self,
        guild_id: str | None = None,
        include_pending: bool = True,
        limit: int | None = None,
    ) -> list[tuple[str, int]]:
        """Return sorted command usage, optionally including not-yet-flushed counts."""
        persisted: list[tuple[str, int]] = []
        if self.bot.redis:
            persisted = await self.bot.redis.get_command_stats(guild_id=guild_id)

        if guild_id:
            pending = self.guild_buffer.get(guild_id, Counter())
        else:
            pending = self.global_buffer

        if include_pending:
            merged = self._merge_counters(Counter(dict(persisted)), pending)
        else:
            merged = Counter(dict(persisted))

        stats = sorted(merged.items(), key=lambda item: item[1], reverse=True)
        if limit is not None:
            return stats[:limit]
        return stats

    @tasks.loop(seconds=60)
    async def flush_command_buffer(self):
        await self._flush_buffers()

    @flush_command_buffer.before_loop
    async def before_flush_command_buffer(self):
        await self.bot.wait_until_ready()

    async def _flush_log(self):
        """Write the buffered command uses to ``guild_command_log`` and, about once an hour, drop rows over 90 days old."""
        rows, self.log_buffer = self.log_buffer, []
        self.flushes += 1
        pg = getattr(self.bot, "pg", None)
        if not pg:
            return
        try:
            if rows:
                await pg.executemany(
                    "INSERT INTO guild_command_log (guild_id, user_id, channel_id, command, slash, used_at)"
                    " VALUES ($1, $2, $3, $4, $5, $6)",
                    rows,
                )
            if self.flushes % 60 == 1:
                await pg.execute("DELETE FROM guild_command_log WHERE used_at < NOW() - INTERVAL '90 days'")
        except Exception as exc:
            log.error("[CMD_LOG_FLUSH] Failed to write the command log: %s", exc)

    async def _flush_buffers(self):
        await self._flush_log()
        if not self.global_buffer and not self.guild_buffer:
            return

        global_snapshot = dict(self.global_buffer)
        guild_snapshot = {guild_id: dict(counter) for guild_id, counter in self.guild_buffer.items()}
        self.global_buffer.clear()
        self.guild_buffer.clear()

        if not self.bot.redis:
            return

        try:
            await self.bot.redis.increment_command_stats(global_snapshot, guild_snapshot)
        except Exception as exc:
            log.error("[CMD_STATS_FLUSH] Failed to flush command buffer: %s", exc)
            self.global_buffer.update(global_snapshot)
            for guild_id, counts in guild_snapshot.items():
                if guild_id not in self.guild_buffer:
                    self.guild_buffer[guild_id] = Counter()
                self.guild_buffer[guild_id].update(counts)

    @commands.Cog.listener()
    async def on_command_completion(self, ctx: commands.Context):
        if not ctx.valid or ctx.author.bot or not ctx.command:
            return
        guild_id = str(ctx.guild.id) if ctx.guild else None
        self._record(ctx.command.qualified_name, guild_id)
        if ctx.guild:
            channel = ctx.channel.id if ctx.channel else None
            slash = ctx.interaction is not None
            self.log_buffer.append(
                (ctx.guild.id, ctx.author.id, channel, ctx.command.qualified_name, slash, datetime.now(UTC))
            )

    @commands.Cog.listener()
    async def on_app_command_completion(
        self,
        interaction: discord.Interaction,
        command: app_commands.Command | app_commands.ContextMenu,
    ):
        if interaction.user.bot:
            return
        guild_id = str(interaction.guild_id) if interaction.guild_id else None
        self._record(_command_name(command), guild_id)
        # hybrid commands already reached on_command_completion, so only pure slash commands and menus are logged here
        if interaction.guild_id and not isinstance(command, commands.hybrid.HybridAppCommand):
            self.log_buffer.append(
                (
                    interaction.guild_id,
                    interaction.user.id,
                    interaction.channel_id,
                    _command_name(command),
                    True,
                    datetime.now(UTC),
                )
            )


async def setup(bot: commands.Bot):
    await bot.add_cog(CommandStatsTracker(bot))
