import calendar
import logging
import random
from datetime import UTC, datetime
from io import BytesIO

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from embeds.views import ConfirmView, not_for_you
from services.status_site import StatusSite
from utils import slash
from utils.family import BLOCKED_FOR_MARRIAGE, SEVERABLE, readable_name
from utils.setup import hybrid

log = logging.getLogger(__name__)

# Every roleplay action two people can do to each other (commands/fun/roleplay.py), as the card names
# it; the card shows the couple's top 3.
ACTION_LABELS = {
    "kiss": "kisses",
    "hug": "hugs",
    "cuddle": "cuddles",
    "pat": "pats",
    "bite": "bites",
    "bonk": "bonks",
    "bully": "bullies",
    "kill": "kills",
    "dance": "dances",
    "glomp": "glomps",
    "highfive": "high fives",
    "lick": "licks",
    "nom": "noms",
    "poke": "pokes",
    "slap": "slaps",
    "wave": "waves",
    "wink": "winks",
    "yeet": "yeets",
}


def _card_person(user: discord.abc.User) -> dict:
    """One side of the /family partner card (services/status_site.py ``marriage_card``)."""
    return {
        "name": user.name,
        "handle": user.name,
        "avatar": user.display_avatar.with_format("png").with_size(512).url,
    }


def _aware(dt: datetime) -> datetime:
    """Treat naive timestamps as UTC."""
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _next_monthiversary(married_at: datetime, now: datetime) -> datetime:
    """Next monthly anniversary of the marriage date."""

    def build(year: int, month: int) -> datetime:
        day = min(married_at.day, calendar.monthrange(year, month)[1])
        return married_at.replace(year=year, month=month, day=day)

    candidate = build(now.year, now.month)
    if candidate <= now:
        month = now.month + 1
        year = now.year + (1 if month > 12 else 0)
        month = 1 if month > 12 else month
        candidate = build(year, month)
    return candidate


