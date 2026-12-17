from collections.abc import Callable

import discord
from embeds.components import ALLOWED_MENTIONS, text_card
from utils.setup import emote


async def not_for_you(interaction: discord.Interaction, component_type: str = "embed"):
    """Send an ephemeral response indicating this interaction isn't for the user."""
    await interaction.response.send_message(
        view=text_card(f"{emote.deny} This {component_type} is **not** for you"),
        ephemeral=True,
        allowed_mentions=ALLOWED_MENTIONS,
    )


class ConfirmView(discord.ui.LayoutView):
    """A yes/no card: the question, a separator, then Approve and Decline in one container.

    Pass ``text`` here, or send it through ``embeds.warn(ctx, text, view=view)`` and the
    status helpers fill it in with ``prompt(text)``.
    """

    def __init__(self, author_id: int, timeout: float = 60.0, *, text: str | None = None):
        super().__init__(timeout=timeout)
        self.author_id = author_id
        self.value: bool | None = None
        self.approve = discord.ui.Button(label="Approve", style=discord.ButtonStyle.green)
        self.decline = discord.ui.Button(label="Decline", style=discord.ButtonStyle.red)
        self.approve.callback = lambda i: self._finish(i, True)
        self.decline.callback = lambda i: self._finish(i, False)
        if text is not None:
            self.prompt(text)

    def prompt(self, text: str) -> "ConfirmView":
        self.clear_items()
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(text),
                discord.ui.Separator(),
                discord.ui.ActionRow(self.approve, self.decline),
            )
        )
        return self

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await not_for_you(interaction, "confirmation")
            return False
        return True

    async def _finish(self, interaction: discord.Interaction, value: bool):
        self.value = value
        self.approve.disabled = self.decline.disabled = True
        self.stop()
        await interaction.response.edit_message(view=self, allowed_mentions=ALLOWED_MENTIONS)

    async def on_timeout(self):
        self.approve.disabled = self.decline.disabled = True
        self.value = False


class GoToPageForm(discord.ui.Modal, title="Go to page"):
    def __init__(self, view: "PageControls"):
        super().__init__(timeout=120)
        self.view = view
        self.page = discord.ui.TextInput(placeholder=f"1-{view.total}", max_length=len(str(view.total)))
        self.add_item(
            discord.ui.Label(text="Page", description=f"A number from 1 to {view.total}", component=self.page)
        )

    async def on_submit(self, interaction: discord.Interaction):
        raw = (self.page.value or "").strip()
        if not raw.isdigit() or not 1 <= int(raw) <= self.view.total:
            from embeds.embed import interaction_respond

            return await interaction_respond(
                interaction, f"Pick a page from **1** to **{self.view.total}**", level="warn"
            )
        await self.view.go(interaction, int(raw) - 1)


class PageControls:
    """Snipe's left / right / page / cancel buttons, for every paged message.

    Subclasses set ``author_id``, ``index``, ``total`` and ``message`` and
    implement ``go(interaction, index)``.
    """

    author_id: int
    index: int
    total: int
    message: discord.Message | None

    def controls(self) -> list[discord.ui.Button]:
        left = discord.ui.Button(emoji=emote.nav_left, style=discord.ButtonStyle.secondary, disabled=self.index == 0)
        right = discord.ui.Button(
            emoji=emote.nav_right, style=discord.ButtonStyle.secondary, disabled=self.index >= self.total - 1
        )
        page = discord.ui.Button(emoji=emote.nav_page, style=discord.ButtonStyle.secondary, disabled=self.total < 2)
        cancel = discord.ui.Button(emoji=emote.nav_cancel, style=discord.ButtonStyle.danger)
        left.callback = lambda i: self.go(i, self.index - 1)
        right.callback = lambda i: self.go(i, self.index + 1)
        page.callback = lambda i: i.response.send_modal(GoToPageForm(self))
        cancel.callback = self._cancel
        return [left, right, page, cancel]

    async def go(self, interaction: discord.Interaction, index: int) -> None:
        raise NotImplementedError

    async def _cancel(self, interaction: discord.Interaction) -> None:
        self.stop()
        await interaction.response.defer()
        try:
            await interaction.message.delete()
        except discord.HTTPException:
            pass

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await not_for_you(interaction, "menu")
            return False
        return True

    async def on_timeout(self) -> None:
        if self.message is None:
            return
        for item in self.walk_children():
            if isinstance(item, discord.ui.Button):
                item.disabled = True
        try:
            await self.message.edit(view=self, allowed_mentions=ALLOWED_MENTIONS)
        except discord.HTTPException:
            pass


class PagedCard(PageControls, discord.ui.LayoutView):
    """Pages in one Components V2 container.

    ``render(index)`` returns the items for that page. The controls sit under a
    separator and only show when there is more than one page.
    """

    def __init__(
        self,
        author_id: int,
        total: int,
        render: Callable[[int], list[discord.ui.Item]],
        timeout: float = 180.0,
    ):
        super().__init__(timeout=timeout)
        self.author_id = author_id
        self.total = max(1, total)
        self.render = render
        self.index = 0
        self.message: discord.Message | None = None
        self.build()

    def build(self) -> None:
        self.clear_items()
        children = list(self.render(self.index))
        if self.total > 1:
            children.append(discord.ui.Separator())
            children.append(discord.ui.ActionRow(*self.controls()))
        self.add_item(discord.ui.Container(*children))

    async def go(self, interaction: discord.Interaction, index: int) -> None:
        self.index = max(0, min(index, self.total - 1))
        self.build()
        await interaction.response.edit_message(view=self, allowed_mentions=ALLOWED_MENTIONS)
