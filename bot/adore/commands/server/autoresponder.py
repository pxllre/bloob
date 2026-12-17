import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from utils import slash
from utils.constants import emote
from utils.setup import hybrid


def _warn(interaction: discord.Interaction, text: str):
    return interaction.response.send_message(view=embeds.interaction_card(text, level="warn"), ephemeral=True)


class ResponseForm(discord.ui.Modal):
    """Add asks for both fields; the edit card's Trigger and Reply rows each ask for one."""

    def __init__(self, entries: list[dict], on_save, entry: dict | None = None, title: str = "Add Autoresponder"):
        super().__init__(title=title)
        self.entries = entries
        self.on_save = on_save
        self.old_trigger = entry["trigger_text"] if entry else None
        self.trigger = discord.ui.TextInput(default=self.old_trigger, max_length=100)
        self.response = discord.ui.TextInput(
            style=discord.TextStyle.paragraph, default=entry["response"] if entry else None, max_length=2000
        )
        if title != "Edit Reply":
            self.add_item(discord.ui.Label(text="Trigger", component=self.trigger))
        if title != "Edit Trigger":
            self.add_item(discord.ui.Label(text="Response", component=self.response))

    async def on_submit(self, interaction: discord.Interaction):
        trigger = self.trigger.value.strip().lower()
        if trigger != self.old_trigger and any(e["trigger_text"] == trigger for e in self.entries):
            return await _warn(interaction, f"`{trigger}` already has an autoresponse")
        await self.on_save(interaction, trigger, self.response.value.strip())


class SelfDestructForm(discord.ui.Modal, title="Self Destruct"):
    def __init__(self, card: "AutoresponderCard"):
        super().__init__()
        self.card = card
        sd = card.entry.get("self_destruct_seconds")
        self.destruct = discord.ui.TextInput(default=str(sd) if sd else None, max_length=2, required=False)
        self.add_item(
            discord.ui.Label(
                text="Self Destruct",
                description="Seconds until each message deletes itself (max 60, min 3)",
                component=self.destruct,
            )
        )

    async def on_submit(self, interaction: discord.Interaction):
        raw = self.destruct.value.strip()
        if raw and not raw.isdigit():
            return await _warn(interaction, "Self Destruct must be a number from 3 to 60")
        await self.card.save(interaction, self_destruct_seconds=max(3, min(int(raw), 60)) if raw else None)


class AllowedForm(discord.ui.Modal, title="Allowed For"):
    def __init__(self, card: "AutoresponderCard"):
        super().__init__()
        self.card = card
        self.channels = discord.ui.ChannelSelect(
            channel_types=[
                discord.ChannelType.text,
                discord.ChannelType.news,
                discord.ChannelType.voice,
                discord.ChannelType.forum,
            ],
            min_values=0,
            max_values=25,
            required=False,
            default_values=[discord.Object(c) for c in card.entry.get("allowed_channel_ids") or []],
        )
        self.add_item(
            discord.ui.Label(text="Allowed Channels", description="Channels to limit it to", component=self.channels)
        )
        self.roles = discord.ui.RoleSelect(
            min_values=0,
            max_values=25,
            required=False,
            default_values=[discord.Object(r) for r in card.entry.get("allowed_role_ids") or []],
        )
        self.add_item(discord.ui.Label(text="Allowed Roles", description="Roles to limit it to", component=self.roles))

    async def on_submit(self, interaction: discord.Interaction):
        await self.card.save(
            interaction,
            allowed_channel_ids=[c.id for c in self.channels.values],
            allowed_role_ids=[r.id for r in self.roles.values],
        )


