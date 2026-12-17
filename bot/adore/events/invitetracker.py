"""Track Discord invites to determine who invited each member.

Discord does not expose the invite used on join, so we cache invite use counts
and compare before/after each join (Invite Manager pattern).
"""

from __future__ import annotations

import asyncio
import logging

import discord
from discord.ext import commands

log = logging.getLogger("bloob.invitetracker")


class InviteTracker(commands.Cog):
    """Caches guild invites and attributes joins to invite codes / vanity."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.invite_cache: dict[int, dict[str, int]] = {}
        self.inviter_cache: dict[int, dict[str, int]] = {}
        self.vanity_cache: dict[int, int | None] = {}
        self._locks: dict[int, asyncio.Lock] = {}

    def _lock(self, guild_id: int) -> asyncio.Lock:
        lock = self._locks.get(guild_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[guild_id] = lock
        return lock

    async def _fetch_invites(self, guild: discord.Guild) -> tuple[dict[str, int], dict[str, int]] | None:
        """Return ({code: uses}, {code: inviter_id}) or None if forbidden."""
        try:
            invites = await guild.invites()
        except discord.Forbidden:
            return None
        except (discord.HTTPException, TimeoutError) as e:
            log.warning("[INVITE] failed to fetch invites for %s: %s", guild.id, e)
            return None
        except asyncio.CancelledError:
            log.warning("[INVITE] invite fetch cancelled for guild %s", guild.id)
            return None

        uses: dict[str, int] = {}
        inviters: dict[str, int] = {}
        # guild_invites points at guilds; a server joined while the bot was offline may have no row yet
        await self.bot.guildsdb.ensure(str(guild.id))
        for invite in invites:
            uses[invite.code] = invite.uses or 0
            if invite.inviter:
                inviters[invite.code] = invite.inviter.id
                try:
                    await self.bot.pg.execute(
                        """INSERT INTO guild_invites (guild_id, invite_code, inviter_id, uses, updated_at)
                           VALUES ($1, $2, $3, $4, NOW())
                           ON CONFLICT (guild_id, invite_code)
                           DO UPDATE SET uses = $4, inviter_id = $3, updated_at = NOW()""",
                        guild.id,
                        invite.code,
                        invite.inviter.id,
                        invite.uses or 0,
                    )
                except Exception:
                    log.exception("_fetch_invites failed")
        return uses, inviters

    async def _fetch_vanity_uses(self, guild: discord.Guild) -> int | None:
        if not guild.vanity_url_code:
            return None
        try:
            vanity = await guild.vanity_invite()
            return vanity.uses if vanity else 0
        except (discord.Forbidden, discord.HTTPException):
            return self.vanity_cache.get(guild.id)

    async def cache_guild_invites(self, guild: discord.Guild) -> None:
        if getattr(self.bot, "is_shutting_down", False):
            return
        fetched = await self._fetch_invites(guild)
        if fetched is not None:
            uses, inviters = fetched
            self.invite_cache[guild.id] = uses
            self.inviter_cache[guild.id] = inviters
        self.vanity_cache[guild.id] = await self._fetch_vanity_uses(guild)

    async def cache_all_invites(self) -> None:
        failed = 0
        for guild in self.bot.guilds:
            try:
                await self.cache_guild_invites(guild)
            except (TimeoutError, asyncio.CancelledError) as e:
                failed += 1
                log.warning("[INVITE] timeout caching invites for %s (%s): %s", guild.name, guild.id, e)
            except Exception as e:
                failed += 1
                log.warning("[INVITE] error caching invites for %s (%s): %s", guild.name, guild.id, e)
            await asyncio.sleep(0.25)  # ease API pressure at startup
        if failed:
            log.info("[INVITE] finished caching invites (%d guilds failed)", failed)

    @commands.Cog.listener()
    async def on_ready(self):
        await self.cache_all_invites()

    @commands.Cog.listener()
    async def on_guild_join(self, guild: discord.Guild):
        await self.cache_guild_invites(guild)

    @commands.Cog.listener()
    async def on_guild_remove(self, guild: discord.Guild):
        self.invite_cache.pop(guild.id, None)
        self.inviter_cache.pop(guild.id, None)
        self.vanity_cache.pop(guild.id, None)
        self._locks.pop(guild.id, None)

    async def _inviter_from_db(self, guild_id: int, code: str) -> int | None:
        try:
            row = await self.bot.pg.fetchrow(
                "SELECT inviter_id FROM guild_invites WHERE guild_id = $1 AND invite_code = $2",
                guild_id,
                code,
            )
            return int(row["inviter_id"]) if row else None
        except Exception:
            return None

    async def _resolve_used_invite(
        self,
        guild: discord.Guild,
        before: dict[str, int],
        after: dict[str, int],
        inviters: dict[str, int],
    ) -> tuple[str | None, int | None, str]:
        """Return (invite_code, inviter_id, kind) where kind is invite|vanity|unknown."""
        candidates: list[tuple[str, int]] = []
        for code, uses in after.items():
            prev = before.get(code, 0)
            if uses > prev:
                candidates.append((code, uses - prev))

        if candidates:
            code, _ = max(candidates, key=lambda item: item[1])
            inviter_id = inviters.get(code) or await self._inviter_from_db(guild.id, code)
            return code, inviter_id, "invite"

        for code in before:
            if code not in after:
                inviter_id = self.inviter_cache.get(guild.id, {}).get(code) or await self._inviter_from_db(
                    guild.id, code
                )
                return code, inviter_id, "invite"

        if guild.vanity_url_code:
            before_vanity = self.vanity_cache.get(guild.id)
            after_vanity = await self._fetch_vanity_uses(guild)
            if after_vanity is not None:
                self.vanity_cache[guild.id] = after_vanity
                if before_vanity is None or after_vanity > before_vanity:
                    return guild.vanity_url_code, 1, "vanity"

        return None, None, "unknown"

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        guild = member.guild

        if member.bot:
            try:
                await self.bot.usersdb.track_invite(str(guild.id), str(member.id), "0", "bot")
            except Exception as e:
                log.error("[INVITE] error tracking bot invite: %s", e)
            return

        async with self._lock(guild.id):
            try:
                before = self.invite_cache.get(guild.id)
                fetched = await self._fetch_invites(guild)
                if fetched is None:
                    log.debug("[INVITE] no invite permission in guild %s", guild.id)
                    return

                after, inviters = fetched
                if before is None:
                    self.invite_cache[guild.id] = after
                    self.inviter_cache[guild.id] = inviters
                    self.vanity_cache[guild.id] = await self._fetch_vanity_uses(guild)
                    log.debug("[INVITE] cold cache for guild %s; skip join attribution", guild.id)
                    return

                code, inviter_id, kind = await self._resolve_used_invite(guild, before, after, inviters)
                self.invite_cache[guild.id] = after
                self.inviter_cache[guild.id] = inviters

                if kind == "invite" and inviter_id:
                    await self.bot.usersdb.track_invite(
                        str(guild.id), str(member.id), str(inviter_id), code or "unknown"
                    )
                elif kind == "vanity":
                    await self.bot.usersdb.track_invite(str(guild.id), str(member.id), "1", code or "vanity")
                else:
                    log.debug(
                        "[INVITE] could not attribute join for %s in %s",
                        member.id,
                        guild.id,
                    )
            except Exception as e:
                log.error("[INVITE] error processing member join: %s", e)

    @commands.Cog.listener()
    async def on_invite_create(self, invite: discord.Invite):
        if not invite.guild:
            return
        guild_id = invite.guild.id
        self.invite_cache.setdefault(guild_id, {})[invite.code] = invite.uses or 0
        if invite.inviter:
            self.inviter_cache.setdefault(guild_id, {})[invite.code] = invite.inviter.id
            try:
                await self.bot.pg.execute(
                    """INSERT INTO guild_invites (guild_id, invite_code, inviter_id, uses, updated_at)
                       VALUES ($1, $2, $3, $4, NOW())
                       ON CONFLICT (guild_id, invite_code)
                       DO UPDATE SET uses = $4, inviter_id = $3, updated_at = NOW()""",
                    guild_id,
                    invite.code,
                    invite.inviter.id,
                    invite.uses or 0,
                )
            except Exception:
                log.exception("on_invite_create failed")

    @commands.Cog.listener()
    async def on_invite_delete(self, invite: discord.Invite):
        if not invite.guild:
            return
        guild_id = invite.guild.id
        if guild_id in self.invite_cache:
            self.invite_cache[guild_id].pop(invite.code, None)
        if guild_id in self.inviter_cache:
            self.inviter_cache[guild_id].pop(invite.code, None)
        try:
            await self.bot.pg.execute(
                "DELETE FROM guild_invites WHERE guild_id = $1 AND invite_code = $2",
                guild_id,
                invite.code,
            )
        except Exception:
            log.exception("on_invite_delete failed")

    @commands.Cog.listener()
    async def on_guild_update(self, before: discord.Guild, after: discord.Guild):
        if before.vanity_url_code != after.vanity_url_code:
            self.vanity_cache[after.id] = await self._fetch_vanity_uses(after)


async def setup(bot: commands.Bot):
    await bot.add_cog(InviteTracker(bot))
