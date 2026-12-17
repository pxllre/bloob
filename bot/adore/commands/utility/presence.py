"""/presence: your bloob.lol custom status, from Discord.

``/presence status enable|disable``, ``/presence rotation enable|disable|interval``,
``/presence edit`` (a panel in the /overview style: the activity type, one row per part, each
opening a pop-up form, then a picture of your status) and ``/presence presets`` (pick which preset is live, with its
picture). Everything goes through the status site (services/status_site.py), so the same rules
apply as on bloob.lol. People who never logged in there are sent to set it up first.
"""

from __future__ import annotations

import asyncio
import io
import re
from collections.abc import Awaitable, Callable

import discord
import embeds.embed as embeds
from commands.security.overview import TIMEOUT, OverviewView, Panel, Setting, warn
from discord import app_commands
from discord.ext import commands
from discord.utils import escape_markdown
from embeds.components import text_card
from services.status_site import NotLinked, SiteError, StatusSite
from utils.constants import SUPPORT_INVITE_URL, WEBSITE_URL, color, emote
from utils.setup import hybrid

VERBS = {0: "Playing", 2: "Listening to", 3: "Watching", 5: "Competing in"}
INTERVALS = (5, 10, 30, 60)
PICTURE = "presence.png"
MAX_PICTURE = 10 * 1024 * 1024
SHOWN_PRESETS = 10


def _every(minutes: int) -> str:
    return "Every hour" if minutes == 60 else f"Every {minutes} minutes"


def _text(p: dict) -> str:
    return f"{VERBS.get(p['type'], 'Playing')} **{escape_markdown(p['name'] or 'bloob.lol')}**"


def _plain(p: dict) -> str:
    """One line for a menu option: Playing Minecraft · first line."""
    line = p["details"] or p["state"]
    return f"{VERBS.get(p['type'], 'Playing')} {p['name'] or 'bloob.lol'}" + (f" · {line}" if line else "")


def _not_linked_text() -> str:
    return f"Set up your status on **[bloob.lol]({WEBSITE_URL})** first, then come back"


class PresenceForm(discord.ui.Modal):
    """Pop-up form of labelled fields. It answers Discord first (saving can take a few seconds),
    then ``apply`` gets the values and returns a reason when they're rejected."""

    def __init__(
        self,
        title: str,
        fields: list[tuple[str, str, str | None, discord.ui.Item]],
        apply: Callable[[dict], Awaitable[str | None]],
        after: Callable[[discord.Interaction], Awaitable[None]],
    ) -> None:
        super().__init__(title=title[:45], timeout=TIMEOUT)
        self.apply = apply
        self.after = after
        self.fields: dict[str, discord.ui.Item] = {}
        for key, label, hint, component in fields:
            self.fields[key] = component
            self.add_item(discord.ui.Label(text=label, description=hint, component=component))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        values = {}
        for key, item in self.fields.items():
            if isinstance(item, (discord.ui.Select, discord.ui.FileUpload)):
                values[key] = item.values[0] if item.values else None
            else:
                values[key] = (item.value or "").strip()
        error = await self.apply(values)
        if error:
            await warn(interaction, error)
            return
        await self.after(interaction)


def _box(value: str, *, length: int = 128, placeholder: str | None = None) -> discord.ui.TextInput:
    return discord.ui.TextInput(default=value or None, required=False, max_length=length, placeholder=placeholder)


def _pick(options: dict, current) -> discord.ui.Select:
    return discord.ui.Select(
        options=[
            discord.SelectOption(label=label, value=str(key), default=key == current) for key, label in options.items()
        ]
    )


def _interval_form(current: int, apply, after) -> PresenceForm:
    pick = _pick({n: _every(n) for n in INTERVALS}, current)
    return PresenceForm(
        "Rotation interval",
        [("every", "Switch presets", "How long each preset shows before the next one", pick)],
        apply,
        after,
    )


# ----------------------------------------------------------------------
# /presence edit
# ----------------------------------------------------------------------