class AutoresponderCard(discord.ui.LayoutView):
    """Private edit card for one autoresponder, opened from the menu's pencil."""

    def __init__(self, menu: "AutoresponderMenuView", entry: dict):
        super().__init__(timeout=180.0)
        self.menu = menu
        self.entry = entry
        self._render()

    async def save(self, interaction: discord.Interaction, **changes) -> None:
        old_trigger = self.entry["trigger_text"]
        self.entry.update(changes)
        gid = str(self.menu.guild.id)
        if self.entry["trigger_text"] != old_trigger:
            await self.menu.bot.guildsdb.remove_autoresponder(gid, old_trigger)
        fields = {k: v for k, v in self.entry.items() if k not in ("id", "guild_id", "trigger_text", "response")}
        await self.menu.bot.guildsdb.add_autoresponder(
            gid, self.entry["trigger_text"], self.entry["response"], **fields
        )
        self._render()
        await interaction.response.edit_message(view=self)
        await self.menu.reload(select_trigger=self.entry["trigger_text"])
        if self.menu.message:
            try:
                await self.menu.message.edit(view=self.menu)
            except discord.NotFound:
                pass  # the menu was deleted; the card still saved

    def _row(self, text: str, emoji: str, callback) -> discord.ui.Section:
        button = discord.ui.Button(emoji=emoji, style=discord.ButtonStyle.secondary)
        button.callback = callback
        return discord.ui.Section(discord.ui.TextDisplay(text), accessory=button)

    def _toggle(self, label: str, column: str, on: bool, turns_off: str | None = None) -> discord.ui.Section:
        async def flip(interaction: discord.Interaction):
            # Strict is stored inverted, as not_strict, so flipping the column flips the switch either way.
            changes = {column: not self.entry.get(column)}
            if turns_off and changes[column]:
                changes[turns_off] = False
            await self.save(interaction, **changes)

        return self._row(f"**{label}**", emote.toggle_on if on else emote.toggle_off, flip)

    def _render(self) -> None:
        self.clear_items()
        e = self.entry
        raw = e["response"]
        sd = e.get("self_destruct_seconds")
        allowed = [f"<#{c}>" for c in e.get("allowed_channel_ids") or []]
        allowed += [f"<@&{r}>" for r in e.get("allowed_role_ids") or []]

        async def on_save(i: discord.Interaction, trigger: str, response: str):
            await self.save(i, trigger_text=trigger, response=response)

        async def edit_trigger(interaction: discord.Interaction):
            await interaction.response.send_modal(ResponseForm(self.menu.entries, on_save, e, "Edit Trigger"))

        async def edit_reply(interaction: discord.Interaction):
            await interaction.response.send_modal(ResponseForm(self.menu.entries, on_save, e, "Edit Reply"))

        async def edit_destruct(interaction: discord.Interaction):
            await interaction.response.send_modal(SelfDestructForm(self))

        async def edit_allowed(interaction: discord.Interaction):
            await interaction.response.send_modal(AllowedForm(self))

        container = discord.ui.Container(accent_colour=self.menu.accent_colour)
        container.add_item(discord.ui.TextDisplay(f"### {emote.bloob} Autoresponder edit"))
        container.add_item(discord.ui.Separator())
        container.add_item(self._row(f"**Trigger**: `{e['trigger_text']}`", emote.pencil, edit_trigger))
        container.add_item(
            self._row(
                f"**Reply**: {'Embed' if ('{embed}' in raw or '{container}' in raw) else 'Text'}",
                emote.pencil,
                edit_reply,
            )
        )
        container.add_item(
            self._row(
                f"**Self Destruct**: {f'{sd} seconds' if sd else 'Never'}",
                emote.pencil,
                edit_destruct,
            )
        )
        container.add_item(discord.ui.Separator())
        container.add_item(self._toggle("Strict", "not_strict", not e.get("not_strict")))
        container.add_item(
            self._toggle("Reply to Message", "reply_to_trigger", bool(e.get("reply_to_trigger")), "delete_trigger")
        )
        container.add_item(
            self._toggle("Delete Trigger Message", "delete_trigger", bool(e.get("delete_trigger")), "reply_to_trigger")
        )
        container.add_item(discord.ui.Separator())
        container.add_item(
            self._row(f"**Allowed For**: {', '.join(allowed) or 'Everyone'}", emote.pencil, edit_allowed)
        )
        self.add_item(container)


