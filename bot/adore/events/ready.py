import asyncio
import time
from typing import Any

import discord
from discord.ext import commands
from utils.constants import DEV_GUILD_ID
from utils.startup import StartupLogger

ENTRY_POINT_TYPE = 4
ENTRY_POINT_FIELDS = ("name", "type", "handler", "integration_types", "contexts", "description")


def build_global_sync_payload(
    tree_payload: list[dict[str, Any]],
    existing: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Keep Discord's Activity Entry Point command (type 4) when replacing global commands."""
    payload = list(tree_payload)
    if any(cmd.get("type") == ENTRY_POINT_TYPE for cmd in payload):
        return payload
    for cmd in existing:
        if cmd.get("type") == ENTRY_POINT_TYPE:
            payload.append({k: cmd[k] for k in ENTRY_POINT_FIELDS if k in cmd and cmd[k] is not None})
    return payload


async def sync_global(bot: commands.Bot) -> list[dict[str, Any]]:
    """Sync global app commands while keeping any Activity Entry Point command Discord created."""
    app_id = bot.application_id
    if app_id is None:
        raise discord.app_commands.MissingApplicationID

    tree = bot.tree
    tree_commands = tree._get_all_commands(guild=None)
    if tree.translator:
        tree_payload = [await command.get_translated_payload(tree, tree.translator) for command in tree_commands]
    else:
        tree_payload = [command.to_dict(tree) for command in tree_commands]

    existing = await bot.http.get_global_commands(app_id)
    payload = build_global_sync_payload(tree_payload, existing)

    try:
        return await bot.http.bulk_upsert_global_commands(app_id, payload=payload)
    except discord.HTTPException as e:
        if e.status == 400 and e.code == 50035:
            raise discord.app_commands.CommandSyncFailure(e, tree_commands) from None
        raise


class OnReady(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.synced = False
        self.ready_time = None

    @commands.Cog.listener()
    async def on_ready(self):
        if not self.ready_time:
            self.ready_time = time.time()

        log = StartupLogger()

        # Only sync once
        if not self.synced:
            t = time.time()
            try:
                # Clear guild-specific commands (preserve developer guild)
                for guild in self.bot.guilds[:10]:
                    if guild.id == DEV_GUILD_ID:
                        continue
                    try:
                        self.bot.tree.clear_commands(guild=guild)
                        await self.bot.tree.sync(guild=guild)
                        await asyncio.sleep(0.1)
                    except (discord.HTTPException, TimeoutError) as e:
                        if isinstance(e, discord.HTTPException) and e.status == 429:
                            break
                        # Log and skip this guild - don't crash the whole sync
                        log.warn(f"Guild sync failed for {guild.id}: {e}")

                # Sync global commands (preserving Discord's Activity Entry Point command)
                synced = await sync_global(self.bot)

                # Sync developer guild-only commands
                dev_guild = discord.Object(id=DEV_GUILD_ID)
                try:
                    dev_synced = await self.bot.tree.sync(guild=dev_guild)
                    log.info(f"Synced {len(dev_synced)} developer slash commands to {DEV_GUILD_ID}")
                except (discord.HTTPException, TimeoutError) as e:
                    log.warn(f"Developer guild sync failed for {DEV_GUILD_ID}: {e}")

                self.synced = True
                log.done(f"Synced {len(synced)} slash commands", t)

            except (discord.HTTPException, TimeoutError) as e:
                log.warn(f"Slash sync failed: {e}")
                self.synced = True

        # Show bot ready info
        log.ready(self.bot)

        # Background sync of members holding the premium role
        asyncio.create_task(self._sync_premium_role_holders())

    async def _sync_premium_role_holders(self):
        try:
            from utils.constants import premium_role_ids

            target_role_ids = premium_role_ids(self.bot)
            synced_count = 0
            # Give gateway connection a few seconds to settle
            await asyncio.sleep(5)
            for guild in self.bot.guilds:
                for rid in target_role_ids:
                    role = guild.get_role(rid)
                    if role:
                        for member in role.members:
                            if not await self.bot.system.ispremium(str(member.id)):
                                await self.bot.system.addpremium(str(member.id), source="role", replace=False)
                                synced_count += 1
            if synced_count > 0:
                print(f"[PREMIUM SYNC] Granted premium to {synced_count} members with premium role on startup")
        except Exception as e:
            print(f"[PREMIUM SYNC] Error syncing premium role holders: {e}")


async def setup(bot: commands.Bot):
    await bot.add_cog(OnReady(bot))
