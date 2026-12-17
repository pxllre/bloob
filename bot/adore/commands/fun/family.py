"""Marriage and family commands.

Derived relations live in utils/family.py and storage lives in database/models/family.py.
This cog handles the conversational and interactive flow for adoptions, relatives,
and drawing the family tree.
"""

from __future__ import annotations

import asyncio
import random

import discord
import embeds.embed as embeds
from database.models.family import (
    ADOPT_CHILD_FULL,
    ADOPT_OK,
    ADOPT_PARENT_FULL,
)
from discord import app_commands
from discord.ext import commands
from embeds.components import embed_items
from embeds.views import ConfirmView
from utils.constants import emote
from utils.family import (
    BLOCKED_FOR_ADOPTION,
    MAX_CHILDREN,
    MAX_PARENTS,
    SEVERABLE,
    Relation,
    readable_name,
)
from utils.family_tree import (
    LIGHT,
    TALL,
    format_text_tree,
    pick_avatar_format,
    render_family_tree,
)
from utils.http_cache import USER_META_CACHE, fetch_many_bytes
from utils.setup import hybrid

BOT_REJECTION_RESPONSES = [
    "leave me alone weirdo",
    "go away creep",
    "eww byee",
    "get away from me creep",
    "leave me alone",
    "eww no",
]

PARENT_LIMIT = "a **parent**" if MAX_PARENTS == 1 else f"**{MAX_PARENTS} parents**"
CHILD_LIMIT = "a **child**" if MAX_CHILDREN == 1 else f"**{MAX_CHILDREN} children**"

ADOPT_RACE = {
    ADOPT_CHILD_FULL: f"too slow, they already have {PARENT_LIMIT} now",
    ADOPT_PARENT_FULL: f"too slow, you already have {CHILD_LIMIT} now",
}

OFFER_TIMEOUT = 90.0
INLINE_NAMES = 8
MAX_NAME_FETCHES = 20


class ProposalView(discord.ui.LayoutView):
    """Accept / decline, answerable only by the person being asked."""

    def __init__(
        self, invited: discord.Member, question: str, *, accent: int | None = None, timeout: float = OFFER_TIMEOUT
    ):
        super().__init__(timeout=timeout)
        self.invited = invited
        self.value: bool | None = None
        self.message: discord.Message | None = None
        self.accept = discord.ui.Button(label="Accept", style=discord.ButtonStyle.success)
        self.decline = discord.ui.Button(label="Decline", style=discord.ButtonStyle.danger)
        self.accept.callback = lambda i: self._answer(i, True)
        self.decline.callback = lambda i: self._answer(i, False)
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(question),
                discord.ui.Separator(),
                discord.ui.ActionRow(self.accept, self.decline),
                accent_colour=accent,
            )
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.invited.id:
            return True
        try:
            await interaction.response.send_message(
                view=embeds.interaction_card("This one is **not** for you", level="warn"),
                ephemeral=True,
                allowed_mentions=embeds.ALLOWED_MENTIONS,
            )
        except (discord.NotFound, discord.HTTPException):
            pass
        return False

    def _spend(self) -> None:
        self.accept.disabled = self.decline.disabled = True

    async def _answer(self, interaction: discord.Interaction, value: bool) -> None:
        self.value = value
        self._spend()
        try:
            await interaction.response.edit_message(view=self, allowed_mentions=embeds.ALLOWED_MENTIONS)
        except (discord.NotFound, discord.HTTPException):
            if self.message:
                try:
                    await self.message.edit(view=self)
                except discord.HTTPException:
                    pass
        self.stop()

    async def on_timeout(self) -> None:
        self._spend()
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