class ProposalView(discord.ui.LayoutView):
    """Card for marriage proposals."""

    def __init__(self, target: discord.Member, embed: discord.Embed, timeout: float = 60.0):
        super().__init__(timeout=timeout)
        self.target = target
        self.value: bool | None = None
        self.timed_out: bool = False
        self.message: discord.Message | None = None
        self.accept = discord.ui.Button(label="Accept", style=discord.ButtonStyle.green)
        self.decline = discord.ui.Button(label="Decline", style=discord.ButtonStyle.red)
        self.accept.callback = lambda i: self._answer(i, True)
        self.decline.callback = lambda i: self._answer(i, False)
        self.add_item(
            discord.ui.Container(
                *embed_items(embed),
                discord.ui.Separator(),
                discord.ui.ActionRow(self.accept, self.decline),
                accent_colour=embed.colour,
            )
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.target.id:
            await not_for_you(interaction, "proposal")
            return False
        return True

    def _disable(self):
        self.accept.disabled = self.decline.disabled = True

    async def _answer(self, interaction: discord.Interaction, value: bool):
        self.value = value
        self._disable()
        await interaction.response.edit_message(view=self, allowed_mentions=ALLOWED_MENTIONS)
        self.stop()

    async def on_timeout(self):
        self.value = False
        self.timed_out = True
        self._disable()
        if self.message:
            await embeds.safe_edit(self.message, view=self)


def result_card(embed: discord.Embed) -> discord.ui.LayoutView:
    return layout_view(*embed_items(embed), accent=embed.colour.value if embed.colour else None)


class ProposalModal(discord.ui.Modal):
    """Modal shown when running /marry to pick an optional wedding ring and note."""

    def __init__(
        self,
        cog: "Marriage",
        ctx: commands.Context,
        target: discord.Member,
        owned_rings: list[tuple[dict, int]],
    ):
        super().__init__(title=f"Propose to {target.name}"[:45], timeout=120.0)
        self.cog = cog
        self.ctx = ctx
        self.target = target
        self.owned_rings = owned_rings

        options = [
            discord.SelectOption(
                label="No Ring",
                value="none",
                description="Propose without using a ring",
                default=True,
            )
        ]
        for ring, qty in owned_rings[:24]:
            raw_emote = ring.get("emote")
            opt_emoji = discord.PartialEmoji.from_str(raw_emote) if raw_emote else None
            options.append(
                discord.SelectOption(
                    label=f"{ring['name']} (x{qty:,})"[:100],
                    value=ring["id"],
                    description=(ring.get("description") or "Wedding ring")[:100],
                    emoji=opt_emoji,
                )
            )

        self.ring_select = discord.ui.Select(
            placeholder="Select a ring (optional)",
            options=options,
            required=False,
        )
        self.add_item(
            discord.ui.Label(
                text="Wedding Ring (Optional)",
                description=(
                    "Choose a ring from your inventory to seal the marriage."
                    if owned_rings
                    else "You don't own any rings yet — you can still propose without one."
                ),
                component=self.ring_select,
            )
        )

        self.note_input = discord.ui.TextInput(
            style=discord.TextStyle.short,
            placeholder="Will you marry me?",
            required=False,
            max_length=200,
        )
        self.add_item(
            discord.ui.Label(
                text="Proposal Note (Optional)",
                description="Add a short message to include in your proposal.",
                component=self.note_input,
            )
        )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        from commands.fun.economy.store import RING_ITEMS

        chosen_val = self.ring_select.values[0] if self.ring_select.values else "none"
        selected_ring: dict | None = None
        if chosen_val != "none":
            ring_item = RING_ITEMS.get(chosen_val)
            if ring_item and hasattr(self.cog.bot, "inventorydb") and self.cog.bot.inventorydb:
                qty = await self.cog.bot.inventorydb.get_item_count(interaction.user.id, ring_item["id"])
                if qty <= 0:
                    embed = discord.Embed(
                        description=f"You no longer have a **{ring_item['name']}** in your inventory.",
                        color=await embeds.getcolor(self.ctx),
                    )
                    return await interaction.response.send_message(
                        view=layout_view(*embed_items(embed), accent=embed.colour.value if embed.colour else None),
                        allowed_mentions=ALLOWED_MENTIONS,
                        ephemeral=True,
                    )
                selected_ring = ring_item

        note = (self.note_input.value or "").strip()
        await self.cog._run_proposal(
            self.ctx,
            self.target,
            selected_ring=selected_ring,
            note=note,
            modal_interaction=interaction,
        )


class Marriage(commands.Cog):
    """Marriage system commands."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.site = StatusSite()

    async def get_partner(self, user_id: str) -> str | None:
        family = await self.bot.usersdb.get_family(user_id)
        if family:
            for member in family:
                if member.get("relation") == "spouse":
                    return str(member["partner_id"])
        return None

    async def get_marriage(self, user_id: str) -> dict | None:
        """Full spouse row (partner_id, married_at, ring_id)."""
        family = await self.bot.usersdb.get_family(user_id)
        for member in family or []:
            if member.get("relation") == "spouse":
                return member
        return None

    async def marry_users(self, user1_id: str, user2_id: str, ring_id: str | None = None):
        await self.bot.usersdb.marry(user1_id, user2_id, "spouse", ring_id=ring_id)
        await self.bot.usersdb.marry(user2_id, user1_id, "spouse", ring_id=ring_id)

    async def divorce_users(self, user1_id: str, user2_id: str):
        await self.bot.usersdb.divorce(user1_id, user2_id)
        await self.bot.usersdb.divorce(user2_id, user1_id)

    async def _family_refusal(
        self,
        ctx: commands.Context,
        target: discord.Member,
        blocked: frozenset,
        template: str,
    ) -> str | None:
        if not self.bot.familydb:
            return None
        relation = await self.bot.familydb.relation_between(ctx.author.id, target.id)
        if relation.kind not in blocked:
            return None

        name = discord.utils.escape_markdown(readable_name(target))
        line = template.format(name=name, relation=relation.label)

        remedy = SEVERABLE.get(relation.kind)
        if remedy:
            cmd, needs_target = remedy
            hint = f"/{cmd}"
            if needs_target:
                hint += f" {readable_name(target)}"
            line += f", `{hint}` first"

        return line

    async def _run_proposal(
        self,
        ctx: commands.Context,
        target: discord.Member,
        *,
        selected_ring: dict | None = None,
        note: str = "",
        modal_interaction: discord.Interaction | None = None,
    ) -> None:
        from commands.fun.economy.store import get_emoji_thumbnail_url

        embed_color = await embeds.getcolor(ctx)
        lines = [f"{target.mention}, **{ctx.author.name}** is asking for your hand in marriage."]
        if note:
            lines.append(f'> "{note}"')
        if selected_ring:
            ring_emote = selected_ring.get("emote", "")
            ring_prefix = f"{ring_emote} " if ring_emote else ""
            lines.append(f"\nRing offered: {ring_prefix}**{selected_ring['name']}**")

        embed = discord.Embed(
            title="Marriage Proposal",
            description="\n".join(lines),
            color=embed_color,
        )
        embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
        if selected_ring and selected_ring.get("emote"):
            thumb_url = get_emoji_thumbnail_url(selected_ring["emote"])
            if thumb_url:
                embed.set_thumbnail(url=thumb_url)

        view = ProposalView(target, embed)
        allowed = discord.AllowedMentions(users=[target])
        if modal_interaction is not None:
            await modal_interaction.response.send_message(
                view=view,
                allowed_mentions=allowed,
            )
            view.message = await modal_interaction.original_response()
        else:
            view.message = await ctx.send(
                view=view,
                allowed_mentions=allowed,
            )

        await view.wait()

        if view.value is True:
            refusal = await self._family_refusal(
                ctx,
                target,
                BLOCKED_FOR_MARRIAGE,
                "Proposal cancelled — **{name}** became your **{relation}** while waiting.",
            )
            if refusal:
                reject_embed = discord.Embed(
                    title="Proposal Cancelled",
                    description=refusal,
                    color=embed_color,
                )
                return await view.message.edit(
                    embed=None, view=result_card(reject_embed), allowed_mentions=ALLOWED_MENTIONS
                )

            if await self.get_partner(str(ctx.author.id)) or await self.get_partner(str(target.id)):
                reject_embed = discord.Embed(
                    title="Proposal Expired",
                    description="Too late — one of you is already married.",
                    color=embed_color,
                )
                return await view.message.edit(
                    embed=None, view=result_card(reject_embed), allowed_mentions=ALLOWED_MENTIONS
                )

            used_ring: dict | None = None
            if selected_ring and self.bot.inventorydb:
                removed = await self.bot.inventorydb.remove_item(ctx.author.id, selected_ring["id"], 1)
                if removed:
                    used_ring = selected_ring

            used_ring_id = used_ring["id"] if used_ring else None
            await self.marry_users(str(ctx.author.id), str(target.id), ring_id=used_ring_id)

            success_lines = [f"{ctx.author.mention} and {target.mention} are now married."]
            if used_ring:
                ring_emote = used_ring.get("emote", "")
                ring_prefix = f"{ring_emote} " if ring_emote else ""
                success_lines.append(f"Sealed with {ring_prefix}**{used_ring['name']}**.")

            success_embed = discord.Embed(
                title="Just Married",
                description="\n".join(success_lines),
                color=embed_color,
            )
            success_embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
            if used_ring and used_ring.get("emote"):
                thumb_url = get_emoji_thumbnail_url(used_ring["emote"])
                if thumb_url:
                    success_embed.set_thumbnail(url=thumb_url)
            return await view.message.edit(
                embed=None, view=result_card(success_embed), allowed_mentions=ALLOWED_MENTIONS
            )

        if view.timed_out:
            reject_embed = discord.Embed(
                title="Proposal Expired",
                description=f"{ctx.author.mention}'s proposal to {target.mention} timed out with no response.",
                color=embed_color,
            )
        else:
            reject_embed = discord.Embed(
                title="Proposal Declined",
                description=f"{target.mention} declined {ctx.author.mention}'s proposal.",
                color=embed_color,
            )
        return await view.message.edit(embed=None, view=result_card(reject_embed), allowed_mentions=ALLOWED_MENTIONS)

    @hybrid.command(
        name="marry",
        description="Propose to another member",
        syntax="/family marry (user)",
        example="/family marry @user",
        bot="none",
    )
    @commands.guild_only()
    @app_commands.describe(user="The member you want to marry")
    async def marry(self, ctx: commands.Context, user: discord.Member):
        target = user

        if target.id == ctx.guild.me.id or (self.bot.user and target.id == self.bot.user.id):
            return await ctx.send(
                random.choice(
                    [
                        "leave me alone weirdo",
                        "go away creep",
                        "eww byee",
                        "get away from me creep",
                        "leave me alone",
                        "eww no",
                    ]
                )
            )

        if target.bot:
            return await embeds.warn(ctx, "You **cannot marry** a bot.")

        if target.id == ctx.author.id:
            return await embeds.warn(ctx, "You **cannot** marry yourself.")

        author_partner = await self.get_partner(str(ctx.author.id))
        target_partner = await self.get_partner(str(target.id))

        if author_partner:
            return await embeds.warn(ctx, "You are **already married**.")

        if target_partner:
            return await embeds.warn(ctx, f"**{target.name}** is **already married** to someone else.")

        refusal = await self._family_refusal(
            ctx,
            target,
            BLOCKED_FOR_MARRIAGE,
            "**{name}** is your **{relation}**, you cannot marry family",
        )
        if refusal:
            return await embeds.warn(ctx, refusal)

        owned_rings: list[tuple[dict, int]] = []
        try:
            from commands.fun.economy.store import get_owned_rings

            owned_rings = await get_owned_rings(self.bot, ctx.author.id)
        except Exception:
            owned_rings = []

        if ctx.interaction is not None and not ctx.interaction.response.is_done():
            modal = ProposalModal(self, ctx, target, owned_rings)
            await ctx.interaction.response.send_modal(modal)
            return

        await self._run_proposal(ctx, target, selected_ring=None)

    @hybrid.command(
        name="divorce",
        description="Divorce your current partner",
        syntax="/family divorce",
        example="/family divorce",
        bot="none",
    )
    @commands.guild_only()
    async def divorce(self, ctx: commands.Context):
        partner_id = await self.get_partner(str(ctx.author.id))

        if not partner_id:
            return await embeds.warn(ctx, "You are **not** married to anyone!")

        partner = ctx.guild.get_member(int(partner_id))
        if not partner:
            try:
                partner = await self.bot.fetch_user(int(partner_id))
                partner_name = partner.name
            except Exception:
                partner_name = "Unknown User"
        else:
            partner_name = partner.name

        confirmation_text = f"Are you sure you want to divorce **{partner_name}**? This action cannot be undone."

        view = ConfirmView(author_id=ctx.author.id, timeout=30.0, text=f"-# {ctx.author.name}\n{confirmation_text}")
        message = await ctx.send(view=view, allowed_mentions=ALLOWED_MENTIONS)

        await view.wait()

        if view.value is True:
            await self.divorce_users(str(ctx.author.id), partner_id)
            return await embeds.success(ctx, f"You have divorced <@{partner_id}>.", message=message)
        return await embeds.warn(ctx, "**Cancelled**, you stayed married", message=message)

    @hybrid.command(
        name="partner",
        description="Check your or another user's partner",
        syntax="/family partner [user]",
        example="/family partner @user",
        bot="attach_files",
    )
    @app_commands.describe(user="The user to check (defaults to you)")
    async def partner(self, ctx: commands.Context, user: discord.User | None = None):
        target = user or ctx.author
        marriage = await self.get_marriage(str(target.id))

        if not marriage:
            is_own_status = target.id == ctx.author.id
            user_text = "You are" if is_own_status else f"**{target.name}** is"
            return await embeds.warn(ctx, f"{user_text} not married to anyone!")

        if ctx.interaction and not ctx.interaction.response.is_done():
            await ctx.defer()

        partner_id = str(marriage["partner_id"])
        partner_id_int = int(partner_id)
        married_at = marriage.get("married_at")
        partner = (ctx.guild.get_member(partner_id_int) if ctx.guild else None) or self.bot.get_user(partner_id_int)

        ring_info = None
        ring_id = marriage.get("ring_id")
        if ring_id:
            from commands.fun.economy.store import RING_ITEMS

            ring_info = RING_ITEMS.get(ring_id)

        if partner is None:
            try:
                partner = await self.bot.fetch_user(partner_id_int)
            except Exception:
                return await embeds.deny(ctx, "Could not **find marriage** partner data.")

        try:
            counts = await self.bot.usersdb.get_pair_roleplay_counts(str(target.id), partner_id, list(ACTION_LABELS))
        except Exception:
            counts = {}
        top = sorted((item for item in counts.items() if item[1] > 0), key=lambda item: -item[1])[:3]
        actions = [{"label": ACTION_LABELS[action], "count": count} for action, count in top]

        if married_at:
            png = await self.site.marriage_card(
                {
                    "a": _card_person(target),
                    "b": _card_person(partner),
                    "since": _aware(married_at).timestamp(),
                    "ring": ring_id,
                    "actions": actions,
                }
            )
            if png:
                return await ctx.send(file=discord.File(BytesIO(png), filename="marriage.png"))

        lines = [f"<@{target.id}> and <@{partner.id}> are married."]
        if ring_info:
            ring_emote = ring_info.get("emote", "")
            ring_prefix = f"{ring_emote} " if ring_emote else ""
            lines.append(f"Ring: {ring_prefix}**{ring_info['name']}**")

        if married_at:
            married_at = _aware(married_at)
            now = datetime.now(UTC)
            days = max((now - married_at).days, 0)
            day_text = "day" if days == 1 else "days"
            lines.append(f"Together since <t:{int(married_at.timestamp())}:D> - **{days}** {day_text} strong")
            upcoming = _next_monthiversary(married_at, now)
            lines.append(f"Next monthiversary <t:{int(upcoming.timestamp())}:R>")
        else:
            lines.append("Together since some time ago")

        embed_color = await embeds.getcolor(ctx)
        embed = discord.Embed(description="\n".join(lines), color=embed_color)
        embed.set_author(name=target.name, icon_url=target.display_avatar.url)
        embed.set_thumbnail(url=partner.display_avatar.url)

        if actions:
            affection = " · ".join(f"{action['count']:,} {action['label']}" for action in actions)
            embed.add_field(name="Affection", value=affection, inline=False)

        await ctx.send(
            view=layout_view(*embed_items(embed), accent=embed_color),
            allowed_mentions=ALLOWED_MENTIONS,
        )

    @hybrid.command(
        name="edaters",
        description="View all married couples in the server",
        syntax="/edaters",
        example="/edaters",
        bot="none",
    )
    @commands.guild_only()
    async def edaters(self, ctx: commands.Context):
        if ctx.interaction and not ctx.interaction.response.is_done():
            await ctx.defer()

        try:
            if not ctx.guild.chunked:
                try:
                    await ctx.guild.chunk()
                except Exception:
                    log.exception("edaters failed")

            member_ids = {m.id for m in ctx.guild.members if not m.bot}
            if len(member_ids) < 2:
                return await embeds.warn(ctx, "There are **no e-couples** in this server!")

            if self.bot.familydb:
                couples = await self.bot.familydb.marriages_among(member_ids)
            else:
                couples = []

            if not couples:
                return await embeds.warn(ctx, "There are **no e-couples** in this server!")

            lines = []
            for i, couple in enumerate(couples, 1):
                u1_id = couple["user_id"]
                u2_id = couple["partner_id"]

                u1 = ctx.guild.get_member(u1_id) or self.bot.get_user(u1_id)
                u2 = ctx.guild.get_member(u2_id) or self.bot.get_user(u2_id)

                if not u1:
                    try:
                        u1 = await self.bot.fetch_user(u1_id)
                    except Exception:
                        u1 = None

                if not u2:
                    try:
                        u2 = await self.bot.fetch_user(u2_id)
                    except Exception:
                        u2 = None

                u1_name = u1.name if u1 else f"User {u1_id}"
                u2_name = u2.name if u2 else f"User {u2_id}"

                u1_clean = discord.utils.escape_markdown(u1_name.lstrip("@"))
                u2_clean = discord.utils.escape_markdown(u2_name.lstrip("@"))

                married_at = couple.get("married_at")
                if married_at:
                    timestamp = f"<t:{int(_aware(married_at).timestamp())}:R>"
                    married_text = f"married {timestamp}"
                else:
                    married_text = "are married"

                lines.append(f"**{i}.** **{u1_clean}** and **{u2_clean}** {married_text}")

            couple_count = len(couples)
            if couple_count <= 20:
                embed_color = await embeds.getcolor(ctx)
                embed = discord.Embed(color=embed_color)
                embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)
                embed.title = f"Couples of {ctx.guild.name}"
                embed.description = "\n".join(lines)
                embed.set_footer(
                    text=f"You currently have {couple_count} e-dater{'s' if couple_count != 1 else ''} here"
                )
                return await ctx.send(
                    view=layout_view(*embed_items(embed), accent=embed_color),
                    allowed_mentions=ALLOWED_MENTIONS,
                )
            else:
                return await embeds.list_paginated(
                    ctx=ctx,
                    items=lines,
                    title=f"Couples of {ctx.guild.name}",
                    formatter=lambda idx, line: line,
                    per_page=10,
                    entry_noun=("couple", "couples"),
                    footer_text=f"Total: {couple_count} e-daters",
                )

        except Exception as e:
            print(f"[Marriage] edaters command failed: {e}")
            return await embeds.deny(ctx, "An error occurred while fetching married couples.")


async def setup(bot: commands.Bot):
    cog = Marriage(bot)
    slash.mount(bot, cog, "family", {"marry": "marry", "divorce": "divorce", "partner": "partner"})
    await bot.add_cog(cog)
