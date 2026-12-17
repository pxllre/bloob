import logging
import math
import time
from datetime import timedelta
from typing import Literal

import discord
import embeds.embed as embeds
from commands.security.overview import FilterPanel, FilterTypePanel, MenuForm, NameFilterPanel, open_panel
from discord import app_commands
from discord.ext import commands
from embeds.views import not_for_you
from handlers.permission import bot_missing
from services import filter as filters
from services import logs
from utils.constants import emote
from utils.duration import parse_duration
from utils.setup import hybrid

log = logging.getLogger(__name__)

FILTER_EXEMPT_ROLE_NAME = "bloob filter exempt"
PAGE_SIZE = 10
WORDS_TTL = 600

TYPE_CHOICES = [app_commands.Choice(name=t.name, value=t.key) for t in filters.TYPES.values()]
PUNISHMENT_CHOICES = [app_commands.Choice(name=name, value=key) for key, name in filters.PUNISHMENTS.items()]


class FilterWordMenu(discord.ui.LayoutView):
    """bleed's filtered words menu: the words, ten to a page, with Add and Remove."""

    def __init__(self, cog: "Filter", guild: discord.Guild, author_id: int) -> None:
        super().__init__(timeout=300)
        self.cog = cog
        self.guild = guild
        self.author_id = author_id
        self.page = 0
        self.words: list[str] = []
        # Called after Add or Remove, e.g. to redraw the Filter panel the menu was opened from.
        self.on_change = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await not_for_you(interaction, "menu")
            return False
        return True

    async def load(self) -> "FilterWordMenu":
        rules = await filters.bloob_rules(self.guild)
        rule = rules.get("words")
        self.words = sorted(rule.trigger.keyword_filter) if rule else []
        self.render()
        return self

    def render(self) -> None:
        pages = max(1, math.ceil(len(self.words) / PAGE_SIZE))
        self.page = min(self.page, pages - 1)
        page = f" • Page {self.page + 1}/{pages}" if pages > 1 else ""
        heading = f"### {emote.bloob} Filtered Words\n-# {len(self.words)}/{filters.MAX_WORDS} words{page}"
        start = self.page * PAGE_SIZE
        lines = [f"`{n}` {word}" for n, word in enumerate(self.words[start : start + PAGE_SIZE], start + 1)]

        def button(callback, *, label=None, emoji=None, disabled=False):
            item = discord.ui.Button(label=label, emoji=emoji, style=discord.ButtonStyle.secondary, disabled=disabled)
            item.callback = callback
            return item

        children = [discord.ui.TextDisplay(heading), discord.ui.Separator()]
        if lines:
            children += [discord.ui.TextDisplay("\n".join(lines)), discord.ui.Separator()]
        children.append(
            discord.ui.ActionRow(
                button(self.prev, emoji=emote.nav_left, disabled=pages <= 1),
                button(self.add, label="Add"),
                button(self.remove, label="Remove", disabled=not self.words),
                button(self.next, emoji=emote.nav_right, disabled=pages <= 1),
            )
        )
        self.clear_items()
        self.add_item(discord.ui.Container(*children))

    async def turn(self, interaction: discord.Interaction, step: int) -> None:
        pages = max(1, math.ceil(len(self.words) / PAGE_SIZE))
        self.page = (self.page + step) % pages
        self.render()
        await interaction.response.edit_message(view=self)

    async def prev(self, interaction: discord.Interaction) -> None:
        await self.turn(interaction, -1)

    async def next(self, interaction: discord.Interaction) -> None:
        await self.turn(interaction, 1)

    async def add(self, interaction: discord.Interaction) -> None:
        box = discord.ui.TextInput(max_length=60)

        async def apply() -> str | None:
            return await self.cog.add_word(self.guild, box.value)

        items = [discord.ui.Label(text="Word", description="Messages with it are blocked", component=box)]
        await interaction.response.send_modal(MenuForm(self, "Filter a Word", items, apply))

    async def remove(self, interaction: discord.Interaction) -> None:
        shown = self.words[self.page * PAGE_SIZE :][:PAGE_SIZE]
        menu = discord.ui.Select(
            placeholder="Select a Word...", options=[discord.SelectOption(label=w[:100], value=w) for w in shown]
        )

        async def apply() -> str | None:
            return await self.cog.remove_word(self.guild, menu.values[0])

        items = [discord.ui.Label(text="Word", description="Word to allow again", component=menu)]
        await interaction.response.send_modal(MenuForm(self, "Remove a Filtered Word", items, apply))