class FamilyTreeView(discord.ui.LayoutView):
    """Quick format switcher for /family tree (Cards, Tree, Focus, Text)."""

    FORMATS: tuple[tuple[str, str], ...] = (
        ("cards", "Cards"),
        ("tree", "Tree"),
        ("focus", "Close Family"),
        ("text", "Text"),
    )

    def __init__(
        self,
        cog: Family,
        ctx: commands.Context,
        graph,
        target: discord.abc.User,
        names: dict[int, str],
        avatars: dict[int, bytes] | None,
        active_format: str,
        note: str | None,
        *,
        embed: discord.Embed | None = None,
        file: discord.File | None = None,
        timeout: float = 120.0,
    ):
        super().__init__(timeout=timeout)
        self.cog = cog
        self.ctx = ctx
        self.graph = graph
        self.target = target
        self.names = names
        self.avatars = avatars
        self.active_format = active_format
        self.note = note
        self.message: discord.Message | None = None
        self.buttons: list[discord.ui.Button] = []
        self.render(embed, file)

    def render(self, embed: discord.Embed | None, file: discord.File | None) -> None:
        self.clear_items()
        self.buttons = []
        items: list[discord.ui.Item] = []
        if self.note:
            items.append(discord.ui.TextDisplay(self.note))
        if embed is not None:
            items.extend(embed_items(embed))
        if file is not None:
            items.append(discord.ui.MediaGallery(discord.MediaGalleryItem(f"attachment://{file.filename}")))
        for fmt_key, label in self.FORMATS:
            is_active = fmt_key == self.active_format
            btn = discord.ui.Button(
                label=label,
                style=discord.ButtonStyle.primary if is_active else discord.ButtonStyle.secondary,
                disabled=is_active,
            )
            btn.callback = self._make_callback(fmt_key)
            self.buttons.append(btn)
        self.add_item(
            discord.ui.Container(
                *items,
                discord.ui.Separator(),
                discord.ui.ActionRow(*self.buttons),
                accent_colour=embed.colour if embed is not None else None,
            )
        )

    def _make_callback(self, fmt_key: str):
        async def callback(interaction: discord.Interaction) -> None:
            if interaction.user.id != self.ctx.author.id:
                return await interaction.response.send_message(
                    view=embeds.interaction_card(
                        "Open your own tree with `/family tree`",
                        level="warn",
                    ),
                    ephemeral=True,
                )

            await interaction.response.defer()
            self.active_format = fmt_key

            if fmt_key == "text":
                embed = await self.cog._build_text_tree_embed(self.ctx, self.graph, self.target, self.names)
                self.render(embed, None)
                await interaction.edit_original_response(
                    embed=None,
                    attachments=[],
                    view=self,
                )
                return

            if self.avatars is None:
                people = self.graph.people | {self.target.id}
                self.names, self.avatars = await self.cog._names_and_avatars(self.ctx, people)

            tree_style = {
                "cards": "avatar_cards",
                "tree": "avatar",
                "focus": "avatar_focus",
            }[fmt_key]
            file = await render_family_tree(
                self.graph,
                self.target.id,
                self.names,
                theme=LIGHT,
                orientation=TALL,
                tree_style=tree_style,
                avatars=self.avatars,
            )
            self.render(None, file)
            await interaction.edit_original_response(
                embed=None,
                attachments=[file],
                view=self,
            )

        return callback

    async def on_timeout(self) -> None:
        for item in self.buttons:
            item.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


