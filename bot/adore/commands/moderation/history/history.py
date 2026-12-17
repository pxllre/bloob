import math
import re

import discord
import embeds.embed as embeds
from database.models._sql import decode_json
from discord import app_commands
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from embeds.views import not_for_you
from events.logs import add_proof, case_messages, proof_media, remove_proof, warn
from services import logs
from utils import slash
from utils.constants import emote
from utils.setup import hybrid

MESSAGE_LINK = re.compile(r"channels/\d+/(\d+)/(\d+)")


NOTES_PAGE = 5


def _button(callback, *, label=None, emoji=None, disabled=False) -> discord.ui.Button:
    item = discord.ui.Button(label=label, emoji=emoji, style=discord.ButtonStyle.secondary, disabled=disabled)
    item.callback = callback
    return item


class Form(discord.ui.Modal):
    """Pop-up form for a menu's Add and Remove; ``apply`` returns a reason when it can't be done."""

    def __init__(self, menu, title: str, items: list[discord.ui.Item], apply) -> None:
        super().__init__(title=title, timeout=300)
        self.menu = menu
        self.apply = apply
        for item in items:
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not interaction.response.is_done():
            await interaction.response.defer()
        error = await self.apply(interaction)
        if error:
            await warn(interaction, error)
            return
        await self.menu.load()
        await interaction.edit_original_response(view=self.menu)


class Menu(discord.ui.LayoutView):
    def __init__(self, bot, guild: discord.Guild, author_id: int) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.guild = guild
        self.author_id = author_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await not_for_you(interaction, "menu")
            return False
        return True


async def note_logged(bot, guild, event: str, note_id, user_id: int, author, text: str = "") -> None:
    added = event == "case_note_add"
    line = f"Note `#{note_id}` on <@{user_id}> {'added' if added else 'removed'} by {author.mention}"
    body = f"{line}\n>>> {logs.clip(text)}" if text else line
    await logs.post(bot, guild, event, "Note Added" if added else "Note Removed", body, user_id=author.id)


class NotesMenu(Menu):
    """bleed's notes menu: a member's notes (or the whole server's), five to a page, with Add and Remove."""

    def __init__(self, bot, guild: discord.Guild, author_id: int, member: discord.abc.User | None) -> None:
        super().__init__(bot, guild, author_id)
        self.member = member
        self.notes: list[dict] = []
        self.page = 0

    async def load(self) -> "NotesMenu":
        self.notes = await self.bot.guildsdb.get_notes(str(self.guild.id), self.member.id if self.member else None)
        self.render()
        return self

    def render(self) -> None:
        pages = max(1, math.ceil(len(self.notes) / NOTES_PAGE))
        self.page = min(self.page, pages - 1)
        name = f" for {discord.utils.escape_markdown(self.member.name)}" if self.member else ""
        count = f"{len(self.notes)} note{'s' if len(self.notes) != 1 else ''}"
        page = f" • Page {self.page + 1}/{pages}" if pages > 1 else ""
        children = [discord.ui.TextDisplay(f"### {emote.bloob} Notes{name}\n-# {count}{page}"), discord.ui.Separator()]
        lines = []
        for note in self.notes[self.page * NOTES_PAGE :][:NOTES_PAGE]:
            who = "" if self.member else f"<@{note['user_id']}> · "
            when = f"<t:{int(note['created_at'].timestamp())}:R>"
            lines.append(f"`#{note['id']}` {note['note']}\n-# {who}by <@{note['author_id']}> {when}")
        if lines:
            children += [discord.ui.TextDisplay("\n".join(lines)), discord.ui.Separator()]
        children.append(
            discord.ui.ActionRow(
                _button(self.prev, emoji=emote.nav_left, disabled=pages <= 1),
                _button(self.add, label="Add"),
                _button(self.remove, label="Remove", disabled=not self.notes),
                _button(self.next, emoji=emote.nav_right, disabled=pages <= 1),
            )
        )
        self.clear_items()
        self.add_item(discord.ui.Container(*children))

    async def prev(self, interaction: discord.Interaction) -> None:
        self.page = (self.page - 1) % max(1, math.ceil(len(self.notes) / NOTES_PAGE))
        self.render()
        await interaction.response.edit_message(view=self)

    async def next(self, interaction: discord.Interaction) -> None:
        self.page = (self.page + 1) % max(1, math.ceil(len(self.notes) / NOTES_PAGE))
        self.render()
        await interaction.response.edit_message(view=self)

    async def add(self, interaction: discord.Interaction) -> None:
        member = discord.ui.UserSelect(
            placeholder="Select a Member...",
            default_values=[discord.SelectDefaultValue(id=self.member.id, type=discord.SelectDefaultValueType.user)]
            if self.member
            else [],
        )
        box = discord.ui.TextInput(style=discord.TextStyle.paragraph, max_length=1000)

        async def apply(submit: discord.Interaction) -> str | None:
            target = member.values[0]
            note_id = await self.bot.guildsdb.add_note(str(self.guild.id), target.id, submit.user.id, box.value.strip())
            await note_logged(self.bot, self.guild, "case_note_add", note_id, target.id, submit.user, box.value.strip())
            return None

        items = [
            discord.ui.Label(text="Member", description="Who the note is about", component=member),
            discord.ui.Label(text="Note", description="Only moderators can see it", component=box),
        ]
        await interaction.response.send_modal(Form(self, "New Note", items, apply))

    async def remove(self, interaction: discord.Interaction) -> None:
        shown = self.notes[self.page * NOTES_PAGE :][:NOTES_PAGE]
        menu = discord.ui.Select(
            placeholder="Select a Note...",
            options=[
                discord.SelectOption(label=f"#{note['id']} {note['note']}"[:100], value=str(note["id"]))
                for note in shown
            ],
        )

        async def apply(submit: discord.Interaction) -> str | None:
            note = next(n for n in shown if str(n["id"]) == menu.values[0])
            await self.bot.guildsdb.remove_note(str(self.guild.id), note["user_id"], note["id"])
            await note_logged(self.bot, self.guild, "case_note_remove", note["id"], note["user_id"], submit.user)
            return None

        items = [discord.ui.Label(text="Note", description="Note to remove", component=menu)]
        await interaction.response.send_modal(Form(self, "Remove a Note", items, apply))