class PresencePanel(Panel):
    """Your live preset: the activity type, then one row per part, then a picture of the status."""

    key = "presence"
    title = "Presence"
    emoji = emote.bloob
    description = "Your custom status from bloob.lol"
    permission = "none"
    personal = True

    site: StatusSite = None
    state: dict = None
    preset: dict = None
    picture: bytes | None = None

    @property
    def uid(self) -> int:
        return self.viewer.id

    async def load(self) -> None:
        self.state = await self.site.state(self.uid)
        presets = self.state["presets"]
        self.preset = next((p for p in presets if p["id"] == self.state["liveId"]), presets[0])
        self.enabled = bool(self.state["active"])
        self.picture = await self.site.picture(self.uid, self.preset["id"])
        p = self.preset
        buttons = [escape_markdown(b["label"]) for b in p["buttons"] if b.get("label")]
        self.groups = [
            [
                Setting("Activity content", escape_markdown(p["name"] or "bloob.lol"), edit=self.edit_content),
                Setting("Activity thumbnail", "Set" if p["large_image"] else "Not set", edit=self.edit_big),
                Setting("Activity sub thumbnail", "Set" if p["small_image"] else "Not set", edit=self.edit_small),
                Setting("Activity buttons", ", ".join(buttons) if buttons else "Not set", edit=self.edit_buttons),
            ]
        ]

    def top_items(self, view: OverviewView) -> list[discord.ui.Item]:
        menu = discord.ui.Select(
            placeholder="Choose activity type",
            options=[
                discord.SelectOption(label=label, value=str(key), default=key == self.preset["type"])
                for key, label in VERBS.items()
            ],
        )

        async def pick(interaction: discord.Interaction) -> None:
            await interaction.response.defer()
            error = await self.save(type=int(menu.values[0]))
            if error:
                await warn(interaction, error)
                return
            await view.refresh(interaction)

        menu.callback = pick
        return [discord.ui.Separator(spacing=discord.SeparatorSpacing.small), discord.ui.ActionRow(menu)]

    def bottom_items(self, view: OverviewView) -> list[discord.ui.Item]:
        items: list[discord.ui.Item] = []
        if self.picture:
            items.append(discord.ui.MediaGallery(discord.MediaGalleryItem(f"attachment://{PICTURE}")))
        note = "" if self.enabled else "Your status is off, switch it on at the top · "
        items.append(discord.ui.TextDisplay(f"-# {note}Use [bloob.lol]({WEBSITE_URL}) for full customization"))
        return items

    def files(self) -> list[discord.File]:
        return [discord.File(io.BytesIO(self.picture), PICTURE)] if self.picture else []

    async def set_enabled(self, value: bool) -> str | None:
        try:
            if value:
                await self.site.go_live(self.uid, self.preset["id"])
            else:
                await self.site.stop(self.uid)
        except SiteError as e:
            return str(e)
        return None

    async def save(self, **changes) -> str | None:
        """Saves the live preset; while the status is on, Discord gets it straight away."""
        preset = {**self.preset, **changes}
        try:
            await self.site.save_preset(self.uid, preset)
            if self.enabled:
                await self.site.go_live(self.uid, preset["id"])
        except SiteError as e:
            return str(e)
        return None

    def _form(self, view: PresenceView, title: str, fields, apply) -> PresenceForm:
        return PresenceForm(title, fields, apply, view.refresh)

    async def edit_content(self, interaction: discord.Interaction, view: PresenceView) -> None:
        p = self.preset
        # every type: title, line 2, line 3 (the big picture's hover text is always bloob.lol's)
        fields = [
            ("name", "Title (line 1)", None, _box(p["name"], placeholder="bloob.lol")),
            ("details", "Line 2", None, _box(p["details"])),
            ("state", "Line 3", None, _box(p["state"])),
        ]

        async def apply(v):
            return await self.save(name=v["name"], details=v["details"], state=v["state"])

        await interaction.response.send_modal(self._form(view, "Activity content", fields, apply))

    async def _edit_picture(self, interaction: discord.Interaction, view: PresenceView, small: bool) -> None:
        key, text_key = ("small_image", "small_text") if small else ("large_image", "large_text")
        p = self.preset
        fields = [
            (
                "upload",
                "Upload a picture",
                "PNG, JPG, GIF or WebP, up to 10 MB",
                discord.ui.FileUpload(required=False, max_values=1),
            ),
            (
                "link",
                "Or paste a link",
                "Leave both empty to remove the picture",
                _box(p[key], length=512, placeholder="https://…"),
            ),
        ]
        # only the small picture's hover text can be changed: the big one always says "rpc powered by bloob.lol"
        hover = small
        if hover:
            fields.append(("hover", "Hover text", "Shows when someone hovers the picture", _box(p[text_key])))

        async def apply(v):
            url = v["link"]
            upload: discord.Attachment | None = v["upload"]
            if upload is not None:
                if upload.size > MAX_PICTURE:
                    return "Pictures have to be under **10 MB**"
                try:
                    url = await self.site.upload(self.uid, await upload.read())
                except (SiteError, discord.HTTPException) as e:
                    return str(e)
            if url and not url.lower().startswith(("https://", "http://")):
                return "Picture links have to start with **https://**"
            changes = {key: url}
            if hover:
                changes[text_key] = v["hover"]
            return await self.save(**changes)

        title = "Activity sub thumbnail" if small else "Activity thumbnail"
        await interaction.response.send_modal(self._form(view, title, fields, apply))

    async def edit_big(self, interaction: discord.Interaction, view: PresenceView) -> None:
        await self._edit_picture(interaction, view, small=False)

    async def edit_small(self, interaction: discord.Interaction, view: PresenceView) -> None:
        await self._edit_picture(interaction, view, small=True)

    async def edit_buttons(self, interaction: discord.Interaction, view: PresenceView) -> None:
        current = self.preset["buttons"] + [{"label": "", "url": ""}] * 2
        fields = []
        for i in range(2):
            fields.append((f"label{i}", f"Button {i + 1} text", None, _box(current[i]["label"], length=32)))
            fields.append(
                (f"url{i}", f"Button {i + 1} link", None, _box(current[i]["url"], length=512, placeholder="https://…"))
            )

        async def apply(v):
            buttons = []
            for i in range(2):
                label, url = v[f"label{i}"], v[f"url{i}"]
                if bool(label) != bool(url):
                    return f"**Button {i + 1}** needs both a text and a link"
                if label:
                    buttons.append({"label": label, "url": url})
            return await self.save(buttons=buttons)

        await interaction.response.send_modal(self._form(view, "Activity buttons", fields, apply))


