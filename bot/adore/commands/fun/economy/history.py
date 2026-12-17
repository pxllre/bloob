from __future__ import annotations

from datetime import UTC, datetime

import discord
import embeds.embed as embeds
from database.models.economy import TRANSACTION_HASH_URL_BASE as _TX_BASE
from discord import app_commands
from discord.ext import commands
from utils import slash
from utils.setup import hybrid

_MIN_BIGINT = -(2**63)


def _normalize_event_name(event_type: str) -> str:
    """Normalize internal event keys for ledger display."""
    if event_type in {"transfer_in", "transfer_out"}:
        return "transfer"
    return event_type.replace("_", " ")


def _coerce_created_at(value: object) -> datetime:
    """Coerce DB/cache timestamp variants into a timezone-aware datetime."""
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value)
        except ValueError:
            dt = datetime.now(UTC)
    else:
        dt = datetime.now(UTC)

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


def _format_ledger_line(
    profit: int,
    event_type: str,
    created_at: datetime,
    tx_code: str,
    tx_url: str,
) -> str:
    """Format one ledger entry in the compact tx-code-first style."""
    event = _normalize_event_name(event_type)

    if profit > 0:
        sign = "+"
        verb = "gain"
        amount = f"{profit:,}"
    elif profit < 0:
        sign = "-"
        verb = "lost"
        amount = f"{abs(profit):,}"
    else:
        sign = "="
        verb = "changed"
        amount = "0"

    return f"`{sign}` [`{tx_code}`]({tx_url}) {verb} **{amount}** in {event} in <t:{int(created_at.timestamp())}:R>"