class AutoresponderMenuView(discord.ui.LayoutView):
    """Components v2 menu for a server's autoresponders, one per page."""

    def __init__(
        self,
        bot: commands.Bot,
        guild: discord.Guild,
        author_id: int,
        entries: list[dict],
        accent_colour: int | None = None,
    ):
        super().__init__(timeout=180.0)
        self.bot = bot
        self.guild = guild
        self.author_id = author_id
        self.entries = entries
        self.index = 0
        self.accent_colour = accent_colour
        self.message: discord.Message | None = None
        self._render()

    async def reload(self, select_trigger: str | None = None) -> None:
        self.entries = await self.bot.guildsdb.get_autoresponders(str(self.guild.id))
        if select_trigger is not None:
            for idx, e in enumerate(self.entries):
                if e["trigger_text"] == select_trigger:
                    self.index = idx
                    break
        self.index = max(0, min(self.index, len(self.entries) - 1))
        self._render()

    async def reload_and_edit(self, interaction: discord.Interaction, select_trigger: str | None = None) -> None:
        await self.reload(select_trigger)
        await interaction.response.edit_message(view=self)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await _warn(interaction, "Only the person who opened this menu can use it.")
            return False
        return True

    def _render(self) -> None:
        self.clear_items()
        container = discord.ui.Container(accent_colour=self.accent_colour)

        total = len(self.entries)
        counter = f"{self.index + 1}/{total} autoresponders" if total else "0 autoresponders"
        container.add_item(discord.ui.TextDisplay(f"### {emote.bloob} Autoresponders\n-# {counter}"))
        container.add_item(discord.ui.Separator())

        if total:
            entry = self.entries[self.index]
            raw = entry["response"]
            msg_type = "Embed" if ("{embed}" in raw or "{container}" in raw) else "Text"
            sd = entry.get("self_destruct_seconds")
            options = [
                name
                for name, on in (
                    ("Strict", not entry.get("not_strict")),
                    ("Delete", entry.get("delete_trigger")),
                    ("Reply", entry.get("reply_to_trigger")),
                )
                if on
            ]

            edit_btn = discord.ui.Button(emoji=emote.pencil, style=discord.ButtonStyle.secondary)

            async def _on_edit(interaction: discord.Interaction):
                await interaction.response.send_message(view=AutoresponderCard(self, dict(entry)), ephemeral=True)

            edit_btn.callback = _on_edit

            container.add_item(
                discord.ui.Section(
                    discord.ui.TextDisplay(
                        f"**Trigger**: `{entry['trigger_text']}`\n**Response**: {msg_type}\n"
                        f"**Self Destruct**: {f'{sd}s' if sd else 'Never'}\n"
                        f"**Options**: {', '.join(options) or 'None'}"
                    ),
                    accessory=edit_btn,
                )
            )
        else:
            container.add_item(
                discord.ui.TextDisplay("No autoresponders configured yet. Click **Add** below to create one.")
            )

        container.add_item(discord.ui.Separator())

        prev_btn = discord.ui.Button(emoji=emote.nav_left, style=discord.ButtonStyle.secondary, disabled=total <= 1)
        add_btn = discord.ui.Button(label="Add", style=discord.ButtonStyle.secondary, disabled=total >= 200)
        preview_btn = discord.ui.Button(label="Response", style=discord.ButtonStyle.secondary, disabled=total == 0)
        remove_btn = discord.ui.Button(label="Remove", style=discord.ButtonStyle.secondary, disabled=total == 0)
        next_btn = discord.ui.Button(emoji=emote.nav_right, style=discord.ButtonStyle.secondary, disabled=total <= 1)

        async def _prev(interaction: discord.Interaction):
            self.index = (self.index - 1) % len(self.entries)
            self._render()
            await interaction.response.edit_message(view=self)

        async def _next(interaction: discord.Interaction):
            self.index = (self.index + 1) % len(self.entries)
            self._render()
            await interaction.response.edit_message(view=self)

        async def _added(interaction: discord.Interaction, trigger: str, response: str):
            await self.bot.guildsdb.add_autoresponder(str(self.guild.id), trigger, response)
            await self.reload_and_edit(interaction, select_trigger=trigger)

        async def _add(interaction: discord.Interaction):
            await interaction.response.send_modal(ResponseForm(self.entries, _added))

        async def _preview(interaction: discord.Interaction):
            raw = self.entries[self.index]["response"]
            await interaction.response.send_message(f"```\n{raw[:1900]}\n```", ephemeral=True)

        async def _remove(interaction: discord.Interaction):
            await self.bot.guildsdb.remove_autoresponder(str(self.guild.id), self.entries[self.index]["trigger_text"])
            await self.reload_and_edit(interaction)

        prev_btn.callback = _prev
        add_btn.callback = _add
        preview_btn.callback = _preview
        remove_btn.callback = _remove
        next_btn.callback = _next

        container.add_item(discord.ui.ActionRow(prev_btn, add_btn, preview_btn, remove_btn, next_btn))
        self.add_item(container)