class Filter(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        # guild id -> (expires at, plain filtered words), for the Name Filter and autocomplete
        self.words: dict[int, tuple[float, list[str]]] = {}
        # AutoMod rule id -> filter key (None for rules that aren't bloob's)
        self.rule_keys: dict[int, str | None] = {}

    async def cog_check(self, ctx: commands.Context) -> bool:
        if not ctx.guild:
            await embeds.warn(ctx, "Filter commands can only be used in a **server**")
            return False
        return True

    # ------------------------------------------------------------------
    # Words
    # ------------------------------------------------------------------

    async def cached_words(self, guild: discord.Guild) -> list[str]:
        cached = self.words.get(guild.id)
        if cached and cached[0] > time.monotonic():
            return cached[1]
        try:
            rules = await filters.bloob_rules(guild)
        except discord.HTTPException:
            return cached[1] if cached else []
        words = filters.keyword_words(rules.get("words"))
        self.words[guild.id] = (time.monotonic() + WORDS_TTL, words)
        return words

    async def edit_words(self, guild: discord.Guild, change) -> str | None:
        """Apply ``change(words) -> words or reason`` to the word rule, making it if needed."""
        try:
            rules = await filters.bloob_rules(guild)
        except discord.Forbidden:
            return bot_missing("manage_guild", guild=guild, action="edit the filtered words")
        rule = rules.get("words")
        current = list(rule.trigger.keyword_filter) if rule else []
        result = change(current)
        if isinstance(result, str):
            return result
        try:
            if rule is None:
                await guild.create_automod_rule(
                    name=filters.WORD_RULE,
                    event_type=discord.AutoModRuleEventType.message_send,
                    trigger=filters.trigger(filters.TYPES["words"], None, result),
                    actions=[discord.AutoModRuleAction(type=discord.AutoModRuleActionType.block_message)],
                    enabled=True,
                    reason="bloob word filter",
                )
            else:
                await rule.edit(trigger=filters.trigger(filters.TYPES["words"], None, result))
        except discord.HTTPException as error:
            return filters.refused(error)
        self.words.pop(guild.id, None)
        return None

    async def add_word(self, guild: discord.Guild, word: str) -> str | None:
        word = (word or "").lower().strip()
        if not word:
            return "Provide a **word** to filter"
        if len(word) > 60:
            return "Words can be up to **60 characters**"

        def change(words: list[str]):
            if word in words:
                return f"**{word}** is already filtered"
            if len(words) >= filters.MAX_WORDS:
                return f"You can filter up to **{filters.MAX_WORDS} words**"
            return [*words, word]

        return await self.edit_words(guild, change)

    async def remove_word(self, guild: discord.Guild, word: str) -> str | None:
        word = (word or "").lower().strip()

        def change(words: list[str]):
            if word not in words:
                return f"**{word}** isn't filtered"
            return [w for w in words if w != word]

        return await self.edit_words(guild, change)

    @hybrid.group(
        name="filter",
        description="Block words, invites, links, spam and more with Discord AutoMod",
        syntax="{prefix}filter (subcommand)",
        example="{prefix}filter word add badword",
        permission="manage_guild",
        bot="none",
        invoke_without_command=True,
    )
    async def filter(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="filter")

    @filter.group(
        name="word",
        description="Manage filtered words",
        syntax="{prefix}filter word (subcommand)",
        example="{prefix}filter word add badword",
        permission="manage_guild",
        bot="none",
        invoke_without_command=True,
    )
    async def filter_word(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="filter word")

    @filter_word.command(
        name="add",
        description="Add a filtered word",
        syntax="{prefix}filter word add (word)",
        example="{prefix}filter word add badword",
        permission="manage_guild",
        bot="manage_guild",
        extras={"legacy_name": "filter add"},
    )
    @app_commands.describe(word="Word to block, up to 60 characters (* is a wildcard)")
    async def filter_word_add(self, ctx: commands.Context, *, word: str):
        error = await self.add_word(ctx.guild, word)
        if error:
            return await embeds.warn(ctx, error)
        return await embeds.success(ctx, f"Added **{word.lower().strip()}** to the filtered words")

    @filter_word.command(
        name="remove",
        description="Remove a filtered word",
        syntax="{prefix}filter word remove (word)",
        example="{prefix}filter word remove badword",
        permission="manage_guild",
        bot="manage_guild",
        extras={"legacy_name": "filter remove"},
    )
    @app_commands.describe(word="Filtered word to allow again")
    async def filter_word_remove(self, ctx: commands.Context, *, word: str):
        error = await self.remove_word(ctx.guild, word)
        if error:
            return await embeds.warn(ctx, error)
        return await embeds.success(ctx, f"Removed **{word.lower().strip()}** from the filtered words")

    @filter_word_remove.autocomplete("word")
    async def word_autocomplete(self, interaction: discord.Interaction, current: str):
        words = await self.cached_words(interaction.guild)
        return [app_commands.Choice(name=w[:100], value=w[:100]) for w in words if current.lower() in w][:25]

    @filter_word.command(
        name="menu",
        description="Manage filtered words",
        syntax="{prefix}filter word menu",
        example="{prefix}filter word menu",
        permission="manage_guild",
        bot="manage_guild",
        extras={"legacy_name": "filter list"},
    )
    async def filter_word_menu(self, ctx: commands.Context):
        menu = await FilterWordMenu(self, ctx.guild, ctx.author.id).load()
        await ctx.send(view=menu, allowed_mentions=discord.AllowedMentions.none())

    @filter_word.command(
        name="reset",
        description="Reset all filtered words",
        syntax="{prefix}filter word reset",
        example="{prefix}filter word reset",
        permission="manage_guild",
        bot="manage_guild",
        extras={"legacy_name": "filter reset"},
    )
    async def filter_word_reset(self, ctx: commands.Context):
        rules = await filters.bloob_rules(ctx.guild)
        rule = rules.get("words")
        if rule is None or not rule.trigger.keyword_filter:
            return await embeds.warn(ctx, "There are no **filtered words** to reset")
        confirmed, message = await embeds.confirm(ctx, f"filtered word ({len(rule.trigger.keyword_filter)})")
        if not confirmed:
            return
        error = await self.edit_words(ctx.guild, lambda words: [])
        if error:
            return await embeds.warn(ctx, error, message=message)
        return await embeds.success(ctx, "Removed every **filtered word**", message=message)

    # ------------------------------------------------------------------
    # Filters
    # ------------------------------------------------------------------

    @filter.command(
        name="set",
        description="Enable or disable a filter",
        syntax="{prefix}filter set (type) (setting) [channel] [threshold] [punishment] [duration]",
        example="{prefix}filter set invites on punishment:timeout duration:10m",
        permission="manage_guild",
        bot="manage_guild",
    )
    @app_commands.describe(
        type="The filter",
        setting="Turn it on or off",
        channel="Only turn it on or off in this channel",
        threshold="How many it takes: mentions, capitals in a row, emoji or spoilers",
        punishment="What happens after a message is blocked",
        duration="How long a timeout lasts, like 10m or 1h (up to 28d)",
    )
    @app_commands.choices(type=TYPE_CHOICES, punishment=PUNISHMENT_CHOICES)
    async def filter_set(
        self,
        ctx: commands.Context,
        type: str,
        setting: Literal["on", "off"],
        channel: discord.TextChannel | None = None,
        threshold: int | None = None,
        punishment: str | None = None,
        duration: str | None = None,
    ):
        ftype = filters.TYPES.get(type)
        if ftype is None:
            return await embeds.warn(ctx, "Pick a **filter** from the list")
        guild = ctx.guild
        data = await self.bot.guildsdb.get(str(guild.id)) or {}
        config = filters.type_config(data, ftype.key)
        changes = {}

        if threshold is not None:
            if not ftype.limit:
                return await embeds.warn(ctx, f"The **{ftype.name}** filter has no threshold")
            low, high, _ = ftype.limit
            if not low <= threshold <= high:
                return await embeds.warn(ctx, f"The **{ftype.name}** threshold goes from **{low}** to **{high}**")
            changes["limit"] = threshold
        if punishment is not None:
            if punishment not in filters.PUNISHMENTS:
                return await embeds.warn(ctx, "Pick a **punishment** from the list")
            perm = filters.PUNISHMENT_PERMS.get(punishment)
            if perm and not getattr(guild.me.guild_permissions, perm):
                return await embeds.warn(ctx, bot_missing(ctx, perm))
            changes["punishment"] = punishment
        if duration is not None:
            if changes.get("punishment", config["punishment"]) != "timeout":
                return await embeds.warn(ctx, "A **duration** is only for the **timeout** punishment")
            delta = parse_duration(duration)
            if delta is None or delta.total_seconds() > filters.MAX_TIMEOUT:
                return await embeds.warn(ctx, "Give a **duration** like `10m`, `1h` or `7d`, up to **28 days**")
            changes["duration"] = int(delta.total_seconds())

        try:
            rules = await filters.bloob_rules(guild)
        except discord.Forbidden:
            return await embeds.warn(ctx, bot_missing(ctx, "manage_guild"))
        rule = rules.get(ftype.key)
        limit = changes.get("limit", config.get("limit"))

        if channel is not None:
            if rule is None or not rule.enabled:
                return await embeds.warn(
                    ctx, f"Turn the **{ftype.name}** filter on first: a channel setting only turns it off there"
                )
            off = set(rule.exempt_channel_ids)
            if setting == "off":
                if channel.id not in off and len(off) >= filters.MAX_OFF_CHANNELS:
                    return await embeds.warn(
                        ctx, f"A filter can be off in up to **{filters.MAX_OFF_CHANNELS}** channels"
                    )
                off.add(channel.id)
            else:
                off.discard(channel.id)
            try:
                await rule.edit(exempt_channels=[discord.Object(c) for c in off], reason="bloob filter channel setting")
            except discord.HTTPException as error:
                return await embeds.warn(ctx, filters.refused(error))
            if "limit" in changes:
                error = await filters.set_limit(rule, ftype.key, limit)
                if error:
                    return await embeds.warn(ctx, error)
        elif setting == "on":
            error = await filters.turn_on(guild, ftype.key, limit, rules)
            if error:
                return await embeds.warn(ctx, error)
        elif rule is not None:
            try:
                await rule.edit(enabled=False, reason="bloob filter turned off")
            except discord.HTTPException as error:
                return await embeds.warn(ctx, filters.refused(error))

        if changes:
            await filters.save_config(self.bot, guild.id, ftype.key, **changes)
        config.update(changes)

        where = f" in {channel.mention}" if channel else ""
        text = f"The **{ftype.name}** filter is **{setting}**{where}"
        if setting == "on" and channel is None:
            details = [filters.punishment_text(config)]
            if ftype.limit:
                details.insert(0, f"threshold {config['limit']}")
            text += f" · {', '.join(details)}"
        return await embeds.success(ctx, text)

    @filter.command(
        name="clear",
        description="Remove a filter's per-channel settings",
        syntax="{prefix}filter clear (type) [channel]",
        example="{prefix}filter clear links #media",
        permission="manage_guild",
        bot="manage_guild",
    )
    @app_commands.describe(type="The filter", channel="Only clear this channel's setting")
    @app_commands.choices(type=TYPE_CHOICES)
    async def filter_clear(self, ctx: commands.Context, type: str, channel: discord.TextChannel | None = None):
        ftype = filters.TYPES.get(type)
        if ftype is None:
            return await embeds.warn(ctx, "Pick a **filter** from the list")
        rules = await filters.bloob_rules(ctx.guild)
        rule = rules.get(ftype.key)
        off = set(rule.exempt_channel_ids) if rule else set()
        if channel is not None:
            if channel.id not in off:
                return await embeds.warn(ctx, f"The **{ftype.name}** filter has no setting for {channel.mention}")
            off.discard(channel.id)
        elif not off:
            return await embeds.warn(ctx, f"The **{ftype.name}** filter has no **per-channel settings**")
        else:
            off = set()
        try:
            await rule.edit(exempt_channels=[discord.Object(c) for c in off], reason="bloob filter channel setting")
        except discord.HTTPException as error:
            return await embeds.warn(ctx, filters.refused(error))
        if channel is not None:
            return await embeds.success(ctx, f"The **{ftype.name}** filter applies in {channel.mention} again")
        return await embeds.success(ctx, f"The **{ftype.name}** filter applies in every channel again")

    @filter.command(
        name="menu",
        description="View your filter settings",
        syntax="{prefix}filter menu [type]",
        example="{prefix}filter menu caps",
        permission="manage_guild",
        bot="manage_guild",
        extras={"legacy_name": "filter overview"},
    )
    @app_commands.describe(type="Open one filter's settings")
    @app_commands.choices(type=TYPE_CHOICES)
    async def filter_overview(self, ctx: commands.Context, type: str | None = None):
        if type is None:
            return await open_panel(ctx, FilterPanel)
        if type not in filters.TYPES:
            return await embeds.warn(ctx, "Pick a **filter** from the list")
        return await open_panel(ctx, FilterTypePanel, ftype=type)

    @filter.command(
        name="exempt",
        description="Exempt a role or member from every filter, or take the exemption back",
        syntax="{prefix}filter exempt (role or member)",
        example="{prefix}filter exempt @moderator",
        permission="manage_guild",
        bot="manage_guild,manage_roles",
    )
    @app_commands.describe(target="Role or member to exempt, or to stop exempting")
    async def filter_exempt(self, ctx: commands.Context, target: discord.Role | discord.Member):
        guild = ctx.guild
        rules = await filters.bloob_rules(guild)
        if not rules:
            return await embeds.warn(ctx, "Turn a **filter** on first with `/filter set`")

        if isinstance(target, discord.Role):
            exempt = all(target.id in rule.exempt_role_ids for rule in rules.values())
            for rule in rules.values():
                roles = set(rule.exempt_role_ids)
                if exempt:
                    roles.discard(target.id)
                elif len(roles) >= filters.MAX_EXEMPT_ROLES:
                    return await embeds.warn(ctx, f"A filter can exempt up to **{filters.MAX_EXEMPT_ROLES} roles**")
                else:
                    roles.add(target.id)
                try:
                    await rule.edit(exempt_roles=[discord.Object(r) for r in roles])
                except discord.HTTPException as error:
                    return await embeds.warn(ctx, filters.refused(error))
            if exempt:
                return await embeds.success(ctx, f"{target.mention} isn't exempt from the filters anymore")
            return await embeds.success(ctx, f"{target.mention} is exempt from every filter")

        if not isinstance(target, discord.Member):
            return await embeds.warn(ctx, "That member isn't in this server")
        if not await self.bot.perms.checkhierarchy(ctx, target, "exempt from the filter"):
            return
        gid = str(guild.id)
        data = await self.bot.guildsdb.get(gid) or {}
        raw = data.get("filter_exempt_users") or []
        exempt_users = [int(u) for u in raw] if isinstance(raw, list) else []
        role = await self.exempt_role(guild, data)
        if role is None:
            return await embeds.warn(ctx, bot_missing(ctx, "manage_roles"))
        if role >= guild.me.top_role:
            return await embeds.warn(ctx, "The **filter exempt** role is higher than my top role, so I can't give it")

        try:
            if target.id in exempt_users:
                await target.remove_roles(role, reason=f"Filter exemption removed by {ctx.author}")
                exempt_users.remove(target.id)
                await self.bot.guildsdb.update(gid, filter_exempt_users=exempt_users)
                return await embeds.success(ctx, f"{target.mention} isn't exempt from the filters anymore")
            for rule in rules.values():
                roles = set(rule.exempt_role_ids)
                if role.id not in roles:
                    if len(roles) >= filters.MAX_EXEMPT_ROLES:
                        return await embeds.warn(ctx, f"A filter can exempt up to **{filters.MAX_EXEMPT_ROLES} roles**")
                    await rule.edit(exempt_roles=[discord.Object(r) for r in roles | {role.id}])
            await target.add_roles(role, reason=f"Filter exemption added by {ctx.author}")
        except discord.Forbidden:
            return await embeds.warn(ctx, bot_missing(ctx, "manage_roles"))
        except discord.HTTPException as error:
            return await embeds.warn(ctx, filters.refused(error))
        exempt_users.append(target.id)
        await self.bot.guildsdb.update(gid, filter_exempt_users=exempt_users)
        return await embeds.success(ctx, f"{target.mention} is exempt from every filter")

    async def exempt_role(self, guild: discord.Guild, data: dict) -> discord.Role | None:
        role_id = data.get("filter_exempt_role_id")
        role = guild.get_role(int(role_id)) if role_id else None
        role = role or discord.utils.get(guild.roles, name=FILTER_EXEMPT_ROLE_NAME)
        if role is None:
            try:
                role = await guild.create_role(name=FILTER_EXEMPT_ROLE_NAME, reason="bloob filter exemptions")
            except discord.HTTPException:
                return None
        if str(role.id) != str(role_id):
            await self.bot.guildsdb.update(str(guild.id), filter_exempt_role_id=role.id)
        return role

    # ------------------------------------------------------------------
    # Points
    # ------------------------------------------------------------------

    @filter.group(
        name="strikes",
        aliases=["points"],
        description="View or remove members' filter strikes",
        syntax="{prefix}filter strikes (subcommand)",
        example="{prefix}filter strikes member @bob",
        permission="manage_guild",
        bot="none",
        invoke_without_command=True,
    )
    async def filter_points(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="filter strikes")

    @filter_points.command(
        name="member",
        description="View a member's strikes",
        syntax="{prefix}filter strikes member (member)",
        example="{prefix}filter strikes member @bob",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(member="Member to look up")
    async def filter_points_member(self, ctx: commands.Context, member: discord.Member):
        expire = filters.strike_config(await self.bot.guildsdb.get(str(ctx.guild.id)) or {})["expire"]
        strikes = await filters.get_points(self.bot, ctx.guild.id, member.id, expire)
        if not strikes:
            return await embeds.info(ctx, f"{member.mention} has no **filter strikes**")
        return await embeds.info(ctx, f"{member.mention} has **{strikes}** filter strike{'s' if strikes != 1 else ''}")

    @filter_points.command(
        name="clear",
        description="Remove a member's strikes",
        syntax="{prefix}filter strikes clear (member) [amount]",
        example="{prefix}filter strikes clear @bob 2",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(member="Member to clear", amount="How many strikes to remove, leave empty for all")
    async def filter_points_clear(
        self, ctx: commands.Context, member: discord.Member, amount: app_commands.Range[int, 1, 100000] | None = None
    ):
        expire = filters.strike_config(await self.bot.guildsdb.get(str(ctx.guild.id)) or {})["expire"]
        if not await filters.get_points(self.bot, ctx.guild.id, member.id, expire):
            return await embeds.warn(ctx, f"{member.mention} has no **filter strikes**")
        left = await filters.clear_points(self.bot, ctx.guild.id, member.id, amount)
        if left:
            return await embeds.success(
                ctx, f"{member.mention} has **{left}** filter strike{'s' if left != 1 else ''} left"
            )
        return await embeds.success(ctx, f"Cleared {member.mention}'s **filter strikes**")

    async def rule_key(self, execution: discord.AutoModAction) -> str | None:
        if execution.rule_id not in self.rule_keys:
            try:
                rule = await execution.fetch_rule()
            except discord.HTTPException:
                return None
            self.rule_keys[execution.rule_id] = filters.RULE_TYPES.get(rule.name)
        return self.rule_keys[execution.rule_id]

    @commands.Cog.listener()
    async def on_automod_action(self, execution: discord.AutoModAction):
        # A rule with several actions fires once per action; bloob's rules only block.
        if execution.action.type != discord.AutoModRuleActionType.block_message:
            return
        key = await self.rule_key(execution)
        if key is None:
            return
        guild = execution.guild
        data = await self.bot.guildsdb.get(str(guild.id)) or {}
        level = None
        strikes = filters.strike_config(data)
        if strikes["enabled"]:
            try:
                before, after = await filters.add_point(self.bot, guild.id, execution.user_id, strikes)
                level = filters.strike_level(strikes, before, after)
            except Exception:
                log.exception("filter strike failed")

        config = filters.type_config(data, key)
        name = filters.TYPES[key].name
        if config["punishment"] == "delete" and level is None:
            return
        member = execution.member
        if member is None:
            try:
                member = await guild.fetch_member(execution.user_id)
            except discord.HTTPException:
                return
        if member.id == guild.owner_id or member.top_role >= guild.me.top_role:
            return
        if config["punishment"] != "delete":
            await self.punish(
                guild, member, config["punishment"], config.get("duration"), f"{name} filter", f"the **{name}** filter"
            )
        if level is not None:
            at = level["at"]
            await self.punish(
                guild,
                member,
                level.get("action"),
                level.get("duration"),
                f"{at} filter strikes",
                f"reaching **{at}** filter strikes",
            )

    async def punish(
        self, guild: discord.Guild, member: discord.Member, action: str, duration, reason: str, by: str
    ) -> None:
        try:
            if action == "timeout":
                seconds = min(int(duration or filters.DEFAULT_TIMEOUT), filters.MAX_TIMEOUT)
                await member.timeout(timedelta(seconds=seconds), reason=reason)
            elif action == "kick":
                await member.kick(reason=reason)
            elif action == "ban":
                await guild.ban(member, reason=reason, delete_message_seconds=0)
            else:
                return
        except discord.HTTPException:
            return
        done = {"timeout": "timed out", "kick": "kicked", "ban": "banned"}[action]
        await logs.post(
            self.bot,
            guild,
            "filter_punish",
            "Member Punished",
            f"{member.mention} was **{done}** by {by}",
            user_id=member.id,
            members=[member],
        )

    # ------------------------------------------------------------------
    # Name Filter
    # ------------------------------------------------------------------

    @filter.group(
        name="names",
        description="Rename members with filtered words or hoisting characters in their name",
        syntax="{prefix}filter names (subcommand)",
        example="{prefix}filter names menu",
        permission="manage_nicknames",
        bot="none",
        invoke_without_command=True,
    )
    async def filter_names(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="filter names")

    @filter_names.command(
        name="menu",
        description="View the Name Filter settings",
        syntax="{prefix}filter names menu",
        example="{prefix}filter names menu",
        permission="manage_nicknames",
        bot="none",
        extras={"legacy_name": "filter names config"},
    )
    async def filter_names_config(self, ctx: commands.Context):
        return await open_panel(ctx, NameFilterPanel)

    @filter_names.command(
        name="cleanup",
        description="Clean all member names",
        syntax="{prefix}filter names cleanup",
        example="{prefix}filter names cleanup",
        permission="manage_nicknames",
        bot="manage_nicknames",
    )
    async def filter_names_cleanup(self, ctx: commands.Context):
        data = await self.bot.guildsdb.get(str(ctx.guild.id)) or {}
        config = filters.name_config(data)
        if not config["words"] and not config["dehoist"]:
            return await embeds.warn(ctx, "Turn on **Filtered Words** or **Dehoist** in `/filter names menu` first")
        await ctx.defer()
        words = await self.cached_words(ctx.guild)
        renamed = skipped = 0
        for member in list(ctx.guild.members):
            outcome = await self.clean_member(member, words, config)
            if outcome is True:
                renamed += 1
            elif outcome is False:
                skipped += 1
        if not renamed and not skipped:
            return await embeds.warn(ctx, "No member names need cleaning")
        text = f"Renamed **{renamed}** member{'s' if renamed != 1 else ''}"
        if skipped:
            text += f", couldn't rename **{skipped}** (above my role or the owner)"
        return await embeds.success(ctx, text)

    async def clean_member(self, member: discord.Member, words: list[str], config: dict) -> bool | None:
        """Rename ``member`` if their name needs it. True renamed, False couldn't, None fine as is."""
        if member.bot:
            return None
        name = filters.clean_name(member.display_name, words, config)
        if name is None or name == member.display_name:
            return None
        guild = member.guild
        if member.id == guild.owner_id or member.top_role >= guild.me.top_role:
            return False
        # A forced nickname wins: renaming it would fight forcenickname forever.
        if await self.bot.guildsdb.get_forcenick(str(guild.id), str(member.id)):
            return None
        before = member.display_name
        try:
            await member.edit(nick=name, reason="Name Filter")
        except discord.HTTPException:
            return False
        await logs.post(
            self.bot,
            guild,
            "filter_name",
            "Name Filtered",
            f"{member.mention} renamed from **{discord.utils.escape_markdown(before)}** "
            f"to **{discord.utils.escape_markdown(name)}**",
            user_id=member.id,
            members=[member],
        )
        return True

    async def check_name(self, member: discord.Member) -> None:
        if member.bot or not member.guild.me.guild_permissions.manage_nicknames:
            return
        data = await self.bot.guildsdb.get(str(member.guild.id)) or {}
        config = filters.name_config(data)
        if not config["enabled"]:
            return
        words = await self.cached_words(member.guild) if config["words"] else []
        await self.clean_member(member, words, config)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        await self.check_name(member)

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        if before.display_name != after.display_name:
            await self.check_name(after)

    @commands.Cog.listener()
    async def on_user_update(self, before: discord.User, after: discord.User):
        if before.name == after.name and before.global_name == after.global_name:
            return
        for guild in after.mutual_guilds:
            member = guild.get_member(after.id)
            if member is not None and member.nick is None:
                await self.check_name(member)


async def setup(bot: commands.Bot):
    await bot.add_cog(Filter(bot))