class Family(commands.Cog):
    """Family and relationship commands."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @property
    def db(self):
        return self.bot.familydb

    def _name(self, user) -> str:
        """A display name safe to drop into embed text."""
        return discord.utils.escape_markdown(readable_name(user))

    def _cached_name(self, ctx: commands.Context, user_id: int) -> str | None:
        person = (ctx.guild.get_member(user_id) if ctx.guild else None) or self.bot.get_user(user_id)
        return readable_name(person) if person is not None else None

    async def _names(self, ctx: commands.Context, user_ids) -> dict[int, str]:
        """Label a set of ids, preferring cache and fetching what is left."""
        names: dict[int, str] = {}
        missing: list[int] = []

        for user_id in user_ids:
            cached = self._cached_name(ctx, user_id)
            if cached is not None:
                names[user_id] = cached
            else:
                missing.append(user_id)

        if missing:

            async def fetch(user_id: int):
                try:
                    return user_id, readable_name(await self.bot.fetch_user(user_id))
                except (discord.NotFound, discord.HTTPException):
                    return user_id, None

            for user_id, name in await asyncio.gather(*(fetch(user_id) for user_id in missing[:MAX_NAME_FETCHES])):
                if name is not None:
                    names[user_id] = name

        return names

    async def _names_and_avatars(
        self, ctx: commands.Context, user_ids, *, fetch_avatars: bool = True
    ) -> tuple[dict[int, str], dict[int, bytes]]:
        """Resolve display names and download small circular-ready avatar PNGs concurrently."""
        names: dict[int, str] = {}
        avatar_urls: dict[int, str] = {}
        missing: list[int] = []

        for user_id in user_ids:
            person = (ctx.guild.get_member(user_id) if ctx.guild else None) or self.bot.get_user(user_id)
            if person is not None:
                names[user_id] = readable_name(person)
                if fetch_avatars:
                    avatar_urls[user_id] = str(person.display_avatar.with_format("png").with_size(128))
            else:
                cached_meta = USER_META_CACHE.get(user_id)
                if cached_meta is not None:
                    names[user_id] = cached_meta[0]
                    if fetch_avatars and cached_meta[1]:
                        avatar_urls[user_id] = cached_meta[1]
                else:
                    missing.append(user_id)

        if missing:

            async def fetch_user(user_id: int):
                try:
                    u = await self.bot.fetch_user(user_id)
                    name = readable_name(u)
                    url = str(u.display_avatar.with_format("png").with_size(128))
                    USER_META_CACHE.set(user_id, (name, url))
                    return user_id, name, url
                except (discord.NotFound, discord.HTTPException):
                    return user_id, None, None

            results = await asyncio.gather(*(fetch_user(uid) for uid in missing[:MAX_NAME_FETCHES]))
            for uid, name, url in results:
                if name is not None:
                    names[uid] = name
                if fetch_avatars and url is not None:
                    avatar_urls[uid] = url

        avatars: dict[int, bytes] = {}
        if fetch_avatars and avatar_urls:
            avatars = await fetch_many_bytes(avatar_urls, bot=self.bot, timeout=3.0, concurrency=24)

        return names, avatars

    async def _build_text_tree_embed(
        self,
        ctx: commands.Context,
        graph,
        target: discord.abc.User,
        names: dict[int, str],
    ) -> discord.Embed:
        tree_text = format_text_tree(graph, target.id, names)
        color = await embeds.getcolor(ctx)
        people_count = len(graph.people | {target.id})
        embed = discord.Embed(
            title=f"{emote.family} {self._name(target)}'s Family Tree",
            description=tree_text,
            color=color,
        )
        embed.set_footer(text=f"{people_count} member{'s' if people_count != 1 else ''}")
        return embed

    def _join(self, names: list[str]) -> str:
        shown = [f"**{discord.utils.escape_markdown(name)}**" for name in names[:INLINE_NAMES]]
        extra = len(names) - len(shown)

        if extra > 0:
            shown.append(f"{extra} more")
        if len(shown) == 1:
            return shown[0]
        return f"{', '.join(shown[:-1])} and {shown[-1]}"

    async def _list_relatives(
        self,
        ctx: commands.Context,
        ids: list[int],
        *,
        whose: str,
        noun: str,
        plural: str,
        empty: str,
        cap: int | None = None,
    ) -> None:
        if not ids:
            return await embeds.warn(ctx, empty)

        names = await self._names(ctx, ids)
        labels = [names.get(user_id, f"User {user_id}") for user_id in ids]
        counter = f" ({len(ids)}/{cap})" if cap else ""

        await embeds.default(
            ctx,
            f"{emote.family} {whose} {noun if len(ids) == 1 else plural}{counter}: {self._join(labels)}",
        )

    async def _offer(self, ctx: commands.Context, invited: discord.Member, question: str) -> ProposalView:
        color = await embeds.getcolor(ctx)
        view = ProposalView(invited, question, accent=color)
        view.message = await ctx.send(
            view=view,
            allowed_mentions=discord.AllowedMentions(users=[invited]),
        )
        await view.wait()
        return view

    async def _relation_between(self, a: int, b: int) -> Relation:
        return await self.db.relation_between(a, b)

    async def _refusal(
        self,
        ctx: commands.Context,
        target: discord.Member,
        blocked: frozenset,
        template: str,
    ) -> str | None:
        relation = await self._relation_between(ctx.author.id, target.id)
        if relation.kind not in blocked:
            return None

        line = template.format(name=self._name(target), relation=relation.label)

        remedy = SEVERABLE.get(relation.kind)
        if remedy:
            cmd, needs_target = remedy
            hint = f"/{cmd}"
            if needs_target:
                hint += f" {readable_name(target)}"
            line += f", `{hint}` first"

        return line

    async def _accepted(self, ctx: commands.Context, view: ProposalView, name: str) -> bool:
        if view.value is True:
            return True

        line = (
            f"{emote.heartbreak} **{name}** said no"
            if view.value is False
            else f"{emote.unanswered} **{name}** never answered"
        )
        await embeds.default(ctx, line, message=view.message)
        return False

    @hybrid.group(
        name="family",
        description="Manage and view your family tree",
        syntax="/family (subcommand)",
        example="/family tree",
        invoke_without_command=True,
        bot="none",
    )
    @commands.guild_only()
    async def family(self, ctx: commands.Context) -> None:
        await ctx.invoke(self.bot.get_command("help"), command="family")

    # ------------------------------------------------------------------- adopt
    @family.command(
        name="adopt",
        description="Adopt someone into your family",
        syntax="/family adopt (user)",
        example="/family adopt @user",
        bot="none",
    )
    @commands.guild_only()
    @app_commands.describe(user="The member you want to adopt")
    async def adopt(self, ctx: commands.Context, user: discord.Member) -> None:
        target = user

        if target.id == ctx.guild.me.id or (self.bot.user and target.id == self.bot.user.id):
            return await ctx.send(random.choice(BOT_REJECTION_RESPONSES))
        if target.bot:
            return await embeds.warn(ctx, "Bots **cannot** be adopted")
        if target.id == ctx.author.id:
            return await embeds.warn(ctx, "You **cannot** adopt yourself")

        mine = await self.db.get_children(ctx.author.id)
        if len(mine) >= MAX_CHILDREN:
            return await embeds.warn(
                ctx,
                f"You already have {CHILD_LIMIT}, use `/family disown` first",
            )

        if await self.db.count_parents(target.id) >= MAX_PARENTS:
            return await embeds.warn(
                ctx,
                f"**{self._name(target)}** already has {PARENT_LIMIT}, they need `/family runaway` first",
            )

        refusal = await self._refusal(ctx, target, BLOCKED_FOR_ADOPTION, "**{name}** is already your **{relation}**")
        if refusal:
            return await embeds.warn(ctx, refusal)

        view = await self._offer(
            ctx,
            target,
            f"{emote.child} {target.mention}, **{self._name(ctx.author)}** wants to adopt you",
        )

        if not await self._accepted(ctx, view, self._name(target)):
            return

        refusal = await self._refusal(
            ctx,
            target,
            BLOCKED_FOR_ADOPTION,
            "called off, **{name}** became your **{relation}** while you waited",
        )
        if refusal:
            return await embeds.warn(ctx, refusal, message=view.message)

        result = await self.db.adopt(ctx.author.id, target.id)
        if result != ADOPT_OK:
            return await embeds.warn(
                ctx,
                ADOPT_RACE.get(result, "that adoption **did not go through**"),
                message=view.message,
            )

        await embeds.default(
            ctx,
            f"{emote.child} **{self._name(target)}** is now **{self._name(ctx.author)}**'s child",
            message=view.message,
        )

    @family.command(
        name="disown",
        description="Disown one of your children",
        syntax="/family disown (user)",
        example="/family disown @user",
        bot="none",
    )
    @commands.guild_only()
    @app_commands.describe(user="The child you want to disown")
    async def disown(self, ctx: commands.Context, user: discord.User) -> None:
        target = user

        children = await self.db.get_children(ctx.author.id)
        if target.id not in children:
            return await embeds.warn(ctx, f"**{self._name(target)}** is not your **child**")

        view = ConfirmView(author_id=ctx.author.id, timeout=30.0)
        prompt = await embeds.warn(ctx, f"Disown **{self._name(target)}**?", view=view)
        view.message = prompt
        await view.wait()

        if not view.value:
            return await embeds.warn(ctx, "**Cancelled**, nothing changed", message=prompt)

        await self.db.disown(ctx.author.id, target.id)
        await embeds.default(
            ctx,
            f"{emote.heartbreak} **{self._name(target)}** is no longer your child",
            message=prompt,
        )

    @family.command(
        name="runaway",
        description="Leave your parents",
        syntax="/family runaway [parent]",
        example="/family runaway",
        bot="none",
    )
    @commands.guild_only()
    @app_commands.describe(parent="Specific parent to leave (omit to leave all)")
    async def runaway(self, ctx: commands.Context, parent: discord.User | None = None) -> None:
        parents = await self.db.get_parents(ctx.author.id)
        if not parents:
            return await embeds.warn(ctx, "You have **no parents** to run from")

        target = parent
        if target and target.id not in parents:
            return await embeds.warn(ctx, f"**{self._name(target)}** is not your **parent**")

        leaving = (
            f"**{self._name(target)}**" if target else f"**{len(parents)}** parent{'s' if len(parents) != 1 else ''}"
        )

        view = ConfirmView(author_id=ctx.author.id, timeout=30.0)
        prompt = await embeds.warn(ctx, f"Run away from {leaving}?", view=view)
        view.message = prompt
        await view.wait()

        if not view.value:
            return await embeds.warn(ctx, "**Cancelled**, you stayed home", message=prompt)

        if target:
            await self.db.disown(target.id, ctx.author.id)
        else:
            await self.db.leave_parents(ctx.author.id)

        await embeds.default(ctx, f"You ran away from {leaving}", message=prompt)

    @family.command(
        name="abandon",
        description="Leave your whole family, keeping your partner",
        syntax="/family abandon",
        example="/family abandon",
        bot="none",
    )
    @commands.guild_only()
    async def abandon(self, ctx: commands.Context) -> None:
        parents = await self.db.get_parents(ctx.author.id)
        children = await self.db.get_children(ctx.author.id)
        if not parents and not children:
            return await embeds.warn(ctx, "You have **no family** to leave")

        view = ConfirmView(author_id=ctx.author.id, timeout=30.0)
        prompt = await embeds.warn(
            ctx,
            f"Leave **{len(parents)}** parent{'s' if len(parents) != 1 else ''} and "
            f"**{len(children)}** child{'ren' if len(children) != 1 else ''}? "
            f"your marriage stays",
            view=view,
        )
        view.message = prompt
        await view.wait()

        if not view.value:
            return await embeds.warn(ctx, "**Cancelled**, your family is intact", message=prompt)

        removed = await self.db.abandon(ctx.author.id)
        await embeds.default(
            ctx,
            f"{emote.heartbreak} you left your family, **{removed}** tie{'s' if removed != 1 else ''} cut",
            message=prompt,
        )

    # -------------------------------------------------------------------- reads
    @family.command(
        name="relationship",
        description="Show how you are related to someone",
        syntax="/family relationship (user)",
        example="/family relationship @user",
        bot="none",
    )
    @commands.guild_only()
    @app_commands.describe(user="The user to check your relationship with")
    async def relationship(self, ctx: commands.Context, user: discord.User) -> None:
        target = user

        if target.id == ctx.author.id:
            return await embeds.warn(ctx, "That is **you**")

        relation = await self._relation_between(ctx.author.id, target.id)
        name = self._name(target)

        if not relation:
            return await embeds.warn(ctx, f"You and **{name}** are **not related**")

        await embeds.default(ctx, f"{emote.family} **{name}** is your **{relation.label}**")

    @family.command(
        name="parent",
        description="Show someone's parents",
        syntax="/family parent [user]",
        example="/family parent @user",
        bot="none",
    )
    @commands.guild_only()
    @app_commands.describe(user="The user to check (defaults to you)")
    async def parent(self, ctx: commands.Context, user: discord.User | None = None) -> None:
        target = user or ctx.author

        mine = target.id == ctx.author.id
        await self._list_relatives(
            ctx,
            await self.db.get_parents(target.id),
            whose="your" if mine else f"**{self._name(target)}**'s",
            noun="parent",
            plural="parents",
            empty=f"{'you have' if mine else f'**{self._name(target)}** has'} **no parents**",
        )

    @family.command(
        name="children",
        description="Show someone's children",
        syntax="/family children [user]",
        example="/family children @user",
        bot="none",
    )
    @commands.guild_only()
    @app_commands.describe(user="The user to check (defaults to you)")
    async def children(self, ctx: commands.Context, user: discord.User | None = None) -> None:
        target = user or ctx.author

        mine = target.id == ctx.author.id
        await self._list_relatives(
            ctx,
            await self.db.get_children(target.id),
            whose="your" if mine else f"**{self._name(target)}**'s",
            noun="child",
            plural="children",
            empty=f"{'you have' if mine else f'**{self._name(target)}** has'} **no children**",
            cap=MAX_CHILDREN,
        )

    @family.command(
        name="siblings",
        description="Show someone's siblings, step-siblings included",
        syntax="/family siblings [user]",
        example="/family siblings @user",
        bot="none",
    )
    @commands.guild_only()
    @app_commands.describe(user="The user to check (defaults to you)")
    async def siblings(self, ctx: commands.Context, user: discord.User | None = None) -> None:
        target = user or ctx.author

        blood, step = await self.db.get_siblings(target.id)
        found = blood + step

        mine = target.id == ctx.author.id
        await self._list_relatives(
            ctx,
            found,
            whose="your" if mine else f"**{self._name(target)}**'s",
            noun="sibling",
            plural="siblings",
            empty=f"{'you have' if mine else f'**{self._name(target)}** has'} **no siblings**",
        )

    # -------------------------------------------------------------------- tree
    @family.command(
        name="tree",
        description="Draw someone's family tree",
        syntax="/family tree [user] [format]",
        example="/family tree @user cards",
        bot="attach_files",
    )
    @commands.guild_only()
    @app_commands.describe(
        user="The user whose family tree to draw (defaults to you)",
        format="Layout format: Auto picks Cards for big families, Tree for small ones",
    )
    @app_commands.choices(
        format=[
            app_commands.Choice(name="Auto (best for family size)", value="auto"),
            app_commands.Choice(name="Cards (best for big families)", value="cards"),
            app_commands.Choice(name="Tree (classic wide)", value="tree"),
            app_commands.Choice(name="Close Family (nearby only)", value="focus"),
            app_commands.Choice(name="Text (instant list)", value="text"),
        ]
    )
    async def tree(
        self,
        ctx: commands.Context,
        user: discord.User | None = None,
        format: str = "auto",
    ) -> None:
        target = user or ctx.author
        chosen = (format or "auto").lower().strip()
        if chosen not in ("auto", "cards", "tree", "focus", "text"):
            chosen = "auto"

        graph = await self.db.load_graph(target.id)
        if not graph.has_family(target.id):
            subject = "you have" if target.id == ctx.author.id else f"**{self._name(target)}** has"
            return await embeds.warn(
                ctx,
                f"{subject} **no family** yet, marry or adopt someone",
            )

        if ctx.interaction and not ctx.interaction.response.is_done():
            await ctx.defer()

        people = graph.people | {target.id}
        note = "-# only the closest relatives fit, this family is larger" if graph.truncated else None

        if chosen == "text":
            names, _ = await self._names_and_avatars(ctx, people, fetch_avatars=False)
            embed = await self._build_text_tree_embed(ctx, graph, target, names)
            view = FamilyTreeView(self, ctx, graph, target, names, None, "text", note, embed=embed)
            view.message = await ctx.send(view=view)
            return

        names, avatars = await self._names_and_avatars(ctx, people, fetch_avatars=True)

        resolved_fmt = pick_avatar_format(graph, target.id, names) if chosen == "auto" else chosen
        tree_style = {
            "cards": "avatar_cards",
            "tree": "avatar",
            "focus": "avatar_focus",
        }[resolved_fmt]

        file = await render_family_tree(
            graph,
            target.id,
            names,
            theme=LIGHT,
            orientation=TALL,
            tree_style=tree_style,
            avatars=avatars,
        )

        view = FamilyTreeView(self, ctx, graph, target, names, avatars, resolved_fmt, note, file=file)
        view.message = await ctx.send(file=file, view=view)


async def setup(bot: commands.Bot) -> None:
    from utils import slash

    cog = Family(bot)
    slash.merge_group(bot, cog, "family")
    await bot.add_cog(cog)