class ProofMenu(Menu):
    """The pictures and files on a case's mod log card, with Add and Remove."""

    def __init__(self, bot, guild: discord.Guild, author_id: int, case: dict) -> None:
        super().__init__(bot, guild, author_id)
        self.case = case
        self.media: list[tuple[str, str, bool]] = []

    async def load(self) -> "ProofMenu":
        cards = await case_messages(self.bot, self.guild, self.case)
        self.media = proof_media(cards[0][2]) if cards else []
        self.render()
        return self

    def render(self) -> None:
        count = f"{len(self.media)} attachment{'s' if len(self.media) != 1 else ''}"
        children = [
            discord.ui.TextDisplay(f"### {emote.bloob} Proof for Case #{self.case['case_id']}\n-# {count}"),
            discord.ui.Separator(),
        ]
        if self.media:
            pictures = [url for url, _, in_gallery in self.media if in_gallery]
            if pictures:
                children.append(discord.ui.MediaGallery(*(discord.MediaGalleryItem(url) for url in pictures[:10])))
            lines = [f"`{number}` [{name}]({url})" for number, (url, name, _) in enumerate(self.media, 1)]
            children += [discord.ui.TextDisplay("\n".join(lines)), discord.ui.Separator()]
        children.append(
            discord.ui.ActionRow(
                _button(self.add, label="Add", disabled=len(self.media) >= 10),
                _button(self.remove, label="Remove", disabled=not self.media),
            )
        )
        self.clear_items()
        self.add_item(discord.ui.Container(*children))

    async def add(self, interaction: discord.Interaction) -> None:
        upload = discord.ui.FileUpload(required=False, min_values=0, max_values=5)
        link = discord.ui.TextInput(required=False, max_length=500)

        async def apply(submit: discord.Interaction) -> str | None:
            links = [link.value.strip()] if link.value.strip() else []
            uploads = [(u.filename, await u.read(), u.content_type) for u in upload.values or []]
            if links and not links[0].startswith("https://"):
                return "The link has to start with **https://**"
            if not uploads and not links:
                return "Add an attachment or a link"
            return await add_proof(self.bot, self.guild, self.case, submit.user, uploads, links)

        items = [
            discord.ui.Label(text="Attachments", description="Screenshots or files that show it", component=upload),
            discord.ui.Label(text="Link", description="Or a link to a picture or video", component=link),
        ]
        await interaction.response.send_modal(Form(self, f"Case #{self.case['case_id']}", items, apply))

    async def remove(self, interaction: discord.Interaction) -> None:
        menu = discord.ui.Select(
            placeholder="Select an Attachment...",
            options=[
                discord.SelectOption(label=f"{number}. {name}"[:100], value=str(number))
                for number, (_, name, _) in enumerate(self.media[:25], 1)
            ],
        )

        async def apply(submit: discord.Interaction) -> str | None:
            return await remove_proof(self.bot, self.guild, self.case, int(menu.values[0]), submit.user)

        items = [discord.ui.Label(text="Attachment", description="Proof to take off the case", component=menu)]
        await interaction.response.send_modal(Form(self, f"Case #{self.case['case_id']}", items, apply))