class Autoresponder(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.group(
        name="autoresponder",
        aliases=["ar"],
        description="Manage automatic responses to triggers",
        syntax="{prefix}autoresponder (subcommand)",
        example="{prefix}autoresponder add hello Hi there!",
        permission="manage_guild",
        bot="none",
        invoke_without_command=True,
    )
    async def autoresponder(self, ctx: commands.Context):
        return await ctx.invoke(self.autoresponder_menu)

    @autoresponder.command(
        name="add",
        description="Create a reply for a trigger word",
        syntax="{prefix}autoresponder add (trigger) (response)",
        example="{prefix}autoresponder add hello Hi {user.mention}!",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(trigger="The message that triggers the response", response="What the bot replies with")
    async def autoresponder_add(self, ctx: commands.Context, trigger: str, *, response: str):
        trigger = trigger.strip().lower()
        if len(trigger) > 100:
            return await embeds.warn(ctx, "Trigger must be **100 characters or less**")
        if len(response) > 2000:
            return await embeds.warn(ctx, "Response must be **2000 characters or less**")

        autoresponders = await self.bot.guildsdb.get_autoresponders(str(ctx.guild.id))
        if any(ar["trigger_text"] == trigger for ar in autoresponders):
            return await embeds.warn(ctx, f"Trigger `{trigger}` **already has an autoresponse**. Remove it first")
        if len(autoresponders) >= 200:
            return await embeds.warn(ctx, "You have reached the **maximum** of **200 autoresponders**")

        await self.bot.guildsdb.add_autoresponder(str(ctx.guild.id), trigger, response.strip())
        return await embeds.success(ctx, f"Added autoresponse for `{trigger}`")

    @autoresponder.command(
        name="remove",
        description="Remove a reply for a trigger word",
        syntax="{prefix}autoresponder remove (trigger)",
        example="{prefix}autoresponder remove hello",
        permission="manage_guild",
        bot="none",
    )
    @app_commands.describe(trigger="The trigger to remove")
    async def autoresponder_remove(self, ctx: commands.Context, *, trigger: str):
        trigger = trigger.strip().lower()
        if not await self.bot.guildsdb.remove_autoresponder(str(ctx.guild.id), trigger):
            return await embeds.warn(ctx, f"Trigger `{trigger}` doesn't have an **autoresponse**")
        return await embeds.success(ctx, f"Removed autoresponse for `{trigger}`")

    @autoresponder.command(
        name="menu",
        description="Manage autoresponders",
        syntax="{prefix}autoresponder menu",
        example="{prefix}autoresponder menu",
        permission="manage_guild",
        bot="none",
    )
    async def autoresponder_menu(self, ctx: commands.Context):
        entries = await self.bot.guildsdb.get_autoresponders(str(ctx.guild.id))
        accent = await embeds.getcolor(ctx)
        view = AutoresponderMenuView(self.bot, ctx.guild, ctx.author.id, entries, accent_colour=accent)
        view.message = await ctx.send(view=view)


async def setup(bot: commands.Bot):
    cog = Autoresponder(bot)
    slash.mount(bot, cog, "automation", {"autoresponder": "autoresponder"})
    await bot.add_cog(cog)