class EconomyHistory(commands.Cog):
    """Public BloobChain economy ledger and personal history."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.command(
        name="economyhistory",
        aliases=["hist", "eh", "chain"],
        description="View public BloobChain history with tx codes, filters, and verification",
        syntax="{prefix}economyhistory [mine|verify|win|lose|transfer|@user|event]",
        example=(
            "{prefix}economyhistory\n"
            "{prefix}economyhistory win\n"
            "{prefix}economyhistory lose\n"
            "{prefix}economyhistory transfer\n"
            "{prefix}economyhistory @user\n"
            "{prefix}economyhistory verify"
        ),
        bot="none",
    )
    @app_commands.describe(arg="Filter: mine, verify, win, lose, transfer, a user or an event name")
    async def economyhistory(self, ctx: commands.Context, arg: str | None = None) -> None:
        """Fast public feed backed by the BloobChain ledger."""
        if arg and arg.lower() in ("mine", "me", "my", "personal"):
            return await self._show_personal_history(ctx)
        if arg and arg.lower() in ("verify", "fix", "repair"):
            return await self._show_verification(ctx)

        await self._show_public_ledger(ctx, raw_filter=arg)

    async def _show_public_ledger(self, ctx: commands.Context, raw_filter: str | None = None) -> None:
        """Fetch and display latest public entries across all users, with optional filters."""
        async with ctx.typing():
            mode = "all"  # all | wins | losses
            event_filter: str | None = None
            target_user_id: int | None = None
            title = "BloobChain - Public Economy History"

            if raw_filter:
                query = raw_filter.strip()
                key = query.lower()

                if key in {"win", "wins", "gain", "gains"}:
                    mode = "wins"
                    title = "BloobChain - Public Wins"
                elif key in {"lose", "loss", "losses", "lost"}:
                    mode = "losses"
                    title = "BloobChain - Public Losses"
                elif key in {"transfer", "transfers", "tx"}:
                    event_filter = "transfer"
                    title = "BloobChain - Transfer History"
                else:
                    # Try user lookup first for `,eh @user` / `,eh user`
                    if ctx.guild:
                        found = await self.bot.find.member(ctx.guild, query)
                        if found.found:
                            member = found.result
                            target_user_id = member.id
                            title = f"BloobChain - {member.name}'s Economy History"
                        else:
                            # Fallback to event filter token (e.g. `,eh pray`, `,eh rob`)
                            event_filter = key.replace(" ", "_")
                            title = f"BloobChain - {_normalize_event_name(event_filter).title()} History"
                    else:
                        event_filter = key.replace(" ", "_")
                        title = f"BloobChain - {_normalize_event_name(event_filter).title()} History"

            min_profit = _MIN_BIGINT
            max_profit: int | None = None
            if mode == "wins":
                min_profit = 1
            elif mode == "losses":
                max_profit = -1

            rows = await self.bot.economydb.get_public_wins(
                limit=75,
                event_filter=event_filter,
                min_profit=min_profit,
                max_profit=max_profit,
                user_id=target_user_id,
            )

            if not rows:
                return await embeds.warn(ctx, "No matching economy entries were found on the **BloobChain**.")

            for r in rows:
                r["created_at"] = _coerce_created_at(r.get("created_at"))

            gains = sum(1 for r in rows if int(r.get("profit", 0)) > 0)
            losses = sum(1 for r in rows if int(r.get("profit", 0)) < 0)
            neutral = len(rows) - gains - losses

            def format_entry(_index: int, item: dict) -> str:
                profit = int(item.get("profit", 0))
                event_type = str(item.get("event_type", "unknown"))
                tx_code = str(item.get("tx_code") or "000000000000000")
                tx_url = str(item.get("tx_url") or f"{_TX_BASE}/{tx_code}")
                return _format_ledger_line(profit, event_type, item["created_at"], tx_code, tx_url)

            footer = f"Gains: {gains} | Losses: {losses} | Other: {neutral}"

            await embeds.list_paginated(
                ctx=ctx,
                items=rows,
                title=title,
                formatter=format_entry,
                empty_message="No matching economy entries were found on the **BloobChain**.",
                per_page=10,
                entry_noun=("entry", "entries"),
                footer_text=footer,
            )

    async def _show_personal_history(self, ctx: commands.Context) -> None:
        """Show the command author's personal BloobChain history."""
        async with ctx.typing():
            rows = await self.bot.economydb.get_user_history(ctx.author.id, limit=30)

            if not rows:
                return await embeds.warn(ctx, "You don't have any economy history yet!")

            for r in rows:
                r["created_at"] = _coerce_created_at(r.get("created_at"))

            total_profit = sum(int(r.get("profit", 0)) for r in rows)
            gains = sum(1 for r in rows if int(r.get("profit", 0)) > 0)
            losses = sum(1 for r in rows if int(r.get("profit", 0)) < 0)
            neutral = len(rows) - gains - losses

            def format_entry(_index: int, item: dict) -> str:
                profit = int(item.get("profit", 0))
                event_type = str(item.get("event_type", "unknown"))
                tx_code = str(item.get("tx_code") or "000000000000000")
                tx_url = str(item.get("tx_url") or f"{_TX_BASE}/{tx_code}")
                return _format_ledger_line(profit, event_type, item["created_at"], tx_code, tx_url)

            footer = f"Gains: {gains} | Losses: {losses} | Other: {neutral} | Net: {total_profit:+,}"

            await embeds.list_paginated(
                ctx=ctx,
                items=rows,
                title=f"{ctx.author.name}'s BloobChain History",
                formatter=format_entry,
                empty_message="You don't have any economy history yet!",
                per_page=10,
                entry_noun=("entry", "entries"),
                footer_text=footer,
            )

    async def _show_verification(self, ctx: commands.Context) -> None:
        """Run a blockchain-style verification on the user's chain."""
        async with ctx.typing():
            report = await self.bot.economydb.verify_chain(ctx.author.id, limit=500)

            if report["blocks_checked"] == 0:
                return await embeds.warn(ctx, "You don't have any BloobChain blocks to verify yet!")

            if report["valid"]:
                desc = (
                    f"Your **BloobChain** is fully intact!\n"
                    f"Verified **{report['blocks_checked']}** blocks - no tampering detected."
                )
            else:
                repair = await self.bot.economydb.repair_user_chain(ctx.author.id, limit=5_000)
                post = await self.bot.economydb.verify_chain(ctx.author.id, limit=500)

                if post["valid"]:
                    desc = (
                        "**Chain issue detected and repaired automatically.**\n"
                        f"First broken block was: `#{report['broken_at_block']}`\n"
                        f"Repaired blocks: **{repair['updated']}**\n"
                        f"Re-verified **{post['blocks_checked']}** blocks successfully."
                    )
                else:
                    desc = (
                        "**Chain integrity breach detected!**\n"
                        f"First broken block: `#{report['broken_at_block']}`\n"
                        "Auto-repair was attempted but verification is still failing."
                    )

            view = discord.ui.LayoutView()
            view.add_item(
                discord.ui.Container(
                    discord.ui.Section(
                        discord.ui.TextDisplay("### BloobChain Verification"),
                        accessory=discord.ui.Thumbnail(ctx.author.display_avatar.url),
                    ),
                    discord.ui.Separator(),
                    discord.ui.TextDisplay(desc),
                )
            )
            await ctx.send(view=view)


async def setup(bot: commands.Bot):
    cog = EconomyHistory(bot)
    slash.mount(bot, cog, "economy", {"economyhistory": "history"})
    await bot.add_cog(cog)