class History(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.command(
        name="modstats",
        description="View moderation statistics for a moderator",
        syntax="{prefix}modstats (moderator)",
        example="{prefix}modstats bob",
        permission="manage_messages",
        bot="none",
    )
    @app_commands.describe(moderator="Whose moderation stats to view (defaults to you)")
    async def modstats(self, ctx: commands.Context, moderator: discord.Member = None):
        if moderator:
            result = await self.bot.find.member(ctx.guild, moderator)
            if not result.found:
                return await embeds.warn(ctx, result.error)
            moderator = result.result
        else:
            moderator = ctx.author

        guild_id = str(ctx.guild.id)
        await self.bot.guildsdb.reconcile_hardban_cases(guild_id)

        cases = await self.bot.guildsdb.get_cases(guild_id)
        mod_cases = [c for c in cases if c["moderator_id"] == moderator.id]

        if not mod_cases:
            return await embeds.warn(ctx, f"**{moderator.name} has no moderation actions**")

        embed = discord.Embed()
        embed.set_author(name=ctx.author.name)
        embed.title = f"Moderation Statistics for {moderator.name}"

        for period, days in [("7 days", 7), ("14 days", 14), ("All time", None)]:
            counts = self.bot.moderation.count_mod_stats(mod_cases, days)
            lines = [
                f"> **Warned**: {counts['warn']}",
                f"> **Muted**: {counts['mute'] + counts['imute'] + counts['rmute']}",
                f"> **Jailed**: {counts['jail']}",
                f"> **Timed Out**: {counts['timeout']}",
                f"> **Kicked**: {counts['kick']}",
                f"> **Banned**: {counts['ban']}",
                f"> **Hardbanned**: {counts['hardban']}",
                f"> **Softbanned**: {counts['softban']}",
                f"> **Unbanned**: {counts['unban']}",
                f"> **Stripstaff**: {counts['stripstaff']}",
            ]
            embed.add_field(name=period, value="\n".join(lines), inline=True)

        await ctx.send(
            view=layout_view(*embed_items(embed), accent=embed.color.value if embed.color else None),
            allowed_mentions=ALLOWED_MENTIONS,
        )

    @hybrid.command(
        name="modhistory",
        aliases=["mhistory"],
        description="View moderation history for a moderator",
        syntax="{prefix}modhistory (moderator)",
        example="{prefix}modhistory bob",
        permission="manage_messages",
        bot="none",
    )
    @app_commands.describe(moderator="The moderator whose actions to list")
    async def modhistory(self, ctx: commands.Context, moderator: discord.Member):
        result = await self.bot.find.member(ctx.guild, moderator)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        moderator = result.result
        guild_id = str(ctx.guild.id)
        await self.bot.guildsdb.reconcile_hardban_cases(guild_id)

        cases = await self.bot.guildsdb.get_cases(guild_id)
        mod_cases = [c for c in cases if c["moderator_id"] == moderator.id]

        if not mod_cases:
            return await embeds.warn(ctx, f"**{moderator.name} has no moderation history**")

        mod = self.bot.moderation

        def format_case(idx, case):
            target_id = str(case["target_id"])
            target = ctx.guild.get_member(int(target_id))
            target_name = target.name if target else "Unknown"
            reason = case.get("reason") or "No reason provided"
            unix_ts = int(case["created_at"].timestamp())
            return "\n".join(
                [
                    mod.format_case_header(case["case_id"], case["action"]),
                    f"**Punished:** <t:{unix_ts}:f>",
                    f"**Member:** {target_name} (`{target_id}`)",
                    f"**Reason:** {reason}",
                ]
            )

        await embeds.list_paginated(
            ctx,
            mod_cases,
            f"Mod history for {moderator.name}",
            format_case,
            separator="\n\n",
        )

    @hybrid.group(
        name="case",
        aliases=["history", "cases"],
        description="View and manage moderation cases",
        syntax="{prefix}case list (member) (action)",
        example="{prefix}case list bob warn",
        permission="manage_messages",
        bot="none",
        invoke_without_command=True,
        fallback="list",
    )
    @app_commands.describe(member="Whose moderation history to view", action="Only show one kind of action, e.g. ban")
    async def history(self, ctx: commands.Context, member: discord.User, action: str = None):
        result = await self.bot.find.user(ctx, member)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        member = result.result
        guild_id = str(ctx.guild.id)
        await self.bot.guildsdb.reconcile_hardban_cases(guild_id)

        user_cases = await self.bot.guildsdb.get_cases(guild_id, str(member.id))

        if action:
            action_lower = action.lower()
            user_cases = [c for c in user_cases if c["action"].lower() == action_lower]

        if not user_cases:
            filter_text = f" on **{action}**" if action else ""
            return await embeds.warn(ctx, f"**{member.name}** has no punishment history{filter_text}")

        title = f"Punishment History for {member.name}"
        if action:
            title += f" on {self.bot.moderation.format_action(action)}"

        mod = self.bot.moderation

        def format_case(idx, case):
            mod_id = str(case["moderator_id"])
            mod_member = ctx.guild.get_member(int(mod_id))
            mod_name = mod_member.name if mod_member else "Unknown"
            reason = case.get("reason") or "No reason provided"
            unix_ts = int(case["created_at"].timestamp())
            return "\n".join(
                [
                    mod.format_case_header(case["case_id"], case["action"]),
                    f"**Punished:** <t:{unix_ts}:f>",
                    f"**Moderator:** {mod_name} (`{mod_id}`)",
                    f"**Reason:** {reason}",
                ]
            )

        await embeds.list_paginated(
            ctx,
            user_cases,
            title,
            format_case,
            per_page=5,
            entry_noun=("punishment", "punishments"),
            separator="\n\n",
        )

    @history.command(
        name="view",
        description="View a case log for a member",
        syntax="{prefix}case view (case id)",
        example="{prefix}case view 28",
        permission="manage_messages",
        bot="none",
    )
    async def history_view(self, ctx: commands.Context, case_id: int):
        guild_id = str(ctx.guild.id)
        await self.bot.guildsdb.reconcile_hardban_cases(guild_id)

        cases = await self.bot.guildsdb.get_cases(guild_id)
        case = next((c for c in cases if c["case_id"] == case_id), None)
        if not case:
            return await embeds.warn(ctx, f"**Case #{case_id} not found**")

        action = self.bot.moderation.format_action(case["action"])
        target_id = str(case["target_id"])
        target = ctx.guild.get_member(int(target_id)) or await self.bot.fetch_user(int(target_id))
        target_name = target.name if target else "Unknown"
        mod_id = str(case["moderator_id"])
        mod = ctx.guild.get_member(int(mod_id))
        mod_name = mod.name if mod else "Unknown"
        reason = case.get("reason") or "No reason provided"

        embed = discord.Embed()
        embed.set_author(name=ctx.author.name)
        embed.title = f"Case #{case_id} | {action}"
        embed.description = "\n".join(
            [
                f"**Punished:** {target_name} (`{target_id}`)",
                f"**Moderator:** {mod_name} (`{mod_id}`)",
                f"**Reason:** {reason}",
            ]
        )
        await ctx.send(view=layout_view(*embed_items(embed)), allowed_mentions=ALLOWED_MENTIONS)

    @history.command(
        name="remove",
        description="Remove a punishment from a member",
        syntax="{prefix}case remove (case id)",
        example="{prefix}case remove 28",
        permission="administrator",
        bot="none",
    )
    async def history_remove(self, ctx: commands.Context, case_id: int):
        removed = await self.bot.guildsdb.remove_case(str(ctx.guild.id), case_id)
        if not removed:
            return await embeds.warn(ctx, f"**Case #{case_id} not found**")
        await logs.post(
            self.bot,
            ctx.guild,
            "case_remove",
            "Case Removed",
            f"**Case #{case_id}** removed by {ctx.author.mention}",
            user_id=ctx.author.id,
        )
        return await embeds.success(ctx, f"Successfully removed case **#{case_id}**")

    @history.command(
        name="removeall",
        description="Remove all punishments from a member",
        syntax="{prefix}case removeall (member)",
        example="{prefix}case removeall bob",
        permission="administrator",
        bot="none",
    )
    @app_commands.describe(member="Whose cases to delete")
    async def history_removeall(self, ctx: commands.Context, member: discord.User):
        result = await self.bot.find.user(ctx, member)
        if not result.found:
            return await embeds.warn(ctx, result.error)

        member = result.result
        guild_id = str(ctx.guild.id)
        user_id = str(member.id)

        await self.bot.guildsdb.reconcile_hardban_cases(guild_id)

        user_cases = await self.bot.guildsdb.get_cases(guild_id, user_id)

        if not user_cases:
            return await embeds.warn(ctx, f"**{member.name} has no cases** to remove")

        count = len(user_cases)
        confirmed, msg = await embeds.confirm(ctx, f"cases for **{member.name}** ({count})")
        if not confirmed:
            return

        guild_id = str(ctx.guild.id)
        user_id = str(member.id)
        deleted = await self.bot.guildsdb.clear_cases(guild_id, user_id)
        await logs.post(
            self.bot,
            ctx.guild,
            "case_remove_all",
            "All Cases Removed",
            f"**{deleted}** cases for {member.mention} removed by {ctx.author.mention}",
            user_id=ctx.author.id,
        )
        return await embeds.success(
            ctx,
            f"Successfully removed **{deleted}** cases for **{member.name}**",
            message=msg,
        )

    async def find_case(self, ctx: commands.Context, case_id: int | None) -> dict | None:
        """The case ``case_id``, or the server's newest; warns and returns None when there isn't one."""
        guild_id = str(ctx.guild.id)
        if case_id is None:
            case_id = await self.bot.guildsdb.get_latest_case_id(guild_id)
            if case_id is None:
                await embeds.warn(ctx, "This server has **no cases** yet")
                return None
        case = await self.bot.guildsdb.get_case(guild_id, case_id)
        if case is None:
            await embeds.warn(ctx, f"**Case #{case_id} not found**")
        return case

    @history.group(
        name="notes",
        description="Manage notes on members",
        syntax="{prefix}case notes (subcommand)",
        example="{prefix}case notes add bob keeps arguing in #general",
        permission="manage_messages",
        bot="none",
        invoke_without_command=True,
    )
    async def notes(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="case notes")

    @notes.command(
        name="menu",
        description="Manage notes on a member",
        syntax="{prefix}case notes menu [member]",
        example="{prefix}case notes menu bob",
        permission="manage_messages",
        bot="none",
    )
    @app_commands.describe(member="Whose notes to see, leave empty for everyone's")
    async def notes_menu(self, ctx: commands.Context, member: discord.User = None):
        menu = await NotesMenu(self.bot, ctx.guild, ctx.author.id, member).load()
        await ctx.send(view=menu, allowed_mentions=discord.AllowedMentions.none())

    @notes.command(
        name="add",
        description="Add a note for a member",
        syntax="{prefix}case notes add (member) (note)",
        example="{prefix}case notes add bob keeps arguing in #general",
        permission="manage_messages",
        bot="none",
    )
    @app_commands.describe(member="Who the note is about", note="The note, only moderators can see it")
    async def notes_add(self, ctx: commands.Context, member: discord.User, *, note: str):
        note_id = await self.bot.guildsdb.add_note(str(ctx.guild.id), member.id, ctx.author.id, note[:1000])
        await note_logged(self.bot, ctx.guild, "case_note_add", note_id, member.id, ctx.author, note[:1000])
        return await embeds.success(ctx, f"Added note `#{note_id}` for **{member.name}**")

    @notes.command(
        name="remove",
        description="Remove a note for a member",
        syntax="{prefix}case notes remove (member) (id)",
        example="{prefix}case notes remove bob 3",
        permission="manage_messages",
        bot="none",
    )
    @app_commands.describe(member="Who the note is about", id="The note's number, shown as #id")
    async def notes_remove(self, ctx: commands.Context, member: discord.User, id: int):
        if not await self.bot.guildsdb.remove_note(str(ctx.guild.id), member.id, id):
            return await embeds.warn(ctx, f"**{member.name}** has no note `#{id}`")
        await note_logged(self.bot, ctx.guild, "case_note_remove", id, member.id, ctx.author)
        return await embeds.success(ctx, f"Removed note `#{id}` for **{member.name}**")

    @history.group(
        name="proof",
        description="Manage proof on case logs",
        syntax="{prefix}case proof (subcommand)",
        example="{prefix}case proof add https://i.imgur.com/proof.png 28",
        permission="manage_messages",
        bot="none",
        invoke_without_command=True,
    )
    async def proof(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="case proof")

    @proof.command(
        name="menu",
        description="Manage proof for a case log",
        syntax="{prefix}case proof menu [case id]",
        example="{prefix}case proof menu 28",
        permission="manage_messages",
        bot="none",
    )
    @app_commands.describe(case_id="The case, leave empty for the newest")
    async def proof_menu(self, ctx: commands.Context, case_id: int = None):
        case = await self.find_case(ctx, case_id)
        if case is None:
            return
        menu = await ProofMenu(self.bot, ctx.guild, ctx.author.id, case).load()
        await ctx.send(view=menu, allowed_mentions=discord.AllowedMentions.none())

    @proof.command(
        name="add",
        description="Add evidence to a case log and its modlog entry",
        syntax="{prefix}case proof add [media url] [attachment] [case id] [entry]",
        example="{prefix}case proof add https://i.imgur.com/proof.png 28",
        permission="manage_messages",
        bot="none",
    )
    @app_commands.describe(
        media_url="Link to a picture or video",
        attachment="A screenshot or file",
        case_id="The case, leave empty for the newest",
        entry="Link to the case's mod log message, for cases logged before proof was kept",
    )
    async def proof_add(
        self,
        ctx: commands.Context,
        media_url: str = None,
        attachment: discord.Attachment = None,
        case_id: int = None,
        entry: str = None,
    ):
        attachment = attachment or next(iter(ctx.message.attachments), None)
        if not media_url and not attachment:
            return await embeds.warn(ctx, "Provide a **media url** or an **attachment**")
        if media_url and not media_url.startswith("https://"):
            return await embeds.warn(ctx, "The **media url** has to start with **https://**")
        case = await self.find_case(ctx, case_id)
        if case is None:
            return

        if entry:
            match = MESSAGE_LINK.search(entry)
            message = None
            if match:
                destination = ctx.guild.get_channel_or_thread(int(match[1]))
                if destination is not None:
                    webhook, thread = await self.bot.webhooks.resolve(destination, name=logs.WEBHOOK_NAME)
                    if webhook is not None:
                        try:
                            message = await webhook.fetch_message(int(match[2]), thread=thread or discord.utils.MISSING)
                        except discord.HTTPException:
                            message = None
            buttons = [
                getattr(item, "custom_id", None)
                for item in (discord.ui.LayoutView.from_message(message).walk_children() if message else ())
            ]
            if f"modlog:reason:{case['case_id']}" not in buttons:
                return await embeds.warn(ctx, f"That isn't **Case #{case['case_id']}**'s mod log message")
            entries = decode_json(case.get("entries"), []) or []
            if [message.channel.id, message.id] not in entries:
                entries.append([message.channel.id, message.id])
                await self.bot.guildsdb.set_case_entries(str(ctx.guild.id), case["case_id"], entries)
                case["entries"] = entries

        if ctx.interaction is not None:
            await ctx.defer()
        uploads = []
        if attachment:
            if attachment.size > ctx.guild.filesize_limit:
                return await embeds.warn(ctx, "That **attachment** is too big for this server")
            uploads.append((attachment.filename, await attachment.read(), attachment.content_type))
        error = await add_proof(self.bot, ctx.guild, case, ctx.author, uploads, [media_url] if media_url else [])
        if error:
            return await embeds.warn(ctx, error)
        return await embeds.success(ctx, f"Added proof to **Case #{case['case_id']}**")

    @proof.command(
        name="remove",
        description="Remove an attachment from a case log",
        syntax="{prefix}case proof remove (index) [case id]",
        example="{prefix}case proof remove 1 28",
        permission="manage_messages",
        bot="none",
    )
    @app_commands.describe(
        index="The attachment's number in /case proof menu", case_id="The case, leave empty for the newest"
    )
    async def proof_remove(self, ctx: commands.Context, index: int, case_id: int = None):
        case = await self.find_case(ctx, case_id)
        if case is None:
            return
        error = await remove_proof(self.bot, ctx.guild, case, index, ctx.author)
        if error:
            return await embeds.warn(ctx, error)
        return await embeds.success(ctx, f"Removed attachment **{index}** from **Case #{case['case_id']}**")

    @history.command(
        name="recentbans",
        description="View the most recent bans",
        syntax="{prefix}case recentbans",
        example="{prefix}case recentbans",
        permission="ban_members",
        bot="none",
    )
    async def recentbans(self, ctx: commands.Context):
        cases = await self.bot.guildsdb.get_cases(str(ctx.guild.id))
        bans = [c for c in cases if c["action"] in ("ban", "hardban", "softban")][:50]

        def format_ban(idx: int, case: dict) -> str:
            when = f"<t:{int(case['created_at'].timestamp())}:R>"
            return f"`#{case['case_id']}` <@{case['target_id']}> (`{case['target_id']}`) by <@{case['moderator_id']}> {when}"

        return await embeds.list_paginated(
            ctx=ctx,
            items=bans,
            title="Recent Bans",
            formatter=format_ban,
            empty_message="There are **no bans** in this server's cases",
            entry_noun=("ban", "bans"),
        )

    @hybrid.command(
        name="reason",
        description="Update the reason on a case log",
        syntax="{prefix}reason (reason)",
        example="{prefix}reason spamming in chat",
        permission="manage_messages",
        bot="read_message_history",
    )
    async def reason(self, ctx: commands.Context, *, reason: str):
        if not self.bot.guildsdb.pg:
            return await embeds.warn(ctx, "Database connection not available")

        replied_msg = None
        case_id = None
        mod = self.bot.moderation

        if ctx.message.reference:
            try:
                replied_msg = await ctx.channel.fetch_message(ctx.message.reference.message_id)
            except discord.NotFound:
                return await embeds.warn(ctx, "Could not find the replied message")

            if replied_msg.embeds:
                embed = replied_msg.embeds[0]
                if not mod.is_modlog_embed(embed):
                    return await embeds.warn(ctx, "Reply to a **modlog embed** to update its reason")
                case_id = mod.parse_case_id_from_embed(embed)
            elif mod.is_case_card(replied_msg):
                case_id = mod.parse_case_id_from_card(replied_msg)
            else:
                return await embeds.warn(ctx, "Reply to a **modlog embed** to update its reason")
            if case_id is None:
                return await embeds.warn(ctx, "Could not parse case ID from embed")
        else:
            row = await self.bot.guildsdb.pg.fetchrow(
                "SELECT case_id FROM guild_cases WHERE guild_id = $1 ORDER BY case_id DESC LIMIT 1",
                int(ctx.guild.id),
            )
            if not row:
                return await embeds.warn(ctx, "No cases found in this server")
            case_id = row["case_id"]

        result = await self.bot.guildsdb.pg.execute(
            "UPDATE guild_cases SET reason = $1 WHERE case_id = $2 AND guild_id = $3",
            reason,
            case_id,
            int(ctx.guild.id),
        )
        if result == "UPDATE 0":
            return await embeds.warn(ctx, f"**Case #{case_id} not found** in database")

        if replied_msg:
            try:
                if replied_msg.embeds:
                    await replied_msg.edit(embed=mod.update_reason_in_embed(replied_msg.embeds[0], reason))
                else:
                    await replied_msg.edit(view=mod.update_reason_in_card(replied_msg, reason))
            except discord.Forbidden:
                pass

        await logs.post(
            self.bot,
            ctx.guild,
            "case_reason",
            "Reason Edited",
            f"Reason for **Case #{case_id}** changed by {ctx.author.mention}\n>>> {logs.clip(reason)}",
            user_id=ctx.author.id,
        )
        await embeds.success(ctx, f"Updated reason for case **#{case_id}**")


async def setup(bot: commands.Bot):
    cog = History(bot)
    slash.mount(bot, cog, cog.history, {"reason": None})
    slash.mount(bot, cog, "mod", {"modstats": "stats", "modhistory": "history"})
    await bot.add_cog(cog)
