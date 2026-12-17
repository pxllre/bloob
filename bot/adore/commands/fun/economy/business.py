"""Business command suite for managing commercial enterprises, passive revenue, upgrades, partners, and shift minigames."""

from __future__ import annotations

import asyncio
import io
import logging
import math
import random
import time
from collections.abc import Callable
from typing import Any

import discord
from commands.fun.economy._level import LICENSE_LEVEL, level_up_text
from database.models.business import (
    BUSINESS_TIERS,
    MAX_PARTNER_CUT_TOTAL,
    MAX_PARTNERS,
    RENAME_COST,
    WORK_COOLDOWN_SECONDS,
    XP_CLAIM,
    XP_SHIFT_PARTIAL,
    XP_SHIFT_PASS,
    business_level_from_xp,
    business_level_wage_bonus,
    resolve_tier,
)
from discord import app_commands
from discord.ext import commands
from embeds import components as embeds_cv2
from embeds import embed as embeds
from PIL import Image, ImageDraw
from utils import slash
from utils.setup import hybrid
from utils.stat_card import DEFAULT_ACCENT, Stat, fetch_emoji, stat_card_file

log = logging.getLogger("bloob.commands.business")

EMOTE_TEAM = "<:biz_team:1561504918739619931>"
EMOTE_LICENSE = "<:biz_license:1561504925576331297>"
EMOTE_CLOCK = "<:biz_clock:1561504932589211668>"
EMOTE_CASHOUT = "<:biz_cashout:1561504939505619004>"


def emoji_thumbnail(emote: str) -> discord.ui.Thumbnail | None:
    """The tier emoji as a section thumbnail (None for a unicode or missing emoji)."""
    parsed = discord.PartialEmoji.from_str(emote or "")
    return discord.ui.Thumbnail(parsed.url) if parsed.id else None


def header(title: str, subtitle: str, emote: str) -> discord.ui.Item:
    """`## title` and a `-#` line, with the tier emoji on the right when there is one."""
    lines = (discord.ui.TextDisplay(f"## {title}"), discord.ui.TextDisplay(f"-# {subtitle}"))
    thumb = emoji_thumbnail(emote)
    return (
        discord.ui.Section(*lines, accessory=thumb) if thumb else discord.ui.TextDisplay(f"## {title}\n-# {subtitle}")
    )


def blocks(*texts: str, footer: str | None = None) -> discord.ui.Container:
    """Text blocks split by separators, then a `-#` footer line."""
    children: list[discord.ui.Item] = []
    for i, text in enumerate(texts):
        if i:
            children.append(discord.ui.Separator())
        children.append(discord.ui.TextDisplay(text))
    if footer:
        children.append(discord.ui.TextDisplay(f"-# {footer}"))
    return discord.ui.Container(*children)


def layout(*containers: discord.ui.Container) -> discord.ui.LayoutView:
    view = discord.ui.LayoutView()
    for container in containers:
        view.add_item(container)
    return view