class PresenceView(OverviewView):
    """The overview panel, with the status picture attached and redrawn on every change."""

    async def refresh(self, interaction: discord.Interaction | None = None) -> None:
        try:
            await self.panel.load()
        except (SiteError, NotLinked) as e:
            if interaction is not None:
                await warn(interaction, str(e) if isinstance(e, SiteError) else _not_linked_text())
            return
        self.build()
        kwargs = {"view": self, "attachments": self.panel.files()}
        try:
            if interaction is not None and not interaction.response.is_done():
                await interaction.response.edit_message(**kwargs)
            elif interaction is not None:
                await interaction.edit_original_response(**kwargs)
            elif self.message is not None:
                await self.message.edit(**kwargs)
        except discord.HTTPException:
            pass

    async def _toggle(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        error = await self.panel.set_enabled(not self.panel.enabled)
        if error:
            await warn(interaction, error)
            return
        await self.refresh(interaction)


# ----------------------------------------------------------------------
# /presence presets
# ----------------------------------------------------------------------


class PresetsView(discord.ui.LayoutView):
    """Your first presets in a menu, a picture of the one picked, and a button to make it live."""

    def __init__(self, site: StatusSite, author_id: int, accent: int | None) -> None:
        super().__init__(timeout=TIMEOUT)
        self.site = site
        self.author_id = author_id
        self.accent = accent
        self.state: dict = {}
        self.selected: str | None = None
        self.picture: bytes | None = None
        self.message: discord.Message | None = None

    async def load(self, selected: str | None = None) -> None:
        self.state = await self.site.state(self.author_id)
        ids = [p["id"] for p in self.state["presets"]]
        live = self.state["liveId"]
        self.selected = selected if selected in ids else (live if live in ids else ids[0])
        self.picture = await self.site.picture(self.author_id, self.selected)
        self.build()

    def files(self) -> list[discord.File]:
        return [discord.File(io.BytesIO(self.picture), PICTURE)] if self.picture else []

    def build(self) -> None:
        self.clear_items()
        presets = self.state["presets"]
        chosen = next(p for p in presets if p["id"] == self.selected)
        shown = presets[:SHOWN_PRESETS]
        if chosen not in shown:
            shown = shown[: SHOWN_PRESETS - 1] + [chosen]
        live = chosen["id"] == self.state["liveId"] and self.state["active"]

        button = discord.ui.Button(
            label="Activated" if live else "Activate",
            style=discord.ButtonStyle.success,
            disabled=live,
        )
        button.callback = self._activate
        # the heading and Activate side by side at the top, then the picture and the menu
        children: list[discord.ui.Item] = [
            discord.ui.Section(discord.ui.TextDisplay(f"### {emote.bloob} Presets"), accessory=button)
        ]
        if self.picture:
            children.append(discord.ui.MediaGallery(discord.MediaGalleryItem(f"attachment://{PICTURE}")))
        else:
            children.append(discord.ui.TextDisplay(f"**{escape_markdown(chosen['label'])}**\n{_text(chosen)}"))

        menu = discord.ui.Select(
            placeholder="Pick a preset",
            options=[
                discord.SelectOption(
                    label=p["label"][:100],
                    value=p["id"],
                    description=_plain(p)[:100],
                    default=p["id"] == chosen["id"],
                )
                for p in shown
            ],
        )
        menu.callback = self._pick
        children.append(discord.ui.ActionRow(menu))
        if len(presets) > SHOWN_PRESETS:
            children.append(
                discord.ui.TextDisplay(
                    f"-# Showing {SHOWN_PRESETS} of {len(presets)} presets · all of them are on [bloob.lol]({WEBSITE_URL})"
                )
            )
        kwargs = {"accent_colour": self.accent} if self.accent is not None else {}
        self.add_item(discord.ui.Container(*children, **kwargs))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.author_id:
            return True
        await warn(interaction, "These are someone else's presets. See yours with **/presence presets**")
        return False

    async def on_timeout(self) -> None:
        if self.message is None:
            return
        for item in self.walk_children():
            if hasattr(item, "disabled"):
                item.disabled = True
        try:
            await self.message.edit(view=self)
        except discord.HTTPException:
            pass

    async def _redraw(self, interaction: discord.Interaction, selected: str | None) -> None:
        try:
            await self.load(selected)
        except (SiteError, NotLinked) as e:
            await warn(interaction, str(e) if isinstance(e, SiteError) else _not_linked_text())
            return
        try:
            await interaction.edit_original_response(view=self, attachments=self.files())
        except discord.HTTPException:
            pass

    async def _pick(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        await self._redraw(interaction, interaction.data["values"][0])

    async def _activate(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        try:
            await self.site.go_live(self.author_id, self.selected)
        except SiteError as e:
            await warn(interaction, str(e))
            return
        await self._redraw(interaction, self.selected)


# ----------------------------------------------------------------------
# /presence doctor
# ----------------------------------------------------------------------

CHECK_EMOJI = {"ok": emote.approve, "bad": emote.deny, "warn": emote.warn, "unknown": emote.info}


def doctor_view(result: dict, accent: int | None) -> discord.ui.LayoutView:
    """The checks from the site's shared/diagnose.ts, each with what to do."""
    d, facts = result["diagnosis"], result["facts"]
    lead = {"showing": emote.approve, "problem": emote.deny}.get(d["verdict"], emote.warn)
    checks = "\n".join(
        f"{CHECK_EMOJI.get(c['state'], emote.info)} **{c['title']}**\n-# {c['detail']}" for c in d["checks"]
    )
    children: list[discord.ui.Item] = [
        discord.ui.TextDisplay(f"### {emote.bloob} Presence doctor\n{lead} **{d['headline']}**\n{d['fix']}"),
        discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
        discord.ui.TextDisplay(checks),
    ]
    servers = facts.get("seenIn") or []
    if servers:
        where = ", ".join(f"{escape_markdown(s['name'])} ({'shows' if s['visible'] else 'hidden'})" for s in servers)
        children.append(discord.ui.TextDisplay(f"-# Servers bloob sees you in: {where}"))
    buttons = []
    if facts.get("inSupport") is not True:
        buttons.append(discord.ui.Button(label="Join the bloob server", url=SUPPORT_INVITE_URL))
    buttons.append(discord.ui.Button(label="Open bloob.lol", url=WEBSITE_URL))
    children.append(discord.ui.ActionRow(*buttons))
    view = discord.ui.LayoutView(timeout=None)
    kwargs = {"accent_colour": accent} if accent is not None else {}
    view.add_item(discord.ui.Container(*children, **kwargs))
    return view


# ----------------------------------------------------------------------
# The commands
# ----------------------------------------------------------------------


class PresenceStatus(commands.Cog):
    """Your bloob.lol custom status, from Discord."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.site = StatusSite()
        # bloob presence (presence_bot.py) shows these replies to everyone; the main bot keeps them private
        self.private = getattr(bot, "private_replies", True)

    async def cog_unload(self):
        await self.site.close()

    async def _accent(self, ctx: commands.Context) -> int:
        try:
            return await embeds.getcolor(ctx)
        except Exception:
            return color.default

    async def _call(self, ctx: commands.Context, action: Callable[[], Awaitable[object]]):
        """Runs ``action`` against bloob.lol and answers the usual problems. Returns its result,
        or None after telling the user what went wrong."""
        if not self.site.enabled:
            await embeds.warn(ctx, "**Presence** isn't available right now")
            return None
        try:
            return await action()
        except NotLinked:
            await embeds.warn(ctx, _not_linked_text())
        except SiteError as e:
            await embeds.warn(ctx, str(e))
        return None

    async def _live_label(self, uid: int) -> tuple[str, str]:
        state = await self.site.state(uid)
        live = next((p for p in state["presets"] if p["id"] == state["liveId"]), state["presets"][0])
        return live["id"], live["label"]

    @hybrid.group(
        name="presence",
        description="Your custom Discord status from bloob.lol",
        syntax="/presence (subcommand)",
        example="/presence edit",
        invoke_without_command=True,
        permission="none",
        bot="none",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def presence(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="presence")

    # ---- /presence status --------------------------------------------------

    @presence.group(
        name="status",
        description="Turn your status on or off",
        syntax="/presence status (enable or disable)",
        example="/presence status enable",
        invoke_without_command=True,
        permission="none",
        bot="none",
    )
    async def presence_status(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="presence status")

    @presence_status.command(
        name="enable",
        description="Show your status on Discord",
        syntax="/presence status enable",
        example="/presence status enable",
        permission="none",
        bot="none",
    )
    async def status_enable(self, ctx: commands.Context):
        await ctx.defer()

        async def run():
            preset_id, label = await self._live_label(ctx.author.id)
            await self.site.go_live(ctx.author.id, preset_id)
            return label

        label = await self._call(ctx, run)
        if label is not None:
            await embeds.success(ctx, f"Your status is **on**, showing **{escape_markdown(label)}**")

    @presence_status.command(
        name="disable",
        description="Hide your status from Discord",
        syntax="/presence status disable",
        example="/presence status disable",
        permission="none",
        bot="none",
    )
    async def status_disable(self, ctx: commands.Context):
        await ctx.defer()
        done = await self._call(ctx, lambda: self._stop(ctx.author.id))
        if done:
            await embeds.success(ctx, "Your status is **off**")

    async def _stop(self, uid: int) -> bool:
        await self.site.stop(uid)
        return True

    # ---- /presence rotation ------------------------------------------------

    @presence.group(
        name="rotation",
        description="Switch between your presets on a timer",
        syntax="/presence rotation (enable, disable or interval)",
        example="/presence rotation enable",
        invoke_without_command=True,
        permission="none",
        bot="none",
    )
    async def presence_rotation(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="presence rotation")

    async def _rotate(self, ctx: commands.Context, on: bool) -> None:
        await ctx.defer()

        async def run():
            await self.site.settings(ctx.author.id, mode="rotate" if on else "always")
            return True

        if await self._call(ctx, run):
            text = "Rotation is **on**: your presets take turns" if on else "Rotation is **off**: one preset stays live"
            await embeds.success(ctx, text)

    @presence_rotation.command(
        name="enable",
        description="Take turns between the presets marked for rotation",
        syntax="/presence rotation enable",
        example="/presence rotation enable",
        permission="none",
        bot="none",
    )
    async def rotation_enable(self, ctx: commands.Context):
        await self._rotate(ctx, True)

    @presence_rotation.command(
        name="disable",
        description="Keep one preset live",
        syntax="/presence rotation disable",
        example="/presence rotation disable",
        permission="none",
        bot="none",
    )
    async def rotation_disable(self, ctx: commands.Context):
        await self._rotate(ctx, False)

    @presence_rotation.command(
        name="interval",
        description="Choose how often your presets switch",
        syntax="/presence rotation interval [minutes]",
        example="/presence rotation interval 10",
        permission="none",
        bot="none",
    )
    @app_commands.describe(minutes="Leave it empty to pick from a form")
    @app_commands.choices(minutes=[app_commands.Choice(name=_every(n), value=n) for n in INTERVALS])
    async def rotation_interval(self, ctx: commands.Context, minutes: int | None = None):
        uid = ctx.author.id
        if minutes is not None:
            if minutes not in INTERVALS:
                return await embeds.warn(ctx, "Pick **5**, **10**, **30** or **60** minutes")
            await ctx.defer()
            if await self._call(ctx, lambda: self._interval(uid, minutes)):
                await embeds.success(ctx, f"Presets switch **{_every(minutes).lower()}**")
            return

        state = await self._call(ctx, lambda: self.site.state(uid))
        if state is None:
            return
        chosen: list[int] = []

        async def apply(v):
            chosen.append(int(v["every"]))
            try:
                await self._interval(uid, chosen[0])
            except SiteError as e:
                return str(e)
            return None

        async def after(interaction: discord.Interaction):
            text = f"Presets switch **{_every(chosen[0]).lower()}**"
            await interaction.followup.send(view=embeds.interaction_card(interaction, text, level="success"))

        await ctx.interaction.response.send_modal(_interval_form(state["rotEvery"], apply, after))

    async def _interval(self, uid: int, minutes: int) -> bool:
        await self.site.settings(uid, rotEvery=minutes)
        return True

    # ---- /presence edit and /presence presets ------------------------------

    @presence.command(
        name="edit",
        description="Change your status: type, text, pictures and buttons",
        syntax="/presence edit",
        example="/presence edit",
        permission="none",
        bot="none",
    )
    async def presence_edit(self, ctx: commands.Context):
        await ctx.defer(ephemeral=self.private)
        panel = PresencePanel(bot=self.bot, guild=ctx.guild, viewer=ctx.author)
        panel.site = self.site

        async def run():
            await panel.load()
            return True

        if not await self._call(ctx, run):
            return
        view = PresenceView(panel, ctx.author.id, await self._accent(ctx))
        view.message = await ctx.send(
            view=view, files=panel.files(), ephemeral=self.private, allowed_mentions=discord.AllowedMentions.none()
        )

    @presence.command(
        name="doctor",
        description="Find out why your status isn't showing, and how to fix it",
        syntax="/presence doctor",
        example="/presence doctor",
        permission="none",
        bot="none",
    )
    async def presence_doctor(self, ctx: commands.Context):
        # always private: only the person who ran it sees it
        await ctx.defer(ephemeral=True)
        uid = ctx.author.id
        watch = self.bot.get_cog("StatusWatch")

        async def run():
            # send the status again, then look once Discord has had a moment to show it
            result = await self.site.check(uid, push=True)
            facts = result.get("facts") or {}
            if facts.get("enabled") and not facts.get("visible"):
                await asyncio.sleep(3)
                if watch is not None:
                    await watch.report_now(uid)
                result = await self.site.check(uid)
            return result

        result = await self._call(ctx, run)
        if not result:
            return
        if not result.get("diagnosis"):
            return await embeds.warn(ctx, _not_linked_text())
        view = doctor_view(result, await self._accent(ctx))
        await ctx.send(view=view, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @presence.command(
        name="fix",
        description="Pictures of the Discord settings your status needs",
        syntax="/presence fix",
        example="/presence fix",
        permission="none",
        bot="none",
    )
    async def presence_fix(self, ctx: commands.Context):
        # drawn by v2/public/fix/draw.html, served by bloob.lol
        pictures = [f"{WEBSITE_URL}/fix/{name}.png?v=1" for name in ("activity", "profile", "games")]
        view = discord.ui.LayoutView(timeout=None)
        view.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    f"### {emote.bloob} Fix your status\n"
                    "In Discord, open **User Settings › Content & Social** and set these like the pictures."
                ),
                discord.ui.MediaGallery(*(discord.MediaGalleryItem(url) for url in pictures)),
                discord.ui.ActionRow(discord.ui.Button(label="Open bloob.lol", url=WEBSITE_URL)),
                accent_colour=await self._accent(ctx),
            )
        )
        await ctx.send(view=view, ephemeral=self.private, allowed_mentions=discord.AllowedMentions.none())

    @presence.command(
        name="presets",
        description="Pick which of your presets is live, with a picture of each",
        syntax="/presence presets",
        example="/presence presets",
        permission="none",
        bot="none",
    )
    async def presence_presets(self, ctx: commands.Context):
        await ctx.defer(ephemeral=self.private)
        view = PresetsView(self.site, ctx.author.id, await self._accent(ctx))

        async def run():
            await view.load()
            return True

        if not await self._call(ctx, run):
            return
        view.message = await ctx.send(
            view=view, files=view.files(), ephemeral=self.private, allowed_mentions=discord.AllowedMentions.none()
        )

    # ---- /presence share and /presence import ------------------------------

    async def _preset_names(self, interaction: discord.Interaction, current: str):
        try:
            state = await self.site.state(interaction.user.id)
        except (NotLinked, SiteError):
            return []
        current = current.lower()
        return [
            app_commands.Choice(name=p["label"][:100], value=p["id"])
            for p in state["presets"]
            if current in p["label"].lower()
        ][:25]

    @presence.command(
        name="share",
        description="Post a code for your status so others can add it",
        syntax="/presence share [preset]",
        example="/presence share",
        permission="none",
        bot="none",
    )
    @app_commands.describe(preset="Which preset to share, your live one if empty")
    async def presence_share(self, ctx: commands.Context, preset: str | None = None):
        await ctx.defer()
        uid = ctx.author.id

        async def run():
            state = await self.site.state(uid)
            presets = state["presets"]
            chosen = next((p for p in presets if preset and preset in (p["id"], p["label"])), None)
            if preset and chosen is None:
                raise SiteError("You don't have a preset with that name")
            chosen = chosen or next((p for p in presets if p["id"] == state["liveId"]), presets[0])
            code = await self.site.share(uid, chosen["id"])
            return chosen, code, await self.site.picture(uid, chosen["id"])

        got = await self._call(ctx, run)
        if not got:
            return
        chosen, code, picture = got
        link = f"{WEBSITE_URL}/p/{code}"
        children: list[discord.ui.Item] = [
            discord.ui.TextDisplay(f"### {emote.bloob} {escape_markdown(ctx.author.name)} shared a status"),
        ]
        if picture:
            children.append(discord.ui.MediaGallery(discord.MediaGalleryItem(f"attachment://{PICTURE}")))
        else:
            children.append(discord.ui.TextDisplay(f"**{escape_markdown(chosen['label'])}**\n{_text(chosen)}"))
        children += [
            discord.ui.TextDisplay(f"Code: `{code}`\n-# Add it with **/presence import {code}**, or open the link"),
            discord.ui.ActionRow(discord.ui.Button(label="Open on bloob.lol", url=link)),
        ]
        view = discord.ui.LayoutView(timeout=None)
        accent = await self._accent(ctx)
        view.add_item(discord.ui.Container(*children, accent_colour=accent))
        files = [discord.File(io.BytesIO(picture), PICTURE)] if picture else []
        await ctx.send(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())

    @presence_share.autocomplete("preset")
    async def share_autocomplete(self, interaction: discord.Interaction, current: str):
        return await self._preset_names(interaction, current)

    @presence.command(
        name="import",
        description="Add a status someone shared to your presets and make it live",
        syntax="/presence import (code)",
        example="/presence import K7QX2M9A",
        permission="none",
        bot="none",
    )
    @app_commands.describe(code="The share code or bloob.lol/p/ link")
    async def presence_import(self, ctx: commands.Context, code: str):
        await ctx.defer(ephemeral=self.private)
        uid = ctx.author.id
        clean = code.strip().rstrip("/").split("/")[-1].split("?")[0]
        if not re.fullmatch(r"[A-Za-z0-9]{8}", clean):
            return await embeds.warn(
                ctx, "That doesn't look like a share code, it's 8 letters and numbers like `K7QX2M9A`"
            )

        async def run():
            shared = await self.site.read_share(uid, clean)
            fields = {k: v for k, v in shared.items() if k not in ("id", "inRot")}
            saved = await self.site.save_preset(uid, {**fields, "label": (fields.get("label") or "shared")[:40]})
            try:
                await self.site.go_live(uid, saved["id"])
                live = True
            except SiteError:
                live = False
            return saved, live

        got = await self._call(ctx, run)
        if not got:
            return
        saved, live = got
        name = escape_markdown(saved["label"])
        if live:
            await embeds.success(ctx, f"Added **{name}** to your presets, and it's live on Discord")
        else:
            await embeds.success(ctx, f"Added **{name}** to your presets. Turn it on with **/presence presets**")

    # ---- /link ------------------------------------------------------------

    @hybrid.group(
        name="link",
        description="Connect your accounts to bloob",
        syntax="/link (account)",
        example="/link lastfm",
        invoke_without_command=True,
        permission="none",
        bot="none",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def link(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="link")

    @link.command(
        name="lastfm",
        description="Connect Last.fm: your songs on your status, and scrobbles from bloob's music",
        syntax="/link lastfm",
        example="/link lastfm",
        permission="none",
        bot="none",
    )
    async def link_lastfm(self, ctx: commands.Context):
        # private: whoever opens the link first and approves would connect their own Last.fm
        await ctx.defer(ephemeral=True)
        url = await self._call(ctx, lambda: self.site.lastfm_start(ctx.author.id))
        if url is None:
            return
        await ctx.send(
            view=LastfmLinkView(self, ctx.author.id, url),
            ephemeral=True,
        )


class LastfmLinkView(discord.ui.LayoutView):
    """/link lastfm: Last.fm's approve screen, then Done saves the account."""

    def __init__(self, cog: PresenceStatus, uid: int, url: str):
        super().__init__(timeout=900)
        self.cog, self.uid = cog, uid
        done = discord.ui.Button(label="Done", style=discord.ButtonStyle.secondary)
        done.callback = self.done
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    "Open **Last.fm**, press **Yes, allow access**, then come back and press **Done**"
                ),
                discord.ui.Separator(),
                discord.ui.ActionRow(discord.ui.Button(label="Open Last.fm", url=url), done),
            )
        )

    async def done(self, interaction: discord.Interaction):
        await interaction.response.defer()
        try:
            name = await self.cog.site.lastfm_finish(self.uid)
        except (SiteError, NotLinked) as e:
            text = _not_linked_text() if isinstance(e, NotLinked) else str(e)
            return await interaction.followup.send(view=text_card(text), ephemeral=True)
        self.stop()
        await interaction.edit_original_response(
            view=text_card(
                f"Connected **{escape_markdown(name)}**. Your **lastfm** preset shows what you're listening to, "
                "and songs you hear through bloob's music are scrobbled"
            ),
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(PresenceStatus(bot))