def emoji_colour(png: bytes) -> tuple[int, int, int]:
    """The average colour of an emoji's visible pixels (the default grey-blue if it can't be read)."""
    try:
        im = Image.open(io.BytesIO(png)).convert("RGBA").resize((32, 32))
    except Exception:
        return (88, 118, 129)
    pixels = [p[:3] for p in im.getdata() if p[3] > 200 and sum(p[:3]) > 90]
    if not pixels:
        return (88, 118, 129)
    return tuple(sum(c[i] for c in pixels) // len(pixels) for i in range(3))


def level_bar(level: int, colour: tuple[int, int, int] = (88, 118, 129), top: int = 5) -> discord.File:
    """A rounded progress bar picture for a business level (2x scale), filled in the business's colour."""
    # The bar takes two thirds of a wide transparent canvas, so it stays short and thin in the card.
    w, h = 800, 44
    im = Image.new("RGBA", (1200, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)
    draw.rounded_rectangle((0, 0, w - 1, h - 1), radius=h // 2, fill=(21, 22, 24))
    filled = round(w * max(0, min(level, top)) / top)
    if filled:
        draw.rounded_rectangle((0, 0, max(filled, h) - 1, h - 1), radius=h // 2, fill=colour)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    buf.seek(0)
    return discord.File(buf, filename="level.png")


# Shift wages are intentionally lower than passive hourly revenue to keep the
# economy stable while still rewarding active play.
BUSINESS_SHIFT_WAGE_MULTIPLIER = 0.75


async def show_command_help(ctx: commands.Context) -> None:
    """Invoke Bloob's native help command for the current command."""
    help_cmd = ctx.bot.get_command("help")
    if help_cmd is None:
        return
    name = ctx.command.qualified_name if ctx.command else None
    await ctx.invoke(help_cmd, command=name)


# =========================================================================
# 13 Shift Mini-Games
# =========================================================================


class CardView(discord.ui.LayoutView):
    """A shift minigame card: a title, text and the game's buttons (in rows) inside one container."""

    def __init__(self, timeout: float, per_row: int = 5):
        super().__init__(timeout=timeout)
        self.buttons: list[discord.ui.Button | discord.ui.Select] = []
        self.per_row = per_row

    def render(self, *children: discord.ui.Item) -> CardView:
        """Redraw the card: `children`, then the buttons in rows of `per_row`."""
        self.clear_items()
        rows = [
            discord.ui.ActionRow(*self.buttons[i : i + self.per_row]) for i in range(0, len(self.buttons), self.per_row)
        ]
        self.add_item(discord.ui.Container(*children, *rows))
        return self

    def show(self, title: str, body: str) -> CardView:
        return self.render(discord.ui.TextDisplay(f"## {title}"), discord.ui.TextDisplay(body))


class EmojiMemoryView(CardView):
    """Game 1: Emoji Memory - Memorize the item before it disappears."""

    EMOJI_POOL = [
        "🍋",
        "🍔",
        "🍕",
        "🍦",
        "🍩",
        "🍣",
        "🌮",
        "🥞",
        "🍉",
        "🍇",
        "🍓",
        "🍟",
        "🥐",
        "🧁",
        "🍪",
        "🍫",
        "🍎",
        "🍊",
        "🍌",
        "🍍",
        "🥝",
        "🥑",
        "🍒",
        "🫐",
        "🥕",
        "🌽",
        "🥨",
        "🧀",
        "🥓",
        "🍳",
        "🍿",
        "🍜",
        "🍝",
        "🍛",
        "🍲",
        "🥗",
        "🧃",
        "🥤",
        "☕",
        "🫖",
        "🍺",
        "🍷",
        "🍸",
        "🍹",
        "🥛",
        "🧂",
        "🍯",
        "🥥",
        "📦",
        "🛒",
        "🧾",
        "💳",
        "💼",
        "📈",
        "📊",
        "💡",
        "🔑",
        "🧰",
        "🧲",
        "🧪",
        "🖥️",
        "⌨️",
        "🖱️",
        "📱",
        "🔋",
        "🛠️",
        "⚙️",
        "🧠",
        "🧱",
        "🎯",
        "🎁",
        "🏷️",
    ]

    def __init__(
        self,
        author_id: int,
        tier: str,
        on_complete: Callable,
    ):
        super().__init__(timeout=16.0, per_row=4)
        self.author_id = author_id
        self.tier = tier
        self.on_complete = on_complete
        self.target = random.choice(self.EMOJI_POOL)
        self.message: discord.Message | None = None
        self._ended = False
        self._task: asyncio.Task | None = None

        if tier in ("lemonade", "food_truck"):
            self.memorize_time = 2.5
            self.option_count = 8
        elif tier in ("retail", "startup"):
            self.memorize_time = 2.0
            self.option_count = 10
        else:
            self.memorize_time = 1.5
            self.option_count = 12

        decoys = [e for e in self.EMOJI_POOL if e != self.target]
        random.shuffle(decoys)
        self.options = [self.target] + decoys[: self.option_count - 1]
        random.shuffle(self.options)

    async def start_memorize_phase(self, message: discord.Message) -> None:
        self.message = message
        self._task = asyncio.create_task(self._phase_transition())

    async def _phase_transition(self) -> None:
        await asyncio.sleep(self.memorize_time)
        if self._ended or not self.message:
            return

        for idx, emo in enumerate(self.options):
            btn = discord.ui.Button(
                emoji=emo,
                style=discord.ButtonStyle.secondary,
                custom_id=f"mem_{idx}",
            )
            btn.callback = self._make_callback(emo)
            self.buttons.append(btn)

        try:
            await self.message.edit(view=self.show("Emoji Memory", "Which item was shown? Click the matching button!"))
        except Exception:
            log.exception("_phase_transition failed")

    def _make_callback(self, emo: str):
        async def button_callback(interaction: discord.Interaction):
            if interaction.user.id != self.author_id:
                return await interaction.response.send_message(
                    view=embeds.interaction_card("This isn't your shift!", level="warn"), ephemeral=True
                )
            if self._ended:
                return
            self._ended = True
            self.stop()
            if self._task and not self._task.done():
                self._task.cancel()

            if emo == self.target:
                await self.on_complete(
                    interaction,
                    passed=True,
                    wage_multiplier=1.0,
                    details=f"Perfect memory! You recalled {self.target}.",
                    message=self.message,
                )
            else:
                await self.on_complete(
                    interaction,
                    passed=False,
                    wage_multiplier=0.5,
                    details=f"Wrong pick ({emo}). The item was {self.target}.",
                    message=self.message,
                )

        return button_callback

    async def on_timeout(self) -> None:
        if not self._ended:
            self._ended = True
            await self.on_complete(
                None,
                passed=False,
                wage_multiplier=0.5,
                details=f"Time expired! The item was {self.target}.",
                message=self.message,
            )


class WordUnscrambleView(CardView):
    """Game 2: Word Unscramble - Unscramble business terminology."""

    WORDS_T1 = ["MONEY", "STORE", "PRICE", "TRADE", "SALES", "STOCK", "BONUS", "CHEAP"]
    WORDS_T3 = ["REVENUE", "BALANCE", "PAYMENT", "PRODUCT", "INVOICE", "FINANCE", "RECEIPT"]
    WORDS_T5 = ["DIVIDEND", "INVESTOR", "BUSINESS", "PORTFOLIO", "EXECUTIVE", "ENTERPRISE"]

    def __init__(
        self,
        author_id: int,
        tier: str,
        on_complete: Callable,
    ):
        super().__init__(timeout=28.0, per_row=5)
        self.author_id = author_id
        self.on_complete = on_complete
        self.message: discord.Message | None = None
        self._ended = False

        if tier in ("lemonade", "food_truck"):
            self.target_word = random.choice(self.WORDS_T1)
        elif tier in ("retail", "startup"):
            self.target_word = random.choice(self.WORDS_T3)
        else:
            self.target_word = random.choice(self.WORDS_T5)

        letters = list(self.target_word)
        scrambled = letters[:]
        attempts = 0
        while scrambled == letters and attempts < 10:
            random.shuffle(scrambled)
            attempts += 1
        self.scrambled_letters = scrambled
        self.progress: list[str] = []
        self.strikes = 0

        self._build_buttons()

    def _build_buttons(self) -> None:
        self.buttons.clear()
        for idx, letter in enumerate(self.scrambled_letters):
            btn = discord.ui.Button(
                label=letter,
                style=discord.ButtonStyle.secondary,
                custom_id=f"unscramble_{idx}",
                disabled=(idx in [p[1] for p in self.progress]),
            )
            btn.callback = self._make_callback(idx, letter)
            self.buttons.append(btn)

    def _make_callback(self, idx: int, letter: str):
        async def button_callback(interaction: discord.Interaction):
            if interaction.user.id != self.author_id:
                return await interaction.response.send_message(
                    view=embeds.interaction_card("This isn't your shift!", level="warn"), ephemeral=True
                )
            if self._ended:
                return

            expected_idx = len(self.progress)
            expected_letter = self.target_word[expected_idx]

            if letter == expected_letter:
                self.progress.append((letter, idx))
                if len(self.progress) == len(self.target_word):
                    self._ended = True
                    self.stop()
                    return await self.on_complete(
                        interaction,
                        passed=True,
                        wage_multiplier=1.0,
                        details=f"Successfully unscrambled **{self.target_word}**!",
                        message=self.message,
                    )
            else:
                self.strikes += 1
                if self.strikes >= 3:
                    self._ended = True
                    self.stop()
                    return await self.on_complete(
                        interaction,
                        passed=False,
                        wage_multiplier=0.5,
                        details=f"3 strikes reached! The word was **{self.target_word}**.",
                        message=self.message,
                    )

            self._build_buttons()
            formed = "".join(p[0] for p in self.progress)
            blanks = " ".join(list(formed) + ["_"] * (len(self.target_word) - len(formed)))
            await interaction.response.edit_message(
                view=self.show(
                    "Word Unscramble",
                    f"Scrambled: `{' '.join(self.scrambled_letters)}`\n\n"
                    f"Progress: **`{blanks}`**\n"
                    f"Mistakes: **{self.strikes} / 3**\n\n"
                    f"-# Click letters in the correct order!",
                )
            )

        return button_callback

    async def on_timeout(self) -> None:
        if not self._ended:
            self._ended = True
            await self.on_complete(
                None,
                passed=False,
                wage_multiplier=0.5,
                details=f"Time expired! The word was **{self.target_word}**.",
                message=self.message,
            )


class MathRushView(CardView):
    """Game 3: Math Rush - Fast mental arithmetic with close decoys."""

    def __init__(
        self,
        author_id: int,
        tier: str,
        on_complete: Callable,
    ):
        time_limit = 6.0 if tier == "corporation" else 8.0
        super().__init__(timeout=time_limit)
        self.author_id = author_id
        self.on_complete = on_complete
        self.message: discord.Message | None = None
        self._ended = False

        if tier in ("lemonade", "food_truck"):
            op = random.choice(["+", "-"])
            if op == "+":
                a, b = random.randint(25, 90), random.randint(15, 49)
                self.problem = f"{a} + {b}"
                self.answer = a + b
            else:
                a, b = random.randint(50, 150), random.randint(15, 49)
                self.problem = f"{a} - {b}"
                self.answer = a - b
        elif tier in ("retail", "startup"):
            a, b = random.randint(6, 15), random.randint(6, 15)
            self.problem = f"{a} × {b}"
            self.answer = a * b
        else:
            a, b = random.randint(13, 29), random.randint(12, 21)
            self.problem = f"{a} × {b}"
            self.answer = a * b

        offsets = [-3, -2, -1, 1, 2, 3, 10, -10]
        random.shuffle(offsets)
        decoys = set()
        for off in offsets:
            cand = self.answer + off
            if cand > 0 and cand != self.answer:
                decoys.add(cand)
            if len(decoys) >= 4:
                break

        options = [self.answer] + list(decoys)
        random.shuffle(options)

        for idx, val in enumerate(options):
            btn = discord.ui.Button(
                label=str(val),
                style=discord.ButtonStyle.secondary,
                custom_id=f"math_{idx}",
            )
            btn.callback = self._make_callback(val)
            self.buttons.append(btn)

    def _make_callback(self, val: int):
        async def button_callback(interaction: discord.Interaction):
            if interaction.user.id != self.author_id:
                return await interaction.response.send_message(
                    view=embeds.interaction_card("This isn't your shift!", level="warn"), ephemeral=True
                )
            if self._ended:
                return
            self._ended = True
            self.stop()

            if val == self.answer:
                await self.on_complete(
                    interaction,
                    passed=True,
                    wage_multiplier=1.0,
                    details=f"Calculated {self.problem} = **{self.answer}** correctly!",
                    message=self.message,
                )
            else:
                await self.on_complete(
                    interaction,
                    passed=False,
                    wage_multiplier=0.5,
                    details=f"Incorrect answer ({val}). {self.problem} = **{self.answer}**.",
                    message=self.message,
                )

        return button_callback

    async def on_timeout(self) -> None:
        if not self._ended:
            self._ended = True
            await self.on_complete(
                None,
                passed=False,
                wage_multiplier=0.5,
                details=f"Time expired! {self.problem} = **{self.answer}**.",
                message=self.message,
            )


class HigherOrLowerView(CardView):
    """Game 4: Higher or Lower - Predict supply & market fluctuations."""

    def __init__(
        self,
        author_id: int,
        tier: str,
        on_complete: Callable,
    ):
        super().__init__(timeout=25.0)
        self.author_id = author_id
        self.on_complete = on_complete
        self.message: discord.Message | None = None
        self._ended = False

        self.target_rounds = 5 if tier == "corporation" else 4
        self.current_round = 1
        self.current_val = random.randint(30, 70)

        self._build_buttons()

    def _build_buttons(self) -> None:
        self.buttons.clear()
        up_btn = discord.ui.Button(
            label="📈 Higher",
            style=discord.ButtonStyle.primary,
            custom_id="hol_up",
        )
        up_btn.callback = self._make_callback("higher")
        self.buttons.append(up_btn)

        down_btn = discord.ui.Button(
            label="📉 Lower",
            style=discord.ButtonStyle.secondary,
            custom_id="hol_down",
        )
        down_btn.callback = self._make_callback("lower")
        self.buttons.append(down_btn)

    def _make_callback(self, choice: str):
        async def button_callback(interaction: discord.Interaction):
            if interaction.user.id != self.author_id:
                return await interaction.response.send_message(
                    view=embeds.interaction_card("This isn't your shift!", level="warn"), ephemeral=True
                )
            if self._ended:
                return

            next_val = random.randint(1, 100)
            while next_val == self.current_val:
                next_val = random.randint(1, 100)

            won = (choice == "higher" and next_val > self.current_val) or (
                choice == "lower" and next_val < self.current_val
            )

            if won:
                if self.current_round >= self.target_rounds:
                    self._ended = True
                    self.stop()
                    return await self.on_complete(
                        interaction,
                        passed=True,
                        wage_multiplier=1.0,
                        details=f"Survived all {self.target_rounds} market rounds! Final index: {next_val}.",
                        message=self.message,
                    )
                else:
                    self.current_round += 1
                    prev_val = self.current_val
                    self.current_val = next_val
                    await interaction.response.edit_message(
                        view=self.show(
                            "Stock Higher or Lower",
                            f"Previous: **{prev_val}** ➔ New Price: **{self.current_val}**\n\n"
                            f"Round: **{self.current_round} / {self.target_rounds}**\n\n"
                            f"Will the next price be higher or lower?",
                        )
                    )
            else:
                self._ended = True
                self.stop()
                return await self.on_complete(
                    interaction,
                    passed=False,
                    wage_multiplier=0.5,
                    details=f"Wrong call! Price moved from {self.current_val} to **{next_val}**.",
                    message=self.message,
                )

        return button_callback

    async def on_timeout(self) -> None:
        if not self._ended:
            self._ended = True
            await self.on_complete(
                None,
                passed=False,
                wage_multiplier=0.5,
                details=f"Time expired on round {self.current_round}.",
                message=self.message,
            )


class CustomerOrderRushView(CardView):
    """Game 5: Customer Order Rush - Serve item orders in exact sequence."""

    TIER_ITEMS = {
        "lemonade": ["🍋", "🧊", "🥤", "🍯", "🍓", "🍰"],
        "food_truck": ["🍔", "🍟", "🍕", "🌮", "🌭", "🥤", "🥗"],
        "retail": ["👕", "👟", "🎒", "🕶️", "🧢", "⌚", "👖"],
        "startup": ["💻", "📱", "🖥️", "🖱️", "⌨️", "🎧", "💾"],
        "corporation": ["📊", "💼", "📈", "📑", "🖋️", "🗄️", "📎"],
    }

    def __init__(
        self,
        author_id: int,
        tier: str,
        on_complete: Callable,
    ):
        time_limit = 12.0 if tier == "corporation" else 20.0
        super().__init__(timeout=time_limit, per_row=4)
        self.author_id = author_id
        self.on_complete = on_complete
        self.message: discord.Message | None = None
        self._ended = False

        pool = self.TIER_ITEMS.get(tier, self.TIER_ITEMS["lemonade"])
        order_len = 4 if tier in ("lemonade", "food_truck") else (5 if tier in ("retail", "startup") else 6)
        self.order = random.sample(pool, min(order_len, len(pool)))
        self.step = 0
        self.strikes = 0
        self.available_items = pool[:]
        random.shuffle(self.available_items)

        for idx, emo in enumerate(self.available_items):
            btn = discord.ui.Button(
                emoji=emo,
                style=discord.ButtonStyle.secondary,
                custom_id=f"order_{idx}",
            )
            btn.callback = self._make_callback(emo)
            self.buttons.append(btn)

    def _make_callback(self, emo: str):
        async def button_callback(interaction: discord.Interaction):
            if interaction.user.id != self.author_id:
                return await interaction.response.send_message(
                    view=embeds.interaction_card("This isn't your shift!", level="warn"), ephemeral=True
                )
            if self._ended:
                return

            expected = self.order[self.step]
            if emo == expected:
                self.step += 1
                if self.step >= len(self.order):
                    self._ended = True
                    self.stop()
                    return await self.on_complete(
                        interaction,
                        passed=True,
                        wage_multiplier=1.0,
                        details="Perfect service! Customer order completed without issue.",
                        message=self.message,
                    )
            else:
                self.strikes += 1
                if self.strikes >= 2:
                    self._ended = True
                    self.stop()
                    return await self.on_complete(
                        interaction,
                        passed=False,
                        wage_multiplier=0.5,
                        details="Order botched! 2 mistakes were made.",
                        message=self.message,
                    )

            rendered = [f"{it} ✅" if i < self.step else f"{it}" for i, it in enumerate(self.order)]
            await interaction.response.edit_message(
                view=self.show(
                    "Customer Order Rush",
                    f"Customer Ticket: {' ➔ '.join(rendered)}\n\n"
                    f"Progress: **{self.step} / {len(self.order)} served**\n"
                    f"Mistakes: **{self.strikes} / 2**\n\n"
                    f"-# Tap the items in the order requested!",
                )
            )

        return button_callback

    async def on_timeout(self) -> None:
        if not self._ended:
            self._ended = True
            await self.on_complete(
                None,
                passed=False,
                wage_multiplier=0.5,
                details=f"Time expired! Served {self.step}/{len(self.order)} items.",
                message=self.message,
            )


class OddOneOutView(CardView):
    """Game 6: Odd One Out - Spot the anomalous item in a 3x3 grid."""

    PAIRS = [
        ("🍋", "🍊"),
        ("🪙", "💵"),
        ("🟢", "🟡"),
        ("📦", "🎁"),
        ("☕", "🍵"),
        ("👔", "👕"),
        ("🍎", "🍏"),
        ("🍪", "🍩"),
    ]

    def __init__(
        self,
        author_id: int,
        tier: str,
        on_complete: Callable,
    ):
        time_limit = 6.0 if tier == "corporation" else (6.5 if tier in ("retail", "startup") else 8.0)
        super().__init__(timeout=time_limit, per_row=3)
        self.author_id = author_id
        self.on_complete = on_complete
        self.message: discord.Message | None = None
        self._ended = False

        base, odd = random.choice(self.PAIRS)
        self.base_emoji = base
        self.odd_emoji = odd
        self.odd_pos = random.randint(0, 11)

        for i in range(12):
            is_odd = i == self.odd_pos
            emo = self.odd_emoji if is_odd else self.base_emoji
            btn = discord.ui.Button(
                emoji=emo,
                style=discord.ButtonStyle.secondary,
                custom_id=f"odd_{i}",
            )
            btn.callback = self._make_callback(is_odd)
            self.buttons.append(btn)

    def _make_callback(self, is_odd: bool):
        async def button_callback(interaction: discord.Interaction):
            if interaction.user.id != self.author_id:
                return await interaction.response.send_message(
                    view=embeds.interaction_card("This isn't your shift!", level="warn"), ephemeral=True
                )
            if self._ended:
                return
            self._ended = True
            self.stop()

            if is_odd:
                await self.on_complete(
                    interaction,
                    passed=True,
                    wage_multiplier=1.0,
                    details=f"Spotted the anomaly ({self.odd_emoji}) immediately!",
                    message=self.message,
                )
            else:
                await self.on_complete(
                    interaction,
                    passed=False,
                    wage_multiplier=0.5,
                    details=f"Incorrect click. The odd item was {self.odd_emoji}.",
                    message=self.message,
                )

        return button_callback

    async def on_timeout(self) -> None:
        if not self._ended:
            self._ended = True
            await self.on_complete(
                None,
                passed=False,
                wage_multiplier=0.5,
                details=f"Time expired! The odd item was {self.odd_emoji}.",
                message=self.message,
            )


class PriceIsRightView(CardView):
    """Game 7: Price Is Right - Bid closest without going over."""

    PRODUCTS = [
        ("Commercial Citrus Press", 120, 350),
        ("Gourmet Food Warmer", 400, 1100),
        ("Digital Barcode Scanner", 1200, 3400),
        ("Cloud Server Blade", 6000, 16000),
        ("Executive Boardroom Desk", 25000, 65000),
    ]

    def __init__(
        self,
        author_id: int,
        tier: str,
        on_complete: Callable,
    ):
        super().__init__(timeout=16.0)
        self.author_id = author_id
        self.on_complete = on_complete
        self.message: discord.Message | None = None
        self._ended = False

        p_idx = (
            0
            if tier == "lemonade"
            else (1 if tier == "food_truck" else (2 if tier == "retail" else (3 if tier == "startup" else 4)))
        )
        name, low, high = self.PRODUCTS[p_idx]
        self.product_name = name
        self.min_est = low
        self.max_est = high
        self.true_price = random.randint(low + 20, high - 20)

        def off(low: float, high: float) -> int:
            return round(self.true_price * random.uniform(low, high))

        winning_bid = self.true_price - off(0.01, 0.04)
        over_bid = self.true_price + off(0.02, 0.06)
        near_bid = self.true_price - off(0.05, 0.08)
        low_bid = self.true_price - off(0.09, 0.15)
        high_bid = self.true_price + off(0.08, 0.15)

        options = [winning_bid, over_bid, near_bid, low_bid, high_bid]
        random.shuffle(options)
        self.winning_bid = winning_bid

        for idx, val in enumerate(options):
            btn = discord.ui.Button(
                label=f"{val:,} coins",
                style=discord.ButtonStyle.secondary,
                custom_id=f"pir_{idx}",
            )
            btn.callback = self._make_callback(val)
            self.buttons.append(btn)

    def _make_callback(self, val: int):
        async def button_callback(interaction: discord.Interaction):
            if interaction.user.id != self.author_id:
                return await interaction.response.send_message(
                    view=embeds.interaction_card("This isn't your shift!", level="warn"), ephemeral=True
                )
            if self._ended:
                return
            self._ended = True
            self.stop()

            if val == self.winning_bid:
                await self.on_complete(
                    interaction,
                    passed=True,
                    wage_multiplier=1.0,
                    details=f"Winning bid of {val:,} coins (True price: {self.true_price:,} coins)!",
                    message=self.message,
                )
            elif val > self.true_price:
                await self.on_complete(
                    interaction,
                    passed=False,
                    wage_multiplier=0.5,
                    details=f"Overbid! Bid {val:,} coins exceeded true price of {self.true_price:,} coins.",
                    message=self.message,
                )
            else:
                await self.on_complete(
                    interaction,
                    passed=False,
                    wage_multiplier=0.5,
                    details=f"Underbid! True price was {self.true_price:,} coins.",
                    message=self.message,
                )

        return button_callback

    async def on_timeout(self) -> None:
        if not self._ended:
            self._ended = True
            await self.on_complete(
                None,
                passed=False,
                wage_multiplier=0.5,
                details=f"Time expired! The true price was {self.true_price:,} coins.",
                message=self.message,
            )


class SequenceRepeatView(CardView):
    """Game 8: Sequence Repeat - Simon says memory sequence."""

    COLORS = [("🔴", "Red"), ("🟡", "Yellow"), ("🟢", "Green"), ("🔵", "Blue"), ("🟣", "Purple")]

    def __init__(
        self,
        author_id: int,
        tier: str,
        on_complete: Callable,
    ):
        super().__init__(timeout=22.0)
        self.author_id = author_id
        self.on_complete = on_complete
        self.message: discord.Message | None = None
        self._ended = False
        self._task: asyncio.Task | None = None

        seq_len = 4 if tier in ("lemonade", "food_truck") else (5 if tier in ("retail", "startup") else 6)
        self.sequence = [random.choice(self.COLORS)[0] for _ in range(seq_len)]
        self.step = 0

    async def start_flash_phase(self, message: discord.Message) -> None:
        self.message = message
        self._task = asyncio.create_task(self._phase_transition())

    async def _phase_transition(self) -> None:
        await asyncio.sleep(2.5)
        if self._ended or not self.message:
            return

        for idx, (emo, _name) in enumerate(self.COLORS):
            btn = discord.ui.Button(
                emoji=emo,
                style=discord.ButtonStyle.secondary,
                custom_id=f"seq_{idx}",
            )
            btn.callback = self._make_callback(emo)
            self.buttons.append(btn)

        try:
            await self.message.edit(
                view=self.show("Sequence Repeat", "Repeat the sequence! Click the buttons in the exact order shown.")
            )
        except Exception:
            log.exception("_phase_transition failed")

    def _make_callback(self, emo: str):
        async def button_callback(interaction: discord.Interaction):
            if interaction.user.id != self.author_id:
                return await interaction.response.send_message(
                    view=embeds.interaction_card("This isn't your shift!", level="warn"), ephemeral=True
                )
            if self._ended:
                return

            expected = self.sequence[self.step]
            if emo == expected:
                self.step += 1
                if self.step >= len(self.sequence):
                    self._ended = True
                    self.stop()
                    return await self.on_complete(
                        interaction,
                        passed=True,
                        wage_multiplier=1.0,
                        details="Flawless sequence repeat!",
                        message=self.message,
                    )
                else:
                    await interaction.response.edit_message(
                        view=self.show(
                            "Sequence Repeat", f"Progress: **{self.step} / {len(self.sequence)} inputs correct**"
                        )
                    )
            else:
                self._ended = True
                self.stop()
                return await self.on_complete(
                    interaction,
                    passed=False,
                    wage_multiplier=0.5,
                    details=f"Wrong button! Needed {expected} but tapped {emo}.",
                    message=self.message,
                )

        return button_callback

    async def on_timeout(self) -> None:
        if not self._ended:
            self._ended = True
            await self.on_complete(
                None,
                passed=False,
                wage_multiplier=0.5,
                details="Time expired before sequence was completed.",
                message=self.message,
            )


class RushHourTapView(CardView):
    """Game 9: Rush Hour Tap - Tap the register as fast as possible in 5s."""

    def __init__(
        self,
        author_id: int,
        tier: str,
        on_complete: Callable,
    ):
        super().__init__(timeout=5.5)
        self.author_id = author_id
        self.on_complete = on_complete
        self.message: discord.Message | None = None
        self._ended = False
        self.taps = 0

        self.target_taps = 13 if tier in ("lemonade", "food_truck") else (16 if tier in ("retail", "startup") else 19)

        btn = discord.ui.Button(
            label="Ring Register",
            emoji="🛎️",
            style=discord.ButtonStyle.success,
            custom_id="tap_register",
        )
        btn.callback = self._button_callback
        self.buttons.append(btn)

    async def _button_callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.author_id:
            return await interaction.response.send_message(
                view=embeds.interaction_card("This isn't your shift!", level="warn"), ephemeral=True
            )
        if self._ended:
            return

        self.taps += 1
        await interaction.response.edit_message(
            view=self.show(
                "Rush Hour Tap", f"Taps: **{self.taps} / {self.target_taps}**\n\n-# Tap the button as fast as you can!"
            )
        )

    async def on_timeout(self) -> None:
        if not self._ended:
            self._ended = True
            won = self.taps >= self.target_taps
            mult = 1.0 if won else 0.5
            details = (
                f"Hit **{self.taps} / {self.target_taps}** sales in 5 seconds!"
                if won
                else f"Recorded **{self.taps} / {self.target_taps}** sales in 5 seconds."
            )
            await self.on_complete(
                None,
                passed=won,
                wage_multiplier=mult,
                details=details,
                message=self.message,
            )


class DealOrNoDealView(CardView):
    """Game 10: Deal or No Deal - Safe offer vs mystery case gamble."""

    def __init__(
        self,
        author_id: int,
        tier: str,
        on_complete: Callable,
    ):
        super().__init__(timeout=20.0)
        self.author_id = author_id
        self.tier = tier
        self.on_complete = on_complete
        self.message: discord.Message | None = None
        self._ended = False

        deal_btn = discord.ui.Button(
            label="🤝 Take Guaranteed Deal (75%)",
            style=discord.ButtonStyle.primary,
            custom_id="dnd_deal",
        )
        deal_btn.callback = self._deal_callback
        self.buttons.append(deal_btn)

        gamble_btn = discord.ui.Button(
            label="🎁 Open Mystery Box",
            style=discord.ButtonStyle.secondary,
            custom_id="dnd_box",
        )
        gamble_btn.callback = self._gamble_callback
        self.buttons.append(gamble_btn)

    async def _deal_callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.author_id:
            return await interaction.response.send_message(
                view=embeds.interaction_card("This isn't your shift!", level="warn"), ephemeral=True
            )
        if self._ended:
            return
        self._ended = True
        self.stop()

        await self.on_complete(
            interaction,
            passed=True,
            wage_multiplier=0.75,
            details="Accepted guaranteed investor contract (75% wage).",
            message=self.message,
        )

    async def _gamble_callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.author_id:
            return await interaction.response.send_message(
                view=embeds.interaction_card("This isn't your shift!", level="warn"), ephemeral=True
            )
        if self._ended:
            return
        self._ended = True
        self.stop()

        if self.tier in ("lemonade", "food_truck"):
            weights = [0.40, 0.40, 0.12, 0.08]
        elif self.tier in ("retail", "startup"):
            weights = [0.35, 0.40, 0.17, 0.08]
        else:
            weights = [0.30, 0.35, 0.22, 0.13]

        outcomes = [0.5, 1.0, 1.5, 2.0]
        mult = random.choices(outcomes, weights=weights, k=1)[0]
        won = mult >= 1.0

        await self.on_complete(
            interaction,
            passed=won,
            wage_multiplier=mult,
            details=f"Opened the mystery case and revealed a **{mult}x** wage multiplier!",
            message=self.message,
        )

    async def on_timeout(self) -> None:
        if not self._ended:
            self._ended = True
            await self.on_complete(
                None,
                passed=False,
                wage_multiplier=0.5,
                details="Offer expired! Defaulted to 50% wage.",
                message=self.message,
            )


class CashRegisterView(CardView):
    """Game 11: Cash Register - Work out the right change for a customer."""

    # (lowest item price, highest item price, bill the customer pays with)
    TIER_PRICES = {
        "lemonade": (10, 45, 100),
        "food_truck": (40, 220, 500),
        "retail": (120, 480, 1000),
        "startup": (120, 480, 1000),
        "corporation": (300, 1900, 5000),
    }

    def __init__(self, author_id: int, tier: str, on_complete: Callable):
        super().__init__(timeout=10.0 if tier == "corporation" else 12.0)
        self.author_id = author_id
        self.on_complete = on_complete
        self.message: discord.Message | None = None
        self._ended = False

        low, high, self.paid = self.TIER_PRICES.get(tier, self.TIER_PRICES["lemonade"])
        self.item_a = 5 * random.randint(low // 5, high // 5)
        self.item_b = 5 * random.randint(low // 5, high // 5)
        self.change = self.paid - self.item_a - self.item_b

        candidates = {
            self.paid - self.item_a,
            self.paid - self.item_b,
            self.change + 5,
            self.change - 5,
            self.change + 10,
            self.change - 10,
            self.change + 20,
        }
        candidates = [c for c in candidates if c > 0 and c != self.change]
        options = [self.change] + random.sample(candidates, 4)
        random.shuffle(options)

        for idx, val in enumerate(options):
            btn = discord.ui.Button(
                label=f"{val:,} coins", style=discord.ButtonStyle.secondary, custom_id=f"cash_{idx}"
            )
            btn.callback = self._make_callback(val)
            self.buttons.append(btn)

    def card(self) -> CardView:
        return self.render(
            discord.ui.TextDisplay("## Cash Register"),
            discord.ui.TextDisplay(
                f"A customer buys items for **{self.item_a:,}** and **{self.item_b:,}** coins "
                f"and pays with a **{self.paid:,}** coin bill.\n\n# Change due: ?"
            ),
            discord.ui.Separator(),
            discord.ui.TextDisplay(f"-# {self.timeout:g} seconds · pick the exact change to hand back"),
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                view=embeds.interaction_card("This isn't your shift!", level="warn"), ephemeral=True
            )
            return False
        return True

    def _make_callback(self, val: int):
        async def button_callback(interaction: discord.Interaction):
            if self._ended:
                return
            self._ended = True
            self.stop()

            if val == self.change:
                await self.on_complete(
                    interaction,
                    passed=True,
                    wage_multiplier=1.0,
                    details=f"Counted out **{self.change:,} coins** of change correctly!",
                    message=self.message,
                )
            else:
                await self.on_complete(
                    interaction,
                    passed=False,
                    wage_multiplier=0.5,
                    details=f"Wrong change ({val:,} coins). The right change was **{self.change:,} coins**.",
                    message=self.message,
                )

        return button_callback

    async def on_timeout(self) -> None:
        if not self._ended:
            self._ended = True
            await self.on_complete(
                None,
                passed=False,
                wage_multiplier=0.5,
                details=f"Time expired! The change was **{self.change:,} coins**.",
                message=self.message,
            )


class StockShelvesView(CardView):
    """Game 12: Stock the Shelves - Send each item to the shelf it belongs on."""

    SHELVES = {
        "Fruit": ["🍎", "🍌", "🍇", "🍓", "🍊", "🍍"],
        "Drinks": ["🥤", "☕", "🧃", "🍺", "🥛", "🍷"],
        "Snacks": ["🍪", "🍩", "🍿", "🥨", "🍫", "🧁"],
        "Tech": ["💻", "📱", "🎧", "⌨️", "🖱️", "🔋"],
    }

    def __init__(self, author_id: int, tier: str, on_complete: Callable):
        super().__init__(timeout=18.0 if tier == "corporation" else 20.0, per_row=4)
        self.author_id = author_id
        self.on_complete = on_complete
        self.message: discord.Message | None = None
        self._ended = False

        rounds = 4 if tier in ("lemonade", "food_truck") else (5 if tier in ("retail", "startup") else 6)
        every_item = [(shelf, item) for shelf, items in self.SHELVES.items() for item in items]
        self.items = random.sample(every_item, rounds)
        self.step = 0
        self.strikes = 0

        shelves = list(self.SHELVES)
        random.shuffle(shelves)
        for idx, shelf in enumerate(shelves):
            btn = discord.ui.Button(
                label=shelf,
                style=discord.ButtonStyle.secondary,
                custom_id=f"shelf_{idx}",
            )
            btn.callback = self._make_callback(shelf)
            self.buttons.append(btn)

    def card(self) -> CardView:
        return self.render(
            discord.ui.TextDisplay("## Stock the Shelves"),
            discord.ui.TextDisplay(
                f"Which shelf does this go on?\n\n# {self.items[self.step][1]}\n\n"
                f"Shelved: **{self.step} / {len(self.items)}**\nMistakes: **{self.strikes} / 2**"
            ),
            discord.ui.Separator(),
            discord.ui.TextDisplay(f"-# {self.timeout:g} seconds · pick the matching shelf"),
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                view=embeds.interaction_card("This isn't your shift!", level="warn"), ephemeral=True
            )
            return False
        return True

    def _make_callback(self, shelf: str):
        async def button_callback(interaction: discord.Interaction):
            if self._ended:
                return

            if shelf == self.items[self.step][0]:
                self.step += 1
                if self.step >= len(self.items):
                    self._ended = True
                    self.stop()
                    return await self.on_complete(
                        interaction,
                        passed=True,
                        wage_multiplier=1.0,
                        details=f"Every item is on the right shelf! Stocked **{len(self.items)}** items.",
                        message=self.message,
                    )
            else:
                self.strikes += 1
                if self.strikes >= 2:
                    self._ended = True
                    self.stop()
                    return await self.on_complete(
                        interaction,
                        passed=False,
                        wage_multiplier=0.5,
                        details=f"Misplaced 2 items! Stocked {self.step}/{len(self.items)}.",
                        message=self.message,
                    )

            await interaction.response.edit_message(view=self.card())

        return button_callback

    async def on_timeout(self) -> None:
        if not self._ended:
            self._ended = True
            await self.on_complete(
                None,
                passed=False,
                wage_multiplier=0.5,
                details=f"Time expired! Stocked {self.step}/{len(self.items)} items.",
                message=self.message,
            )


class SpotFakeBillView(CardView):
    """Game 13: Spot the Fake Bill - Find the counterfeit among the bills."""

    MARKS = [("🧵", "thread"), ("✨", "hologram"), ("💧", "watermark"), ("🔍", "microprint")]
    DENOMINATIONS = [10, 20, 50, 100, 200, 500]

    def __init__(self, author_id: int, tier: str, on_complete: Callable):
        super().__init__(timeout=10.0 if tier == "corporation" else 14.0)
        self.author_id = author_id
        self.on_complete = on_complete
        self.message: discord.Message | None = None
        self._ended = False

        bill_count = 4 if tier in ("lemonade", "food_truck") else (5 if tier in ("retail", "startup") else 6)
        marks = [m[0] for m in self.MARKS[: 3 if bill_count == 4 else 4]]
        self.marks = self.MARKS[: len(marks)]
        self.fake = random.randrange(bill_count)

        self.bills: list[str] = []
        for i in range(bill_count):
            shown = marks[:]
            if i == self.fake:
                shown.remove(random.choice(shown))
            random.shuffle(shown)
            self.bills.append(f"**Bill {i + 1}** · {random.choice(self.DENOMINATIONS)} coins · {' '.join(shown)}")
            btn = discord.ui.Button(label=f"Bill {i + 1}", style=discord.ButtonStyle.secondary, custom_id=f"fake_{i}")
            btn.callback = self._make_callback(i)
            self.buttons.append(btn)

    def card(self) -> CardView:
        legend = " · ".join(f"{emo} {name}" for emo, name in self.marks)
        return self.render(
            discord.ui.TextDisplay("## Spot the Fake Bill"),
            discord.ui.TextDisplay("One of these bills is counterfeit.\n\n" + "\n".join(self.bills)),
            discord.ui.Separator(),
            discord.ui.TextDisplay(f"-# {self.timeout:g} seconds · a genuine bill shows every mark: {legend}"),
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                view=embeds.interaction_card("This isn't your shift!", level="warn"), ephemeral=True
            )
            return False
        return True

    def _make_callback(self, idx: int):
        async def button_callback(interaction: discord.Interaction):
            if self._ended:
                return
            self._ended = True
            self.stop()

            if idx == self.fake:
                await self.on_complete(
                    interaction,
                    passed=True,
                    wage_multiplier=1.0,
                    details=f"Caught the counterfeit: **Bill {self.fake + 1}** was missing a security mark!",
                    message=self.message,
                )
            else:
                await self.on_complete(
                    interaction,
                    passed=False,
                    wage_multiplier=0.5,
                    details=f"Bill {idx + 1} was genuine. The fake was **Bill {self.fake + 1}**.",
                    message=self.message,
                )

        return button_callback

    async def on_timeout(self) -> None:
        if not self._ended:
            self._ended = True
            await self.on_complete(
                None,
                passed=False,
                wage_multiplier=0.5,
                details=f"Time expired! The fake was **Bill {self.fake + 1}**.",
                message=self.message,
            )


class ShiftSelectView(CardView):
    """Select menu for choosing from all 13 business shift minigames."""

    def __init__(self, author_id: int, on_select: Callable, on_unused: Callable | None = None):
        super().__init__(timeout=45.0)
        self.author_id = author_id
        self.on_select = on_select
        self.on_unused = on_unused
        self.picked = False
        self.message: discord.Message | None = None

        options = [
            discord.SelectOption(
                label="Random Shift Task",
                value="random",
                description="Let management assign your task randomly",
                emoji="🎲",
                default=True,
            ),
            discord.SelectOption(
                label="Emoji Memory",
                value="emoji_memory",
                description="Memorize the item before it vanishes",
                emoji="🧠",
            ),
            discord.SelectOption(
                label="Word Unscramble",
                value="word_unscramble",
                description="Spell scrambled commercial terms",
                emoji="🔤",
            ),
            discord.SelectOption(
                label="Math Rush",
                value="math_rush",
                description="Quick mental arithmetic calculation",
                emoji="🧮",
            ),
            discord.SelectOption(
                label="Higher or Lower",
                value="higher_or_lower",
                description="Predict supply and stock price trends",
                emoji="📈",
            ),
            discord.SelectOption(
                label="Customer Order Rush",
                value="customer_order",
                description="Serve items in matching order sequence",
                emoji="🧾",
            ),
            discord.SelectOption(
                label="Odd One Out",
                value="odd_one_out",
                description="Spot the single different item in the grid",
                emoji="👀",
            ),
            discord.SelectOption(
                label="Price Is Right",
                value="price_is_right",
                description="Bid closest to value without going over",
                emoji="💲",
            ),
            discord.SelectOption(
                label="Sequence Repeat",
                value="sequence_repeat",
                description="Repeat the flashed color sequence",
                emoji="🔁",
            ),
            discord.SelectOption(
                label="Rush Hour Tap",
                value="rush_hour_tap",
                description="Tap the register as fast as possible in 5s",
                emoji="⚡",
            ),
            discord.SelectOption(
                label="Deal or No Deal",
                value="deal_or_nodeal",
                description="Take guaranteed cash or gamble mystery case",
                emoji="🤝",
            ),
            discord.SelectOption(
                label="Cash Register",
                value="cash_register",
                description="Hand back the exact change",
                emoji="💵",
            ),
            discord.SelectOption(
                label="Stock the Shelves",
                value="stock_shelves",
                description="Put every item on the right shelf",
                emoji="🛒",
            ),
            discord.SelectOption(
                label="Spot the Fake Bill",
                value="fake_bill",
                description="Find the counterfeit bill",
                emoji="🕵️",
            ),
        ]

        select = discord.ui.Select(
            placeholder="Select your shift minigame...",
            min_values=1,
            max_values=1,
            options=options,
            custom_id="shift_select_menu",
        )
        select.callback = self._on_select_callback
        self.buttons.append(select)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                view=embeds.interaction_card("This shift menu isn't for you!", level="warn"), ephemeral=True
            )
            return False
        return True

    async def _on_select_callback(self, interaction: discord.Interaction):
        if self.picked:
            return await interaction.response.defer()
        self.picked = True
        self.stop()
        select = interaction.data.get("values", ["random"])[0]  # type: ignore
        await self.on_select(interaction, select)

    async def on_timeout(self) -> None:
        # No minigame was picked, so the shift was never worked: hand it back.
        if not self.picked and self.on_unused:
            await self.on_unused(self.message)


# =========================================================================
# Partner & Management Views
# =========================================================================


class PartnerInviteView(CardView):
    """Accept or decline a business partnership offer."""

    def __init__(
        self,
        bot: Any,
        business_id: int,
        owner_id: int,
        target_id: int,
        business_name: str,
        cut_percent: int,
    ):
        super().__init__(timeout=60.0)
        self.bot = bot
        self.business_id = business_id
        self.owner_id = owner_id
        self.target_id = target_id
        self.business_name = business_name
        self.cut_percent = cut_percent

        accept = discord.ui.Button(label="Accept Partnership", style=discord.ButtonStyle.success)
        accept.callback = self.accept
        decline = discord.ui.Button(label="Decline", style=discord.ButtonStyle.secondary)
        decline.callback = self.decline
        self.buttons.extend([accept, decline])

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.target_id:
            await interaction.response.send_message(
                view=embeds.interaction_card("This partnership invitation is not for you!", level="warn"),
                ephemeral=True,
            )
            return False
        return True

    async def accept(self, interaction: discord.Interaction):
        for button in self.buttons:
            button.disabled = True
        self.stop()

        success = await self.bot.businessesdb.add_partner(
            self.business_id,
            self.target_id,
            self.cut_percent,
        )
        if success:
            text = (
                f"## Partnership Established\n"
                f"<:biz_team:1561504918739619931> {interaction.user.mention} is now an official partner in **{self.business_name}**!\n\n"
                f"**Agreed Split**\n{self.cut_percent}% of all revenue disbursements."
            )
        else:
            text = "Failed to complete partnership."
        await interaction.response.edit_message(view=self.render(discord.ui.TextDisplay(text)))

    async def decline(self, interaction: discord.Interaction):
        for button in self.buttons:
            button.disabled = True
        self.stop()
        text = f"{interaction.user.mention} declined the partnership invitation."
        await interaction.response.edit_message(view=self.render(discord.ui.TextDisplay(text)))


class SellConfirmView(CardView):
    """Confirmation modal for liquidating a business."""

    def __init__(self, author_id: int):
        super().__init__(timeout=30.0)
        self.author_id = author_id
        self.confirmed = False

        confirm = discord.ui.Button(label="Confirm Sale (50% Refund)", style=discord.ButtonStyle.danger)
        confirm.callback = self.confirm
        cancel = discord.ui.Button(label="Cancel", style=discord.ButtonStyle.secondary)
        cancel.callback = self.cancel
        self.buttons.extend([confirm, cancel])

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                view=embeds.interaction_card("This isn't your business!", level="warn"), ephemeral=True
            )
            return False
        return True

    async def confirm(self, interaction: discord.Interaction):
        self.confirmed = True
        for button in self.buttons:
            button.disabled = True
        self.stop()
        await interaction.response.defer()

    async def cancel(self, interaction: discord.Interaction):
        self.confirmed = False
        for button in self.buttons:
            button.disabled = True
        self.stop()
        await interaction.response.edit_message(view=self.render(discord.ui.TextDisplay("Sale cancelled.")))


def _short_number(n: int) -> str:
    """1234 -> 1.2K, 5600000 -> 5.6M."""
    for size, suffix in ((1_000_000_000_000, "T"), (1_000_000_000, "B"), (1_000_000, "M"), (1_000, "K")):
        if abs(n) >= size:
            return f"{n / size:.1f}".rstrip("0").rstrip(".") + suffix
    return f"{n:,}"


# =========================================================================
# Business Cog
# =========================================================================


def _license_price() -> int:
    """What the store charges for a Business License (the only place to buy one)."""
    from commands.fun.economy.store import STORE_ITEMS, get_dynamic_price

    return get_dynamic_price(STORE_ITEMS["business_license"])


class Business(commands.Cog):
    """Commercial enterprise command suite."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        # user id -> when their open shift started (menu or minigame still running)
        self._open_shifts: dict[int, float] = {}

    @staticmethod
    def _shift_wage_from_hourly(hourly_rate: int) -> int:
        return max(1, int(round(hourly_rate * BUSINESS_SHIFT_WAGE_MULTIPLIER)))

    @staticmethod
    def _shift_cooldown_minutes() -> int:
        return max(1, WORK_COOLDOWN_SECONDS // 60)

    @commands.hybrid_group(
        name="business",
        fallback="profile",
        aliases=["biz"],
        description="Manage commercial enterprises, passive revenue, and work shifts",
        extras={
            "bot": "none",
            "syntax": "{prefix}business [view/work/collect/upgrade/invite/sell/tasks] [args]",
            "example": "{prefix}business",
        },
        invoke_without_command=True,
    )
    @commands.guild_only()
    @app_commands.rename(user_query="member")
    @app_commands.describe(user_query="Whose business to view (defaults to yours)")
    async def business(self, ctx: commands.Context, *, user_query: discord.Member | None = None) -> None:
        """View your commercial business enterprise or another member's enterprise."""
        target = ctx.author
        if user_query:
            found = await self.bot.find.member(ctx.guild, user_query)
            if found.found:
                target = found.result
            else:
                return await embeds.warn(ctx, found.error)

        biz = await self.bot.businessesdb.get_user_business(target.id)
        if not biz:
            if target.id != ctx.author.id:
                return await embeds.warn(ctx, f"**{target.name}** does not own or partner in any business.")
            if await self.bot.businessesdb.has_license(target.id):
                body = (
                    "You own a Business License but haven't started a business yet.\n"
                    "-# See the businesses with `/business list` and buy one from `/store`"
                )
                title = "Business License active"
            else:
                body = (
                    "A Business License lets you own a business, earn coins every hour and take partners.\n"
                    f"**Cost** {_license_price():,} coins (one-time)\n"
                    f"**Needs** business level {LICENSE_LEVEL} (`/economy level`)\n"
                    "-# Buy it from `/store` · See the businesses with `/business list`"
                )
                title = "No Business License"
            view = embeds_cv2.view(
                discord.ui.TextDisplay(f"### {title}"), discord.ui.Separator(), discord.ui.TextDisplay(body)
            )
            return await embeds_cv2.send(ctx, view)

        tier_info = biz["tier_info"]
        level = biz["level"]
        role = "Owner" if biz["role"] == "owner" else f"Partner ({biz['my_cut']}% cut)"
        streak_bonus = biz["streak_bonus_pct"]

        income = f"{EMOTE_CASHOUT} {biz['effective_hourly_rate']:,} coins/hr"
        if streak_bonus > 0:
            income += f" (+{streak_bonus}%)"
        if biz.get("can_collect"):
            collection = f"{EMOTE_CASHOUT} Ready · {biz['accrued_hours']}h accrued"
        else:
            rem_m = max(1, math.ceil(int(biz.get("seconds_to_collect", 0)) / 60))
            collection = f"{EMOTE_CLOCK} Locked · {rem_m}m left"
        partners = "\n".join(
            [f"Owner {biz['owner_cut'] if biz['partners'] else 100}%"]
            + [f"<@{p['user_id']}> {p['cut_percent']}%" for p in biz["partners"]]
        )

        top = discord.ui.Container(
            header(
                biz["name"],
                f"{tier_info['name']} · Level {level}/5 · {role} · Lifetime {biz.get('lifetime_earnings', 0):,} coins",
                tier_info.get("emote", ""),
            ),
            discord.ui.MediaGallery(discord.MediaGalleryItem("attachment://level.png")),
        )
        details = [f"**Income**\n{income}", f"**Collection**\n{collection}", f"**Partners**\n{partners}"]
        if biz["streak_days"] > 0:
            details.append(f"**Streak**\n{biz['streak_days']} day(s) · +{streak_bonus}%")
        children: list[discord.ui.Item] = []
        for i, text in enumerate(details):
            if i:
                children.append(discord.ui.Separator())
            children.append(discord.ui.TextDisplay(text))
        view = discord.ui.LayoutView()
        view.add_item(top)
        view.add_item(discord.ui.Container(*children))
        colour = emoji_colour(await fetch_emoji(self.bot, tier_info.get("emote", "")))
        await embeds_cv2.send(ctx, view, file=level_bar(level, colour))

    # =========================================================================
    # Subcommand: view (Inspection of tiers, businesses, or IDs)
    # =========================================================================
    @business.command(
        name="view",
        aliases=["inspect", "info"],
        description="Inspect business tier specifications, level tables, or enterprise stats",
        extras={
            "bot": "none",
            "syntax": "{prefix}business view [tier/id/user]",
            "example": "{prefix}business view food_truck",
        },
    )
    @commands.guild_only()
    @app_commands.describe(query="A member or business name to look up")
    async def business_view(self, ctx: commands.Context, *, query: str | None = None) -> None:
        """Inspect a business tier, a specific business ID, or a user's enterprise."""

        if not query:
            return await self.business(ctx)

        # 1. Tier query lookup
        tier_data = resolve_tier(query)
        if tier_data:
            tier_name = tier_data["name"]
            t_emote = tier_data.get("emote", "")
            cost = tier_data["cost"]
            base_rate = tier_data["base_rate"]
            rates = tier_data.get("rates", {})
            upgrades = tier_data.get("upgrades", {})

            lines = []
            for lvl in range(1, 6):
                r = rates.get(lvl, base_rate)
                up_cost = upgrades.get(lvl, None)
                if lvl == 1:
                    lines.append(f"Level 1: **{r:,}** coins/hr (Base tier)")
                else:
                    lines.append(f"Level {lvl}: **{r:,}** coins/hr (Upgrade: **{up_cost:,}** coins)")

            shift_wage = self._shift_wage_from_hourly(base_rate)
            shift_cooldown_min = self._shift_cooldown_minutes()
            view = layout(
                discord.ui.Container(header(tier_name, f"Purchase Price {cost:,} coins", t_emote)),
                blocks(
                    f"**Hourly Rate**\n{base_rate:,} coins/hr",
                    f"**Work Shift Wage**\n{shift_wage:,} coins / {shift_cooldown_min}m shift",
                    "**Level Progression**\n" + "\n".join(lines),
                    footer=f"Buy with `{ctx.prefix}store buy {tier_data['key']}`",
                ),
            )
            return await embeds_cv2.send(ctx, view)

        # 2. Numeric Business ID lookup
        if query.isdigit():
            biz_id = int(query)
            all_biz = await self.bot.businessesdb.list_all_businesses()
            target_biz = next((b for b in all_biz if b["id"] == biz_id), None)
            if target_biz:
                t_info = target_biz.get("tier_info", {})
                t_emote = t_info.get("emote", "")
                view = layout(
                    discord.ui.Container(
                        header(target_biz["name"], f"ID #{biz_id}", t_emote),
                    ),
                    blocks(
                        f"**Tier**\n{t_info.get('name', target_biz['tier'])} · Level {target_biz['level']}/5",
                        f"**Owner**\n<@{target_biz['owner_id']}>",
                        f"**Total Invested**\n{target_biz.get('total_invested', 0):,} coins",
                        f"**Lifetime Revenue**\n{target_biz.get('lifetime_earnings', 0):,} coins",
                    ),
                )
                return await embeds_cv2.send(ctx, view)

        # 3. User mention or username lookup
        return await self.business(ctx, user_query=query)

    # =========================================================================
    # Subcommand: list
    # =========================================================================
    @business.command(
        name="list",
        aliases=["tiers", "catalog"],
        description="View all available business tiers, costs, and upgrade paths",
        extras={
            "bot": "none",
            "syntax": "{prefix}business list",
            "example": "{prefix}business list",
        },
    )
    @commands.guild_only()
    async def business_list(self, ctx: commands.Context) -> None:
        """Display the complete catalog of commercial business tiers."""
        top = discord.ui.Container(
            discord.ui.TextDisplay("## Commercial Enterprise Catalog"),
            discord.ui.TextDisplay(
                "Establish and manage your commercial empire for passive hourly income and interactive work shifts."
            ),
            discord.ui.TextDisplay(
                f"-# Permanent license required: `{ctx.prefix}buy business_license` (Cost: 1,000,000 coins)"
            ),
        )

        shift_cooldown_min = self._shift_cooldown_minutes()
        tiers: list[discord.ui.Item] = []
        for key, data in BUSINESS_TIERS.items():
            r_l1 = data["rates"].get(1, data["base_rate"])
            r_l5 = data["rates"].get(5, r_l1)
            shift_wage = self._shift_wage_from_hourly(r_l1)
            lines = (
                f"### {data['name']}",
                f"**Purchase Cost**: **{data['cost']:,}** coins\n"
                f"**Revenue**: **{r_l1:,}** to **{r_l5:,}** coins/hr (L1 to L5)\n"
                f"**Work Wage**: **{shift_wage:,}** coins / {shift_cooldown_min}m shift\n"
                f"-# Purchase: `{ctx.prefix}buy {key}`",
            )
            thumb = emoji_thumbnail(data.get("emote", ""))
            if tiers:
                tiers.append(discord.ui.Separator())
            if thumb:
                tiers.append(discord.ui.Section(*lines, accessory=thumb))
            else:
                tiers.append(discord.ui.TextDisplay("\n".join(lines)))

        await embeds_cv2.send(ctx, layout(top, discord.ui.Container(*tiers)))

    # =========================================================================
    # Subcommand: upgrade
    # =========================================================================
    @business.command(
        name="upgrade",
        description="Upgrade your business to the next level to boost hourly revenue",
        extras={
            "bot": "none",
            "syntax": "{prefix}business upgrade",
            "example": "{prefix}business upgrade",
        },
    )
    @commands.guild_only()
    async def business_upgrade(self, ctx: commands.Context) -> None:
        """Upgrade business level (Levels 1 to 5)."""
        biz = await self.bot.businessesdb.get_user_business(ctx.author.id)
        if not biz:
            return await embeds.warn(
                ctx, f"You don't own a business! Establish one with `{ctx.prefix}store buy <business>`."
            )
        if biz["role"] != "owner":
            return await embeds.warn(ctx, "Only the business owner can purchase enterprise upgrades!")

        res = await self.bot.businessesdb.upgrade_business(biz["id"], ctx.author.id)
        if not res.get("success"):
            err = res.get("error")
            if err in ("already_max_level", "max_level"):
                return await embeds.warn(ctx, f"**{biz['name']}** is already at maximum level (**Level 5**)!")
            if err == "insufficient_wallet":
                needed = res.get("needed", 0)
                wallet = res.get("wallet", 0)
                return await embeds.warn(
                    ctx,
                    f"You need **{needed:,}** coins to upgrade, but only have **{wallet:,}** in your wallet!",
                )
            return await embeds.warn(ctx, "Failed to complete business upgrade.")

        tier_info = biz["tier_info"]
        view = layout(
            discord.ui.Container(
                header(
                    "Enterprise Upgraded", f"{biz['name']} is now Level {res['new_level']}", tier_info.get("emote", "")
                )
            ),
            blocks(
                f"**Hourly Rate**\n{res['new_rate']:,} coins/hr",
                f"**Upgrade Fee**\n{res['cost']:,} coins",
            ),
        )
        await embeds_cv2.send(ctx, view)

    # =========================================================================
    # Subcommand: collect (revenue cycle)
    # =========================================================================
    @business.command(
        name="claim",
        aliases=["collect", "payout"],
        description="Claim your business revenue and pay your partners their share",
        extras={
            "bot": "none",
            "syntax": "{prefix}business claim",
            "example": "{prefix}business claim",
        },
    )
    @commands.guild_only()
    async def business_collect(self, ctx: commands.Context) -> None:
        """Collect accrued revenue when the collection window is ready."""
        biz = await self.bot.businessesdb.get_user_business(ctx.author.id)
        if not biz:
            return await embeds.warn(
                ctx, f"You don't own or work at any business! Start one with `{ctx.prefix}store buy <business>`."
            )

        res = await self.bot.businessesdb.collect_revenue(biz["id"], ctx.author.id)
        if not res.get("success"):
            err = res.get("error")
            if err == "too_early":
                seconds_left = res.get("seconds_left")
                if seconds_left is None:
                    seconds_left = res.get("mins_left", 1) * 60
                unix_timestamp = int(time.time() + max(1, seconds_left))
                return await embeds.warn(
                    ctx,
                    f"You can collect **revenue** again <t:{unix_timestamp}:R>",
                )
            return await embeds.warn(ctx, "Failed to collect business revenue.")

        total_earnings = res["total_earnings"]
        hours = res["hours_collected"]
        dist = res["distribution"]
        streak = res["streak_days"]
        streak_bonus = res["streak_bonus_pct"]

        if self.bot.economydb:
            for d in dist:
                amount = int(d.get("amount", 0))
                if amount <= 0:
                    continue
                try:
                    await self.bot.economydb.log_event(
                        int(d["user_id"]),
                        "business_collect",
                        bet_amount=0,
                        payout_amount=amount,
                        profit=amount,
                        multiplier=1.0,
                        metadata={
                            "business_id": int(biz["id"]),
                            "business_name": str(biz["name"]),
                            "hours_collected": int(hours),
                            "cut_percent": int(d.get("cut_percent", 0)),
                            "role": str(d.get("role", "member")),
                            "total_collected": int(total_earnings),
                        },
                    )
                except Exception:
                    log.exception("business_collect failed")

        # Everyone paid from the claim earns business XP.
        for d in dist:
            if int(d.get("amount", 0)) > 0:
                try:
                    await self.bot.businessesdb.add_business_xp(int(d["user_id"]), XP_CLAIM)
                except Exception:
                    log.exception("business_collect failed")

        lines = []
        for d in dist:
            u_mention = f"<@{d['user_id']}>"
            r_label = "Owner" if d["role"] == "owner" else "Partner"
            lines.append(f"{u_mention} ({r_label} · {d['cut_percent']}%): **+{d['amount']:,}** coins")

        hour_word = "hour" if hours == 1 else "hours"
        view = layout(
            discord.ui.Container(
                header(
                    "Revenue Collected",
                    f"{biz['name']} · {total_earnings:,} coins across {hours} accrued {hour_word}",
                    biz["tier_info"].get("emote", ""),
                )
            ),
            blocks(
                "**Disbursement**\n" + "\n".join(lines),
                footer=f"Streak: {streak} day(s) (+{streak_bonus}% bonus) • Lifetime: {res['lifetime_earnings']:,} coins",
            ),
        )
        await embeds_cv2.send(ctx, view)

    # =========================================================================
    # Subcommand: name
    # =========================================================================
    async def _handle_business_name(self, ctx: commands.Context, new_name: str | None = None) -> None:
        biz = await self.bot.businessesdb.get_user_business(ctx.author.id)

        if not new_name:
            if not biz:
                return await embeds.warn(
                    ctx, f"You don't have a business yet! Purchase one with `{ctx.prefix}store buy <business>`."
                )
            return await embeds.info(
                ctx,
                f"**Business Name**: **{biz['name']}**\n"
                f"Change your business name for **{RENAME_COST:,}** coins with `{ctx.prefix}business name <new name>`.",
            )

        if not biz:
            return await embeds.warn(
                ctx, f"You don't have a business yet! Purchase one with `{ctx.prefix}store buy <business>`."
            )

        if biz["role"] != "owner":
            return await embeds.warn(ctx, "Only the business owner can rename the enterprise!")

        res = await self.bot.businessesdb.rename_business(biz["id"], ctx.author.id, new_name)
        if not res.get("success"):
            err = res.get("error")
            if err == "name_too_long":
                return await embeds.warn(
                    ctx, f"Business names cannot exceed **32 characters** (yours was {res.get('length')})."
                )
            if err == "name_empty":
                return await embeds.warn(ctx, "Please provide a valid, non-empty business name.")
            if err == "insufficient_wallet":
                needed = res.get("needed", RENAME_COST)
                wallet = res.get("wallet", 0)
                return await embeds.warn(
                    ctx,
                    f"Renaming costs **{needed:,}** coins, but you only have **{wallet:,}** in your wallet!",
                )
            return await embeds.warn(ctx, "Failed to rename business.")

        view = layout(
            discord.ui.Container(
                header(
                    "Business Renamed", f"{res['name']} for {res['cost']:,} coins", biz["tier_info"].get("emote", "")
                )
            )
        )
        await embeds_cv2.send(ctx, view)

    @business.command(
        name="name",
        aliases=["rename"],
        description="Rename your business enterprise for 50,000 coins",
        extras={
            "bot": "none",
            "syntax": "{prefix}business name [new name]",
            "example": "{prefix}business name Sunshine Enterprise",
        },
    )
    @commands.guild_only()
    @app_commands.describe(new_name="New name for your business (leave empty to view it)")
    async def business_name(self, ctx: commands.Context, *, new_name: str | None = None) -> None:
        await self._handle_business_name(ctx, new_name)

    # =========================================================================
    # Subcommand: invite
    # =========================================================================
    @business.command(
        name="invite",
        aliases=["hire", "partner"],
        description="Invite a licensed player to become your business partner",
        extras={
            "bot": "none",
            "syntax": "{prefix}business invite @user",
            "example": "{prefix}business invite @friend",
        },
    )
    @commands.guild_only()
    @app_commands.rename(user_query="member")
    @app_commands.describe(user_query="The licensed member to invite as a partner")
    async def business_invite(self, ctx: commands.Context, *, user_query: discord.Member | None = None) -> None:
        """Invite a member with a business license to become your business partner."""
        if not user_query:
            return await show_command_help(ctx)

        found = await self.bot.find.member(ctx.guild, user_query)
        if not found.found:
            return await embeds.warn(ctx, found.error)
        target: discord.Member = found.result

        if target.bot:
            return await embeds.warn(ctx, "You cannot partner with bots!")

        biz = await self.bot.businessesdb.get_user_business(ctx.author.id)
        if not biz or biz["role"] != "owner":
            return await embeds.warn(ctx, "You must be a **business owner** to invite partners!")

        check_res = await self.bot.businessesdb.can_invite_partner(biz["id"], ctx.author.id, target.id)
        if not check_res.get("allowed"):
            err = check_res.get("error")
            if err == "cannot_invite_self":
                return await embeds.warn(ctx, "You cannot invite yourself as a partner!")
            if err == "max_partners_reached":
                return await embeds.warn(ctx, f"Your business already has the maximum of **{MAX_PARTNERS} partners**!")
            if err == "target_no_license":
                return await embeds.warn(
                    ctx,
                    f"**{target.name}** does not have a {EMOTE_LICENSE} **Business License**!\n"
                    f"They must buy a license from the store (**{_license_price():,}** coins) before partnering.",
                )
            if err == "target_already_has_business":
                return await embeds.warn(
                    ctx,
                    f"**{target.name}** already owns or is a partner in another business!\n"
                    f"Players can only be in one business at a time.",
                )
            if err == "insufficient_cut_headroom":
                return await embeds.warn(
                    ctx,
                    f"Existing partner cuts already total **{check_res.get('current_cut_sum')}%** (maximum allowed is 40%).\n"
                    f"Lower an existing partner's split with `{ctx.prefix}business split @user <pct>` before adding another partner.",
                )
            return await embeds.warn(ctx, "Cannot invite this user as partner.")

        cut_percent = check_res["cut"]
        view = PartnerInviteView(
            self.bot,
            biz["id"],
            ctx.author.id,
            target.id,
            biz["name"],
            cut_percent,
        )

        view.render(
            header(
                "Business Partnership Offer",
                f"{ctx.author.name} invited {target.name} to join {biz['name']}",
                biz["tier_info"].get("emote", ""),
            ),
            discord.ui.Separator(),
            discord.ui.TextDisplay(f"{target.mention}, you have been invited to join **{biz['name']}** as a partner!"),
            discord.ui.TextDisplay(f"**Enterprise**\n{biz['tier_info']['name']} (Level {biz['level']})"),
            discord.ui.TextDisplay(f"**Starting Profit Split**\n{cut_percent}% of all revenue"),
            discord.ui.TextDisplay("-# Click Accept or Decline within 60 seconds."),
        )
        await ctx.send(view=view, allowed_mentions=embeds.ALLOWED_MENTIONS)

    # =========================================================================
    # Subcommand: split
    # =========================================================================
    @business.command(
        name="split",
        aliases=["cut"],
        description="Adjust an active partner's profit share percentage (1% to 40%)",
        extras={
            "bot": "none",
            "syntax": "{prefix}business split @user <percent>",
            "example": "{prefix}business split @friend 15",
        },
    )
    @commands.guild_only()
    @app_commands.rename(user_query="member")
    @app_commands.describe(user_query="The partner whose share to change", percent="Their new profit share, 1 to 40")
    async def business_split(
        self,
        ctx: commands.Context,
        user_query: discord.Member | None = None,
        percent: app_commands.Range[int, 1, 40] | None = None,
    ) -> None:
        """Adjust a partner's cut percentage."""
        if not user_query or percent is None:
            return await show_command_help(ctx)

        found = await self.bot.find.member(ctx.guild, user_query)
        if not found.found:
            return await embeds.warn(ctx, found.error)
        target: discord.Member = found.result

        biz = await self.bot.businessesdb.get_user_business(ctx.author.id)
        if not biz or biz["role"] != "owner":
            return await embeds.warn(ctx, "Only the business owner can adjust partner profit cuts!")

        res = await self.bot.businessesdb.set_partner_cut(biz["id"], ctx.author.id, target.id, percent)
        if not res.get("success"):
            err = res.get("error")
            if err in ("target_not_partner", "not_a_partner"):
                return await embeds.warn(ctx, f"**{target.name}** is not a partner in your business!")
            if err == "invalid_cut":
                return await embeds.warn(ctx, "Cut must be between **1%** and **40%**!")
            if err in ("exceeds_max_total", "exceeds_max_split"):
                return await embeds.warn(
                    ctx,
                    f"Total partner cuts cannot exceed **{MAX_PARTNER_CUT_TOTAL}%**! Current total is **{res.get('current_total')}%**.",
                )
            return await embeds.warn(ctx, "Could not update partner split.")

        view = layout(
            discord.ui.Container(
                header("Partner Cut Updated", biz["name"], biz["tier_info"].get("emote", "")),
            ),
            blocks(
                f"{EMOTE_TEAM} Updated **{target.name}**'s profit cut to **{percent}%**!",
                f"**Owner Retained Cut**\n{res['owner_cut']}%",
            ),
        )
        await embeds_cv2.send(ctx, view)

    # =========================================================================
    # Subcommand: kick
    # =========================================================================
    @business.command(
        name="kick",
        aliases=["fire"],
        description="Remove a partner from your business enterprise",
        extras={
            "bot": "none",
            "syntax": "{prefix}business kick @user",
            "example": "{prefix}business kick @friend",
        },
    )
    @commands.guild_only()
    @app_commands.rename(user_query="member")
    @app_commands.describe(user_query="The partner to remove from your business")
    async def business_kick(self, ctx: commands.Context, *, user_query: discord.Member | None = None) -> None:
        """Remove a partner from the business."""
        if not user_query:
            return await show_command_help(ctx)

        found = await self.bot.find.member(ctx.guild, user_query)
        if not found.found:
            return await embeds.warn(ctx, found.error)
        target: discord.Member = found.result

        biz = await self.bot.businessesdb.get_user_business(ctx.author.id)
        if not biz or biz["role"] != "owner":
            return await embeds.warn(ctx, "Only the business owner can remove partners!")

        partners = [p["user_id"] for p in biz["partners"]]
        if target.id not in partners:
            return await embeds.warn(ctx, f"**{target.name}** is not an active partner in your enterprise!")

        removed = await self.bot.businessesdb.remove_partner(biz["id"], target.id)
        if not removed:
            return await embeds.warn(ctx, "Failed to remove partner.")

        view = layout(
            discord.ui.Container(
                header(
                    "Partner Removed",
                    f"Removed {target.name} from {biz['name']}",
                    biz["tier_info"].get("emote", ""),
                )
            )
        )
        await embeds_cv2.send(ctx, view)

    # =========================================================================
    # Subcommand: leave
    # =========================================================================
    @business.command(
        name="leave",
        aliases=["resign", "quit"],
        description="Resign as a partner from your current business enterprise",
        extras={
            "bot": "none",
            "syntax": "{prefix}business leave",
            "example": "{prefix}business leave",
        },
    )
    @commands.guild_only()
    async def business_leave(self, ctx: commands.Context) -> None:
        """Resign from a partnership."""
        biz = await self.bot.businessesdb.get_user_business(ctx.author.id)
        if not biz:
            return await embeds.warn(ctx, "You are not affiliated with any business enterprise.")
        if biz["role"] == "owner":
            return await embeds.warn(
                ctx,
                f"You own **{biz['name']}**! You cannot leave your own company. Liquidate it with `{ctx.prefix}business sell`.",
            )

        removed = await self.bot.businessesdb.remove_partner(biz["id"], ctx.author.id)
        if not removed:
            return await embeds.warn(ctx, "Failed to resign from partnership.")

        view = layout(
            discord.ui.Container(
                header(
                    "Partnership Resigned",
                    f"You have resigned from your partnership at {biz['name']}",
                    biz["tier_info"].get("emote", ""),
                )
            )
        )
        await embeds_cv2.send(ctx, view)

    # =========================================================================
    # Subcommand: sell
    # =========================================================================
    @business.command(
        name="sell",
        aliases=["liquidate", "close"],
        description="Liquidate your business enterprise for a 50% refund of all invested capital",
        extras={
            "bot": "none",
            "syntax": "{prefix}business sell",
            "example": "{prefix}business sell",
        },
    )
    @commands.guild_only()
    async def business_sell(self, ctx: commands.Context) -> None:
        """Liquidate business for 50% refund of all invested coins."""
        biz = await self.bot.businessesdb.get_user_business(ctx.author.id)
        if not biz:
            return await embeds.warn(ctx, "You do not own an active business enterprise.")
        if biz["role"] != "owner":
            return await embeds.warn(
                ctx, f"Only the owner can sell **{biz['name']}**! Partners can use `{ctx.prefix}business leave`."
            )

        refund_est = int(biz["total_invested"] * 0.5)
        emote = biz["tier_info"].get("emote", "")
        view = SellConfirmView(ctx.author.id)
        view.render(
            header(f"Liquidate {biz['name']}?", "Are you sure you want to permanently sell it?", emote),
            discord.ui.Separator(),
            discord.ui.TextDisplay(f"**Total Invested**\n{biz['total_invested']:,} coins"),
            discord.ui.TextDisplay(f"**Liquidation Payout (50%)**\n{refund_est:,} coins into wallet"),
            discord.ui.TextDisplay("-# All active partners will be dismissed. Your Business License remains intact."),
        )
        msg = await embeds_cv2.send(ctx, view)

        await view.wait()
        if not view.confirmed:
            return

        res = await self.bot.businessesdb.sell_business(biz["id"], ctx.author.id)
        if not res.get("success"):
            return await embeds.warn(ctx, f"Failed to liquidate business: {res.get('error')}")

        payout = res.get("payout", res.get("refund_total", 0))
        sold = layout(
            discord.ui.Container(header("Enterprise Liquidated", f"Successfully sold {res['business_name']}", emote)),
            blocks(
                f"**Liquidation Payout**\n{EMOTE_CASHOUT} +{payout:,} coins into your wallet",
                footer=f"You can acquire another enterprise anytime with `{ctx.prefix}buy <tier>`.",
            ),
        )
        try:
            await embeds_cv2.edit_cv2(msg, sold)
        except Exception:
            await embeds_cv2.send(ctx, sold)

    # =========================================================================
    # Subcommand: tasks
    # =========================================================================
    @business.command(
        name="tasks",
        aliases=["achievements", "milestones"],
        description="View corporate milestone tasks and claim coin rewards",
        extras={
            "bot": "none",
            "syntax": "{prefix}business tasks",
            "example": "{prefix}business tasks",
        },
    )
    @commands.guild_only()
    async def business_tasks(self, ctx: commands.Context) -> None:
        """View milestone corporate achievements and claim rewards."""

        user_tasks = await self.bot.businessesdb.get_user_tasks(ctx.author.id)
        biz = await self.bot.businessesdb.get_user_business(ctx.author.id)

        texts = []
        claimable_ids = []
        for t in user_tasks:
            reward = t["reward"]
            claimed = t.get("claimed", t.get("is_claimed", False))
            completed = t.get("completed", t.get("is_completed", False))

            if claimed:
                status = "Claimed"
            elif completed:
                status = f"Ready to claim (**+{reward:,}** coins)"
                claimable_ids.append(t["id"])
            else:
                status = f"In progress (Reward: **+{reward:,}** coins)"

            texts.append(f"**{t['name']}**\n{t['description']}\nStatus: {status}")

        top = [
            header(
                "Corporate Milestones & Tasks",
                "Achieve business milestones to earn massive coin bounties!",
                biz["tier_info"].get("emote", "") if biz else "",
            )
        ]
        for cid in claimable_ids:
            claim_res = await self.bot.businessesdb.claim_task(ctx.author.id, cid)
            if claim_res.get("success"):
                top.append(
                    discord.ui.TextDisplay(
                        f"Auto-claimed **{claim_res['task_name']}** (+{claim_res['reward']:,} coins)."
                    )
                )

        await embeds_cv2.send(ctx, layout(discord.ui.Container(*top), blocks(*texts)))

    # =========================================================================
    # Subcommand: public (Stock Market Toggle)
    # =========================================================================
    @business.command(
        name="public",
        aliases=["ipo", "stocks"],
        description="Toggle your business between public stock listing and private ownership",
        extras={
            "bot": "none",
            "syntax": "{prefix}business public",
            "example": "{prefix}business public",
        },
    )
    @commands.guild_only()
    async def business_public(self, ctx: commands.Context) -> None:
        """Toggle your business public stock listing."""
        if not hasattr(self.bot, "stocksdb") or not self.bot.stocksdb:
            return await embeds.info(
                ctx,
                "Public stock listing and IPOs are coming soon to Bloob! Keep growing your private enterprise.",
            )

        biz = await self.bot.businessesdb.get_user_business(ctx.author.id)
        if not biz:
            return await embeds.warn(
                ctx,
                f"You do not own a business! Establish one with `{ctx.prefix}store buy <business>` first.",
            )
        if biz["role"] != "owner":
            return await embeds.warn(
                ctx,
                "Only the business owner can manage public stock market listing.",
            )

        listing = await self.bot.stocksdb.get_listing_by_business_id(biz["id"])
        if not listing:
            res = await self.bot.stocksdb.create_listing(biz["id"])
            if not res.get("success"):
                return await embeds.warn(ctx, f"Failed to list business: {res.get('error')}")

            view = layout(
                discord.ui.Container(
                    header(
                        f"{biz['name']} is now Public",
                        "Officially listed on the stock market",
                        biz["tier_info"].get("emote", ""),
                    )
                ),
                blocks(
                    f"**Ticker Symbol**\n`{res['ticker']}`",
                    f"**Initial Share Price**\n{res['base_price']:,} coins",
                    "**Owner Stake**\n8,000 shares (80.0%)",
                    "**Public Float**\n2,000 shares (20.0%)",
                ),
            )
            await embeds_cv2.reply(ctx, view)
        else:
            delist_res = await self.bot.stocksdb.delist_business(biz["id"])
            if not delist_res.get("success"):
                return await embeds.warn(ctx, f"Failed to delist business: {delist_res.get('error')}")

            view = layout(
                discord.ui.Container(
                    header(
                        f"{biz['name']} Delisted",
                        f"`{delist_res['ticker']}` is back to private ownership",
                        biz["tier_info"].get("emote", ""),
                    )
                ),
                blocks(
                    f"**Shareholders Bought Out**\n{delist_res['refunded_holders']:,} investor(s)",
                    f"**Total Repurchased**\n{delist_res['total_refunded']:,} coins",
                ),
            )
            await embeds_cv2.reply(ctx, view)

    # =========================================================================
    # Subcommand: work / shift (timed shift minigames)
    # =========================================================================
    @business.command(
        name="work",
        aliases=["shift", "clockin", "job"],
        description="Clock in for a business shift minigame to earn instant wages",
        extras={
            "bot": "none",
            "syntax": "{prefix}business work",
            "example": "{prefix}business work",
        },
    )
    @commands.guild_only()
    async def business_work(self, ctx: commands.Context) -> None:
        """Play a business shift minigame (choose from multiple distinct minigames)."""

        biz = await self.bot.businessesdb.get_user_business(ctx.author.id)
        if not biz:
            return await embeds.warn(
                ctx,
                f"You do not own or work at a business enterprise!\n"
                f"-# Purchase one with `{ctx.prefix}store buy <business>`.",
            )

        # Shift cooldown check
        cooldown_left = await self.bot.businessesdb.get_work_cooldown(ctx.author.id)
        if cooldown_left > 0:
            m = cooldown_left // 60
            s = cooldown_left % 60
            view = layout(
                discord.ui.Container(
                    header(
                        "Shift Break", f"{EMOTE_CLOCK} You are currently on break!", biz["tier_info"].get("emote", "")
                    ),
                    discord.ui.Separator(),
                    discord.ui.TextDisplay(f"**Next shift**\navailable in {m}m {s}s"),
                )
            )
            return await embeds_cv2.reply(ctx, view)

        # One shift at a time. The cooldown starts now, not when the minigame
        # ends, so opening the menu several times can't pay out several shifts.
        opened_at = self._open_shifts.get(ctx.author.id)
        if opened_at and time.time() - opened_at < 600:
            return await embeds.warn(ctx, "You already have a shift open! Finish it first.")
        self._open_shifts[ctx.author.id] = time.time()
        await self.bot.businessesdb.record_work(ctx.author.id)

        tier_info = biz["tier_info"]
        hourly_rate = tier_info["rates"].get(biz["level"], tier_info["base_rate"])
        base_wage = self._shift_wage_from_hourly(hourly_rate)
        biz_level = business_level_from_xp(await self.bot.businessesdb.get_business_xp(ctx.author.id))[0]
        level_bonus = business_level_wage_bonus(biz_level)
        if level_bonus:
            base_wage = int(round(base_wage * (1 + level_bonus / 100)))
        shift_cooldown_min = self._shift_cooldown_minutes()
        tier_key = biz["tier"]
        shift_state = {"paid": False}

        async def on_complete_shift(
            interaction: discord.Interaction | None,
            passed: bool,
            wage_multiplier: float,
            details: str,
            message: discord.Message | None = None,
        ):
            # Pay each shift once, whatever the minigame does.
            if shift_state["paid"]:
                return
            shift_state["paid"] = True
            self._open_shifts.pop(ctx.author.id, None)

            # Calculate and deposit wage
            earned_wage = max(0, int(round(base_wage * wage_multiplier)))
            if earned_wage > 0:
                if self.bot.economydb:
                    await self.bot.economydb.add_wallet(ctx.author.id, earned_wage)
                    try:
                        await self.bot.economydb.log_event(
                            ctx.author.id,
                            "business_work",
                            bet_amount=0,
                            payout_amount=earned_wage,
                            profit=earned_wage,
                            multiplier=float(wage_multiplier),
                            metadata={
                                "business_id": int(biz["id"]),
                                "business_name": str(biz["name"]),
                                "tier": str(biz["tier"]),
                                "level": int(biz["level"]),
                                "outcome": "pass" if passed else "partial",
                            },
                        )
                    except Exception:
                        log.exception("on_complete_shift failed")
                else:
                    await self.bot.pg.execute(
                        "UPDATE user_gambling_economy SET wallet = wallet + $1, updated_at = NOW() WHERE user_id = $2",
                        earned_wage,
                        ctx.author.id,
                    )

            econ_row = await self.bot.pg.fetchrow(
                "SELECT wallet FROM user_gambling_economy WHERE user_id = $1",
                ctx.author.id,
            )
            new_wallet = int(econ_row["wallet"]) if econ_row else earned_wage

            xp_gain = XP_SHIFT_PASS if passed else XP_SHIFT_PARTIAL
            level_line = await self._grant_business_xp(ctx.author.id, xp_gain)

            if passed:
                title, subtitle, wage = "Shift Complete", "Great work on your shift!", f"+{earned_wage:,} coins"
            else:
                title, subtitle = "Shift Finished", "Shift ended with partial credit."
                wage = f"+{earned_wage:,} coins (partial pay)"
            texts = [f"**Performance**\n{details}", f"**Wage Earned**\n{wage}", f"**New Wallet**\n{new_wallet:,} coins"]
            if level_line:
                texts.append(level_line)
            result = layout(
                discord.ui.Container(header(f"{title}: {biz['name']}", subtitle, tier_info.get("emote", ""))),
                blocks(*texts, footer=f"{EMOTE_CLOCK} Next shift ready in {shift_cooldown_min} minutes"),
            )

            if interaction and not interaction.response.is_done():
                await interaction.response.edit_message(view=result)
            elif message:
                try:
                    await embeds_cv2.edit_cv2(message, result)
                except Exception:
                    await embeds_cv2.send(ctx, result)
            else:
                await embeds_cv2.send(ctx, result)

        async def on_select_game(interaction: discord.Interaction, game_choice: str):
            all_game_keys = [
                "emoji_memory",
                "word_unscramble",
                "math_rush",
                "higher_or_lower",
                "customer_order",
                "odd_one_out",
                "price_is_right",
                "sequence_repeat",
                "rush_hour_tap",
                "deal_or_nodeal",
                "cash_register",
                "stock_shelves",
                "fake_bill",
            ]
            if game_choice == "random":
                game_choice = random.choice(all_game_keys)

            if game_choice == "emoji_memory":
                view = EmojiMemoryView(ctx.author.id, tier_key, on_complete_shift)
                mem_secs = f"{view.memorize_time:g}"
                await interaction.response.edit_message(
                    view=view.show(
                        "Emoji Memory",
                        f"Memorize this item!\n\n# {view.target}\n\n"
                        f"-# Disappearing in {mem_secs} seconds · {view.option_count} options",
                    )
                )
                msg = await interaction.original_response()
                await view.start_memorize_phase(msg)

            elif game_choice == "word_unscramble":
                view = WordUnscrambleView(ctx.author.id, tier_key, on_complete_shift)
                blanks = " ".join(["_"] * len(view.target_word))
                await interaction.response.edit_message(
                    view=view.show(
                        "Word Unscramble",
                        f"Scrambled: `{' '.join(view.scrambled_letters)}`\n\n"
                        f"Progress: **`{blanks}`**\n"
                        f"Mistakes: **0 / 3**\n\n"
                        f"-# Click letters in the correct order!",
                    )
                )
                view.message = await interaction.original_response()

            elif game_choice == "math_rush":
                view = MathRushView(ctx.author.id, tier_key, on_complete_shift)
                await interaction.response.edit_message(
                    view=view.show(
                        "Math Rush",
                        f"Solve the commercial equation quickly!\n\n"
                        f"# {view.problem} = ?\n\n"
                        f"-# Click the correct answer below!",
                    )
                )
                view.message = await interaction.original_response()

            elif game_choice == "higher_or_lower":
                view = HigherOrLowerView(ctx.author.id, tier_key, on_complete_shift)
                await interaction.response.edit_message(
                    view=view.show(
                        "Stock Higher or Lower",
                        f"Current Market Price: **{view.current_val}**\n\n"
                        f"Round: **1 / {view.target_rounds}**\n\n"
                        f"Will the next stock price be higher or lower?",
                    )
                )
                view.message = await interaction.original_response()

            elif game_choice == "customer_order":
                view = CustomerOrderRushView(ctx.author.id, tier_key, on_complete_shift)
                await interaction.response.edit_message(
                    view=view.show(
                        "Customer Order Rush",
                        f"Customer Ticket: {' ➔ '.join(view.order)}\n\n"
                        f"Progress: **0 / {len(view.order)} served**\n"
                        f"Mistakes: **0 / 2**\n\n"
                        f"-# Tap the items in the order requested!",
                    )
                )
                view.message = await interaction.original_response()

            elif game_choice == "odd_one_out":
                view = OddOneOutView(ctx.author.id, tier_key, on_complete_shift)
                await interaction.response.edit_message(
                    view=view.show(
                        "Odd One Out",
                        "Spot the anomalous item in the grid below!\n\n-# Click the unique emoji before time runs out.",
                    )
                )
                view.message = await interaction.original_response()

            elif game_choice == "price_is_right":
                view = PriceIsRightView(ctx.author.id, tier_key, on_complete_shift)
                await interaction.response.edit_message(
                    view=view.show(
                        "The Price Is Right",
                        f"**Item**: {view.product_name}\n"
                        f"**Estimate Range**: {view.min_est:,} to {view.max_est:,} coins\n\n"
                        f"Pick the price closest to actual value without going over!",
                    )
                )
                view.message = await interaction.original_response()

            elif game_choice == "sequence_repeat":
                view = SequenceRepeatView(ctx.author.id, tier_key, on_complete_shift)
                await interaction.response.edit_message(
                    view=view.show(
                        "Sequence Repeat",
                        f"Memorize the color sequence!\n\n# {' '.join(view.sequence)}\n\n-# Disappearing in 2.5 seconds...",
                    )
                )
                msg = await interaction.original_response()
                await view.start_flash_phase(msg)

            elif game_choice == "rush_hour_tap":
                view = RushHourTapView(ctx.author.id, tier_key, on_complete_shift)
                await interaction.response.edit_message(
                    view=view.show(
                        "Rush Hour Tap",
                        f"Tap the register as fast as possible in **5 seconds**!\n\n"
                        f"Goal: **{view.target_taps} taps**\n\n"
                        f"-# Tap the button below repeatedly!",
                    )
                )
                view.message = await interaction.original_response()

            elif game_choice == "deal_or_nodeal":
                view = DealOrNoDealView(ctx.author.id, tier_key, on_complete_shift)
                await interaction.response.edit_message(
                    view=view.show(
                        "Deal or No Deal",
                        f"An investor offers a guaranteed contract, or you can open the mystery case!\n\n"
                        f"**Guaranteed Offer**: **75%** wage ({int(base_wage * 0.75):,} coins)\n"
                        f"**Mystery Box**: Random **0.5x, 1x, 1.5x, or 2x** wage\n\n"
                        f"-# Choose your option below!",
                    )
                )
                view.message = await interaction.original_response()

            elif game_choice == "cash_register":
                view = CashRegisterView(ctx.author.id, tier_key, on_complete_shift)
                await interaction.response.edit_message(view=view.card())
                view.message = await interaction.original_response()

            elif game_choice == "stock_shelves":
                view = StockShelvesView(ctx.author.id, tier_key, on_complete_shift)
                await interaction.response.edit_message(view=view.card())
                view.message = await interaction.original_response()

            elif game_choice == "fake_bill":
                view = SpotFakeBillView(ctx.author.id, tier_key, on_complete_shift)
                await interaction.response.edit_message(view=view.card())
                view.message = await interaction.original_response()

        menu_texts = [f"**Base Shift Wage**\n{base_wage:,} coins"]
        if level_bonus:
            menu_texts[0] += f"\n-# Includes +{level_bonus}% from business level {biz_level}"

        async def on_menu_unused(message: discord.Message | None):
            self._open_shifts.pop(ctx.author.id, None)
            await self.bot.businessesdb.clear_work(ctx.author.id)
            if message:
                try:
                    closed = layout(
                        discord.ui.Container(
                            discord.ui.TextDisplay(
                                f"{EMOTE_CLOCK} You didn't pick a minigame, so your shift wasn't used."
                            )
                        )
                    )
                    await embeds_cv2.edit_cv2(message, closed)
                except Exception:
                    log.exception("on_menu_unused failed")

        menu_view = ShiftSelectView(ctx.author.id, on_select_game, on_unused=on_menu_unused)
        menu_view.render(
            header(
                f"Clock In: {biz['name']}",
                f"Clock in for your {shift_cooldown_min}-minute shift to earn instant business wages!",
                tier_info.get("emote", ""),
            ),
            discord.ui.Separator(),
            discord.ui.TextDisplay(menu_texts[0]),
            discord.ui.TextDisplay("-# Win: 100% wage | Fail: 50% wage | Select a minigame below:"),
        )
        try:
            menu_view.message = await embeds_cv2.reply(ctx, menu_view)
        except Exception:
            menu_view.stop()
            await on_menu_unused(None)
            raise

    # =========================================================================
    # Business level (global)
    # =========================================================================
    async def _grant_business_xp(self, user_id: int, amount: int) -> str:
        """Add business XP and return a short line for the reply."""
        old_xp, new_xp = await self.bot.businessesdb.add_business_xp(user_id, amount)
        if new_xp <= 0:
            return ""
        old_level = business_level_from_xp(old_xp)[0]
        new_level = business_level_from_xp(new_xp)[0]
        if new_level > old_level:
            return f"**Level Up**: {level_up_text(new_level, old_level)}"
        return f"-# +{amount} business XP"

    @hybrid.command(
        name="businesslevel",
        aliases=["bizlevel", "blevel"],
        description="View a business level card: level, EXP, wage bonus and business",
        syntax="{prefix}businesslevel [member]",
        example="{prefix}businesslevel @bob",
        bot="attach_files",
    )
    @app_commands.describe(member="Whose business level to view (defaults to you)")
    async def businesslevel(self, ctx: commands.Context, member: discord.User | None = None) -> None:
        """Show someone's global business level."""
        member = member or ctx.author
        if member.bot:
            return await embeds.warn(ctx, "Bots don't have a business level.")

        xp = await self.bot.businessesdb.get_business_xp(member.id)
        level, into, need = business_level_from_xp(xp)
        bonus = business_level_wage_bonus(level)

        COL = 170  # same columns on both rows so they line up
        rows = [
            [
                Stat("Level", f"{level:,}", width=COL),
                Stat("Exp", f"{into:,}", f"/ {need:,}", width=COL),
                Stat("Wage Bonus", f"+{bonus}%", width=COL),
            ]
        ]

        # Their business, if they own one or are a partner in one.
        biz = await self.bot.businessesdb.get_user_business(member.id)
        if biz:
            tier_info = biz.get("tier_info") or {}
            icon = await fetch_emoji(self.bot, tier_info.get("emote", ""))
            if biz.get("role") == "partner":
                share = Stat("Partner Share", f"{int(biz.get('my_cut') or 0)}%", width=COL)
            else:
                share = Stat("Earned", _short_number(int(biz.get("lifetime_earnings") or 0)), width=COL)
            # The business's own name can be long, so show its tier icon and tier instead.
            rows.append(
                [
                    Stat("Business", f"Level {int(biz.get('level') or 1)}", width=COL * 2, icon=icon),
                    share,
                ]
            )

        guild_color = await embeds.getcolor(ctx)
        accent = discord.Colour(guild_color).to_rgb() if guild_color is not None else DEFAULT_ACCENT
        card = await stat_card_file(
            self.bot, member, rows, into / need if need else 0.0, accent, filename="business_level.png"
        )
        await ctx.reply(file=card, mention_author=False, allowed_mentions=embeds.ALLOWED_MENTIONS)


async def setup(bot: commands.Bot) -> None:
    """Extension load entrypoint for Business cog."""
    cog = Business(bot)
    slash.mount(bot, cog, "economy", {"businesslevel": "level"})
    await bot.add_cog(cog)
    log.info("Business cog loaded successfully")
