from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import random
import statistics
import time
from collections import defaultdict, deque

import discord
from commands.fun.economy._level import gamble_xp
from database.models.economy import DEFAULT_BANK_CAPACITY
from discord import app_commands
from discord.ext import commands
from embeds import components as cv2
from embeds import embed as embeds
from embeds.views import not_for_you
from utils import slash
from utils.constants import color, emote
from utils.emojis import (
    CHERRY,
    COINFLIP,
    COWONCY,
    EGGPLANT,
    HEAD,
    HEART,
    SLOT_B,
    SLOT_GIF,
    SLOT_O,
    TAIL,
    card_emoji,
    get_emoji,
)

MAX_GAMBLE_BET = 500_000
GAMBLE_COOLDOWN_SECONDS = 3.0
# One roll, same for every game. 50% lands for the player and pays 1:1.
PLAYER_WIN_CHANCE = 0.5
# A macro that fires on one fixed delay (the 5s coinflip farm) clusters here.
# Eight of the last ten gaps within 0.4s of each other is treated as a script.
MACRO_HITS = 8
MACRO_WINDOW = 10
MACRO_TOLERANCE = 0.40
MACRO_MAX_GAP = 30.0
MACRO_PENALTY_DELAY = 300.0
# 50% -> 30%. A locked cadence loses another 5% every 5 minutes.
MACRO_PENALTY_CAP = 0.20
MACRO_IDLE_RESET = 600.0
MACRO_FLAG_TTL = 6 * 60 * 60
_rng = random.SystemRandom()
log = logging.getLogger("bloob.economy")


def roll_player_win(win_chance: float = PLAYER_WIN_CHANCE) -> bool:
    """Single OS-random roll. Nothing after this changes the result."""
    return _rng.random() < win_chance


def cadence_locked(gaps: list[float]) -> bool:
    """True when the recent gaps are the same delay, not a person clicking."""
    if len(gaps) < MACRO_HITS:
        return False
    median_gap = statistics.median(gaps)
    hits = sum(1 for gap in gaps if abs(gap - median_gap) <= MACRO_TOLERANCE)
    return hits >= MACRO_HITS


def _fmt_remaining(seconds: float) -> str:
    seconds = max(0, int(seconds))
    minutes, secs = divmod(seconds, 60)
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def macro_win_chance(flagged_at: float, now: float) -> float:
    """Strict 50-50 fair win chance across all rolls."""
    return PLAYER_WIN_CHANCE


class _GambleRhythm:
    """Per-user gap history for macro detection. Process-local; the flag is in Redis."""

    __slots__ = ("last_at", "gaps", "flagged_at", "logged_steps", "loaded", "label")

    def __init__(self) -> None:
        self.last_at = 0.0
        self.gaps: deque[float] = deque(maxlen=MACRO_WINDOW)
        self.flagged_at = 0.0
        self.logged_steps = -1
        self.loaded = False
        self.label = ""


async def show_command_help(ctx: commands.Context) -> None:
    """Invoke Bloob's native help command for the current command."""
    help_cmd = ctx.bot.get_command("help")
    if help_cmd is None:
        return
    name = ctx.command.qualified_name if ctx.command else None
    await ctx.invoke(help_cmd, command=name)


DICE_FACES = {
    1: "⚀",
    2: "⚁",
    3: "⚂",
    4: "⚃",
    5: "⚄",
    6: "⚅",
}


def format_currency(amount: int) -> str:
    """Format currency with commas."""
    return f"{int(amount):,}"


def parse_amount(raw: str | None, current_wallet: int, max_amount: int | None = None) -> int | None:
    """Parse amount strings supporting 'all', 'half', percentages, 'k' / 'm' suffixes, and commas."""
    if not raw:
        return None

    raw_clean = raw.strip().lower().replace(",", "")

    if raw_clean in ("all", "max"):
        if current_wallet <= 0:
            return None
        return min(current_wallet, max_amount) if max_amount is not None else current_wallet

    if raw_clean in ("half", "50-50", "50/50", "50:50"):
        if current_wallet <= 1:
            return None
        val = current_wallet // 2
        return min(val, max_amount) if max_amount is not None else val

    if raw_clean.endswith("%"):
        try:
            pct = float(raw_clean[:-1])
            if not math.isfinite(pct) or pct <= 0 or pct > 100:
                return None
            val = int((pct / 100.0) * current_wallet)
            if val <= 0:
                return None
            return min(val, max_amount) if max_amount is not None else val
        except (ValueError, OverflowError):
            return None

    # Shorthand k / m notation (e.g. 3k = 3000, 500k50 = 500050, 1.5m = 1500000)
    if "m" in raw_clean:
        parts = raw_clean.split("m")
        if len(parts) == 2:
            try:
                before = float(parts[0])
                after = float(parts[1]) if parts[1] else 0.0
                if not math.isfinite(before) or not math.isfinite(after):
                    return None
                val = int(before * 1_000_000 + after)
                if val <= 0:
                    return None
                return min(val, max_amount) if max_amount is not None else val
            except (ValueError, OverflowError):
                return None

    if "k" in raw_clean:
        parts = raw_clean.split("k")
        if len(parts) == 2:
            try:
                before = float(parts[0])
                after = float(parts[1]) if parts[1] else 0.0
                if not math.isfinite(before) or not math.isfinite(after):
                    return None
                val = int(before * 1_000 + after)
                if val <= 0:
                    return None
                return min(val, max_amount) if max_amount is not None else val
            except (ValueError, OverflowError):
                return None

    try:
        val = int(raw_clean)
        if val <= 0:
            return None
        return min(val, max_amount) if max_amount is not None else val
    except (ValueError, OverflowError):
        return None


def opposed_dice(player_wins: bool) -> tuple[int, int, int, int, int, int]:
    """Roll 2d6 vs 2d6 until the totals match the already-decided winner."""
    while True:
        p1, p2 = _rng.randint(1, 6), _rng.randint(1, 6)
        c1, c2 = _rng.randint(1, 6), _rng.randint(1, 6)
        player_total, cupi_total = p1 + p2, c1 + c2
        if player_wins and player_total > cupi_total:
            return p1, p2, player_total, c1, c2, cupi_total
        if not player_wins and cupi_total > player_total:
            return p1, p2, player_total, c1, c2, cupi_total


_BJ_RANKS = ["A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K"]
_BJ_SUITS = ["♠", "♥", "♦", "♣"]


def _new_bj_deck() -> list[tuple[str, str]]:
    deck = [(r, s) for s in _BJ_SUITS for r in _BJ_RANKS]
    _rng.shuffle(deck)
    return deck


def _bj_card_value(rank: str) -> int:
    if rank in ("J", "Q", "K"):
        return 10
    if rank == "A":
        return 1
    return int(rank)


def _calculate_bj_hand(cards: list[tuple[str, str]]) -> tuple[int, bool]:
    total = 0
    aces = 0
    for rank, _ in cards:
        if rank in ("J", "Q", "K"):
            total += 10
        elif rank == "A":
            aces += 1
            total += 11
        else:
            total += int(rank)
    while total > 21 and aces > 0:
        total -= 10
        aces -= 1
    return total, (aces > 0)


def _card(*texts: str, footer: str | None = None, thumbnail: str | None = None) -> discord.ui.LayoutView:
    """A colourless card: text blocks split by separators, then a `-#` footer line.

    With `thumbnail`, the first block sits in a section with that picture on the right.
    """
    children: list[discord.ui.Item] = []
    for i, text in enumerate(texts):
        if i:
            children.append(discord.ui.Separator())
        if i == 0 and thumbnail:
            children.append(discord.ui.Section(discord.ui.TextDisplay(text), accessory=discord.ui.Thumbnail(thumbnail)))
        else:
            children.append(discord.ui.TextDisplay(text))
    if footer:
        children.append(discord.ui.TextDisplay(f"-# {footer}"))
    view = discord.ui.LayoutView()
    view.add_item(discord.ui.Container(*children))
    return view


class ConfirmCard(discord.ui.LayoutView):
    """A confirmation card: text and Approve / Decline buttons inside one container."""

    def __init__(self, author_id: int, text: str, timeout: float = 30.0):
        super().__init__(timeout=timeout)
        self.author_id = author_id
        self.value: bool | None = None
        approve = discord.ui.Button(label="Approve", style=discord.ButtonStyle.green)
        decline = discord.ui.Button(label="Decline", style=discord.ButtonStyle.red)
        approve.callback = self.on_approve
        decline.callback = self.on_decline
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(text),
                discord.ui.Separator(),
                discord.ui.ActionRow(approve, decline),
            )
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await not_for_you(interaction, "confirmation")
            return False
        return True

    async def on_approve(self, interaction: discord.Interaction) -> None:
        self.value = True
        await interaction.response.defer()
        self.stop()

    async def on_decline(self, interaction: discord.Interaction) -> None:
        self.value = False
        await interaction.response.defer()
        self.stop()

    async def on_timeout(self) -> None:
        self.value = False


def _make_bj_card(
    author: discord.User | discord.Member,
    dealer_hand: list[tuple[str, str]],
    player_hand: list[tuple[str, str]],
    *,
    hide_dealer: bool = True,
    status: str = "game in progress",
    bet_amount: int,
) -> discord.ui.LayoutView:
    p_total, _ = _calculate_bj_hand(player_hand)
    p_status = f"{p_total}*" if (p_total == 21 or (hide_dealer and p_total <= 21)) else f"{p_total}"

    if hide_dealer:
        d_val = _bj_card_value(dealer_hand[0][0])
        d_status = f"{d_val}+?"
        d_cards = card_emoji(dealer_hand[0][0], dealer_hand[0][1]) + " " + get_emoji("card_back", "[ ? ]")
    else:
        d_total, _ = _calculate_bj_hand(dealer_hand)
        d_status = str(d_total)
        d_cards = " ".join(card_emoji(r, s) for r, s in dealer_hand)

    p_cards = " ".join(card_emoji(r, s) for r, s in player_hand)

    return _card(
        f"### You bet {format_currency(bet_amount)}",
        f"**Dealer `[{d_status}]`**\n{d_cards}",
        f"**{author.name} `[{p_status}]`**\n{p_cards}",
        footer=status,
        thumbnail=author.display_avatar.url,
    )


async def _resolve_bj_dealer(
    bot,
    user_id: int,
    bet_amount: int,
    deck: list[tuple[str, str]],
    player_hand: list[tuple[str, str]],
    dealer_hand: list[tuple[str, str]],
    *,
    is_2x: bool = False,
) -> tuple[int, int, str, int]:
    d_total, _ = _calculate_bj_hand(dealer_hand)
    while d_total < 17:
        dealer_hand.append(deck.pop())
        d_total, _ = _calculate_bj_hand(dealer_hand)

    p_total, _ = _calculate_bj_hand(player_hand)
    p_is_bj = len(player_hand) == 2 and p_total == 21
    d_is_bj = len(dealer_hand) == 2 and d_total == 21

    bonus_tag = ""

    if d_total > 21:
        profit = bet_amount * 2 if is_2x else bet_amount
        payout = bet_amount + profit
        await bot.economydb.add_wallet(user_id, payout)
        await bot.economydb.log_event(
            user_id,
            "blackjack",
            bet_amount=bet_amount,
            payout_amount=payout,
            profit=profit,
            multiplier=2.0 if is_2x else 1.0,
            metadata={"player_total": p_total, "dealer_total": d_total, "outcome": "dealer_bust"},
        )
        return (
            d_total,
            payout,
            f"You won {format_currency(profit)} coins!{bonus_tag}",
            color.success,
        )

    if p_is_bj and not d_is_bj:
        profit = bet_amount * 2 if is_2x else bet_amount
        payout = bet_amount + profit
        await bot.economydb.add_wallet(user_id, payout)
        await bot.economydb.log_event(
            user_id,
            "blackjack",
            bet_amount=bet_amount,
            payout_amount=payout,
            profit=profit,
            multiplier=2.0 if is_2x else 1.0,
            metadata={"player_total": p_total, "dealer_total": d_total, "outcome": "blackjack"},
        )
        return (
            d_total,
            payout,
            f"You won {format_currency(profit)} coins!{bonus_tag}",
            color.success,
        )

    if d_is_bj and not p_is_bj:
        await bot.economydb.log_event(
            user_id,
            "blackjack",
            bet_amount=bet_amount,
            payout_amount=0,
            profit=-bet_amount,
            multiplier=0.0,
            metadata={"player_total": p_total, "dealer_total": d_total, "outcome": "dealer_blackjack"},
        )
        return (
            d_total,
            0,
            f"You lost {format_currency(bet_amount)} coins!",
            color.deny,
        )

    if p_total > d_total:
        profit = bet_amount * 2 if is_2x else bet_amount
        payout = bet_amount + profit
        await bot.economydb.add_wallet(user_id, payout)
        await bot.economydb.log_event(
            user_id,
            "blackjack",
            bet_amount=bet_amount,
            payout_amount=payout,
            profit=profit,
            multiplier=2.0 if is_2x else 1.0,
            metadata={"player_total": p_total, "dealer_total": d_total, "outcome": "win"},
        )
        return (
            d_total,
            payout,
            f"You won {format_currency(profit)} coins!{bonus_tag}",
            color.success,
        )

    if p_total == d_total:
        payout = bet_amount
        await bot.economydb.add_wallet(user_id, payout)
        await bot.economydb.log_event(
            user_id,
            "blackjack",
            bet_amount=bet_amount,
            payout_amount=bet_amount,
            profit=0,
            multiplier=0.0,
            metadata={"player_total": p_total, "dealer_total": d_total, "outcome": "tie"},
        )
        return (
            d_total,
            payout,
            f"Tie! Your {format_currency(bet_amount)} coins were returned.",
            color.warn,
        )

    await bot.economydb.log_event(
        user_id,
        "blackjack",
        bet_amount=bet_amount,
        payout_amount=0,
        profit=-bet_amount,
        multiplier=0.0,
        metadata={"player_total": p_total, "dealer_total": d_total, "outcome": "loss"},
    )
    return (
        d_total,
        0,
        f"You lost {format_currency(bet_amount)} coins!",
        color.deny,
    )


def mine_multiplier(total_tiles: int, mines: int, revealed: int) -> float:
    """Multiplier scales up to 2.00x max (doubling the bet) upon clearing all safe tiles."""
    if revealed <= 0:
        return 0.0
    safe = total_tiles - mines
    if safe <= 0:
        return 2.0
    revealed = min(revealed, safe)
    mult = 1.0 + (revealed / safe)
    return round(min(2.0, mult), 2)


def mine_payout(bet: int, multiplier: float) -> int:
    if multiplier <= 0:
        return 0
    return min(bet * 2, max(0, round(bet * multiplier)))


class MinesGameView(discord.ui.LayoutView):
    """3x3 mines grid inside the container. Cash out sits outside it."""

    def __init__(
        self,
        cog: Economy,
        author: discord.User | discord.Member,
        bet: int,
        mines_count: int = 3,
        timeout: float = 90.0,
        *,
        is_2x: bool = False,
    ) -> None:
        super().__init__(timeout=timeout)
        self.cog = cog
        self.author = author
        self.author_id = author.id
        self.bet = bet
        self.is_2x = is_2x
        self.mines_count = mines_count
        self.total_tiles = 9
        self.safe_count = self.total_tiles - self.mines_count
        self.mine_positions: set[int] = set(_rng.sample(range(self.total_tiles), self.mines_count))
        self.revealed_tiles: set[int] = set()
        self.game_over = False
        self.processing = False
        self.message: discord.Message | None = None

        self.grid_buttons: list[discord.ui.Button] = []
        grid_rows: list[discord.ui.ActionRow] = []
        for row in range(3):
            row_buttons: list[discord.ui.Button] = []
            for col in range(3):
                idx = row * 3 + col
                btn = discord.ui.Button(label="\u200b", style=discord.ButtonStyle.secondary)
                btn.callback = self._make_tile_callback(idx)
                row_buttons.append(btn)
                self.grid_buttons.append(btn)
            grid_rows.append(discord.ui.ActionRow(*row_buttons))

        self.cashout_btn = discord.ui.Button(
            label="Cash out",
            style=discord.ButtonStyle.secondary,
            disabled=True,
        )
        self.cashout_btn.callback = self._cashout_callback

        self.header = discord.ui.TextDisplay(content=f"**minesweeper** ({self.mines_count})")
        self.separator = discord.ui.Separator(spacing=discord.SeparatorSpacing.small)
        self.note = discord.ui.TextDisplay(content="-# Cash out 0 coins")
        self.container = discord.ui.Container(
            self.header,
            self.separator,
            *grid_rows,
            self.note,
            accent_colour=None,
        )
        self.add_item(self.container)
        self.add_item(discord.ui.ActionRow(self.cashout_btn))

    def _set_note(self, note: str = "") -> None:
        self.note.content = f"-# {note}" if note else "\u200b"

    def _make_tile_callback(self, idx: int):
        async def callback(interaction: discord.Interaction) -> None:
            await self.process_tile_click(interaction, idx)

        return callback

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await not_for_you(interaction, "game")
            return False
        return True

    def _reveal_rest(self, *, hit: int | None = None) -> None:
        for i, btn in enumerate(self.grid_buttons):
            btn.disabled = True
            if hit is not None and i == hit:
                btn.style = discord.ButtonStyle.danger
                btn.emoji = "💥"
                btn.label = None
            elif i in self.mine_positions:
                btn.style = discord.ButtonStyle.secondary
                btn.emoji = "💣"
                btn.label = None
            else:
                btn.style = discord.ButtonStyle.secondary
                btn.emoji = "💎"
                btn.label = None
        self.cashout_btn.disabled = True

    async def process_tile_click(self, interaction: discord.Interaction, idx: int) -> None:
        if self.game_over or self.processing or idx in self.revealed_tiles:
            return
        self.processing = True
        try:
            if idx in self.mine_positions:
                self.game_over = True
                self.cog.active_mines.discard(self.author_id)
                self.cog._last_gamble_at[self.author_id] = time.monotonic()
                self._reveal_rest(hit=idx)
                self._set_note(f"You lost **{format_currency(self.bet)}** coins.")
                await self.cog.bot.economydb.log_event(
                    self.author_id,
                    "mines",
                    bet_amount=self.bet,
                    payout_amount=0,
                    profit=-self.bet,
                    multiplier=0.0,
                    metadata={"mines": self.mines_count, "revealed": len(self.revealed_tiles), "outcome": "hit"},
                )
                await interaction.response.edit_message(view=self, allowed_mentions=cv2.ALLOWED_MENTIONS)
                self.stop()
                return

            self.revealed_tiles.add(idx)
            btn = self.grid_buttons[idx]
            btn.style = discord.ButtonStyle.secondary
            btn.emoji = "💎"
            btn.label = None
            btn.disabled = True

            revealed = len(self.revealed_tiles)
            current = mine_multiplier(self.total_tiles, self.mines_count, revealed)
            payout = mine_payout(self.bet, current)
            self.cashout_btn.disabled = False

            if revealed >= self.safe_count:
                self.game_over = True
                self.cog.active_mines.discard(self.author_id)
                self.cog._last_gamble_at[self.author_id] = time.monotonic()
                self._reveal_rest()
                base_profit = min(self.bet, max(0, payout - self.bet))
                profit = base_profit * 2 if self.is_2x else base_profit
                total_payout = self.bet + profit
                await self.cog.bot.economydb.add_wallet(self.author_id, total_payout)
                mult = mine_multiplier(self.total_tiles, self.mines_count, revealed)
                await self.cog.bot.economydb.log_event(
                    self.author_id,
                    "mines",
                    bet_amount=self.bet,
                    payout_amount=total_payout,
                    profit=profit,
                    multiplier=float(mult) if mult > 0 else 2.0,
                    metadata={"mines": self.mines_count, "revealed": revealed, "outcome": "clear"},
                )
                bonus_tag = " (2x Super Luck)" if self.is_2x else ""
                self._set_note(
                    f"You won **{format_currency(total_payout)}** coins (+{format_currency(profit)}){bonus_tag}."
                )
                await interaction.response.edit_message(view=self, allowed_mentions=cv2.ALLOWED_MENTIONS)
                self.stop()
                return

            self._set_note(f"Cash out {format_currency(payout)} coins")
            await interaction.response.edit_message(view=self, allowed_mentions=cv2.ALLOWED_MENTIONS)
        except (discord.NotFound, discord.HTTPException):
            pass
        finally:
            self.processing = False

    async def _cashout_callback(self, interaction: discord.Interaction) -> None:
        if self.game_over or self.processing or not self.revealed_tiles:
            return
        self.processing = True
        try:
            self.game_over = True
            self.cog.active_mines.discard(self.author_id)
            self.cog._last_gamble_at[self.author_id] = time.monotonic()
            revealed = len(self.revealed_tiles)
            current = mine_multiplier(self.total_tiles, self.mines_count, revealed)
            base_payout = mine_payout(self.bet, current)
            base_profit = min(self.bet, max(0, base_payout - self.bet))
            profit = base_profit * 2 if self.is_2x else base_profit
            total_payout = self.bet + profit
            await self.cog.bot.economydb.add_wallet(self.author_id, total_payout)
            await self.cog.bot.economydb.log_event(
                self.author_id,
                "mines",
                bet_amount=self.bet,
                payout_amount=total_payout,
                profit=profit,
                multiplier=float(current) if current > 0 else 1.0,
                metadata={"mines": self.mines_count, "revealed": revealed, "outcome": "cashout"},
            )
            bonus_tag = " (2x Super Luck)" if self.is_2x else ""
            self._reveal_rest()
            self._set_note(
                f"You won **{format_currency(total_payout)}** coins (+{format_currency(profit)}){bonus_tag}."
            )
            await interaction.response.edit_message(view=self, allowed_mentions=cv2.ALLOWED_MENTIONS)
            self.stop()
        except (discord.NotFound, discord.HTTPException):
            pass
        finally:
            self.processing = False

    async def on_timeout(self) -> None:
        if self.game_over:
            return
        self.game_over = True
        self.cog.active_mines.discard(self.author_id)
        self.cog._last_gamble_at[self.author_id] = time.monotonic()
        revealed = len(self.revealed_tiles)
        if revealed > 0:
            current = mine_multiplier(self.total_tiles, self.mines_count, revealed)
            base_payout = mine_payout(self.bet, current)
            base_profit = min(self.bet, max(0, base_payout - self.bet))
            profit = base_profit * 2 if self.is_2x else base_profit
            total_payout = self.bet + profit
            await self.cog.bot.economydb.add_wallet(self.author_id, total_payout)
            await self.cog.bot.economydb.log_event(
                self.author_id,
                "mines",
                bet_amount=self.bet,
                payout_amount=total_payout,
                profit=profit,
                multiplier=float(current) if current > 0 else 1.0,
                metadata={"mines": self.mines_count, "revealed": revealed, "outcome": "timeout_cashout"},
            )
            bonus_tag = " (2x Super Luck)" if self.is_2x else ""
            self._reveal_rest()
            self._set_note(
                f"You won **{format_currency(total_payout)}** coins (+{format_currency(profit)}){bonus_tag}."
            )
        else:
            await self.cog.bot.economydb.add_wallet(self.author_id, self.bet)
            await self.cog.bot.economydb.log_event(
                self.author_id,
                "mines",
                bet_amount=self.bet,
                payout_amount=self.bet,
                profit=0,
                multiplier=0.0,
                metadata={"mines": self.mines_count, "revealed": 0, "outcome": "timeout_refund"},
            )
            for btn in self.grid_buttons:
                btn.disabled = True
            self.cashout_btn.disabled = True
            self._set_note(f"Your bet of **{format_currency(self.bet)}** coins was refunded.")
        if self.message:
            try:
                await self.message.edit(view=self, allowed_mentions=cv2.ALLOWED_MENTIONS)
            except (discord.NotFound, discord.HTTPException):
                pass


# ---------------------------------------------------------------------------
# Economy Cog
# ---------------------------------------------------------------------------
class Economy(commands.Cog):
    """Economy, banking, daily rewards, and casino commands."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.active_mines: set[int] = set()
        self._gamble_locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._last_gamble_at: dict[int, float] = {}
        self._rhythm: dict[int, _GambleRhythm] = defaultdict(_GambleRhythm)
        self._active_bet_2x: set[int] = set()

    def _pop_bet_2x(self, uid: int) -> bool:
        if uid in self._active_bet_2x:
            self._active_bet_2x.discard(uid)
            return True
        return False

    async def _restore_bet_2x(self, uid: int) -> None:
        pass

    @contextlib.asynccontextmanager
    async def _gamble_session(self, ctx: commands.Context):
        """One active gamble per user; shared cooldown across all casino commands."""
        uid = int(ctx.author.id)
        lock = self._gamble_locks[uid]

        if uid in self.active_mines:
            await embeds.warn(ctx, "Finish your **Mines** game before gambling again.")
            yield False
            return

        if lock.locked():
            await embeds.warn(
                ctx,
                "You already have a **bet** in progress. Wait for it to finish.",
            )
            yield False
            return

        now = time.monotonic()
        last = self._last_gamble_at.get(uid, 0.0)
        wait = GAMBLE_COOLDOWN_SECONDS - (now - last)
        if wait > 0:
            await embeds.warn(
                ctx,
                f"Slow down! You can gamble again in **{wait:.1f}s**.",
            )
            yield False
            return

        await lock.acquire()
        try:
            yield True
        finally:
            self._last_gamble_at[uid] = time.monotonic()
            lock.release()

    async def _roll(self, ctx: commands.Context, bet_amount: int) -> bool:
        """Roll this bet and print the macro win chance when one is active."""
        uid = int(ctx.author.id)
        state = self._rhythm.get(uid)
        now = time.time()
        flagged = state is not None and state.flagged_at > 0
        chance = macro_win_chance(state.flagged_at, now) if flagged else PLAYER_WIN_CHANCE
        won = roll_player_win(chance)
        if not flagged or state is None:
            return won

        steps = int((now - state.flagged_at) // MACRO_PENALTY_DELAY)
        penalty = PLAYER_WIN_CHANCE - chance
        command = ctx.command.name if ctx.command else "gamble"
        who = state.label or f"{ctx.author} ({uid})"
        if penalty > 0 and steps != state.logged_steps:
            odds = f"win chance reduced to {chance * 100:.0f}% (-{penalty * 100:.0f}%)"
        elif penalty > 0:
            odds = f"win chance {chance * 100:.0f}% (-{penalty * 100:.0f}%)"
        else:
            remaining = MACRO_PENALTY_DELAY - (now - state.flagged_at)
            odds = f"win chance {chance * 100:.0f}% (drops in {_fmt_remaining(remaining)})"
        state.logged_steps = steps
        log.info(
            "Macro roll: %s %s %s coins - %s - %s",
            who,
            command,
            format_currency(bet_amount),
            odds,
            "won" if won else "lost",
        )
        return won

    async def _track_gamble_cadence(self, ctx: commands.Context) -> None:
        """Record the gap since this user's last real bet and lock a fixed-delay macro."""
        uid = int(ctx.author.id)
        state = self._rhythm[uid]
        state.label = f"{ctx.author} ({uid})"
        now = time.time()
        if not state.loaded:
            state.loaded = True
            await self._hydrate_macro_flag(state, uid, now)

        if state.last_at:
            gap = now - state.last_at
            if gap >= MACRO_IDLE_RESET:
                state.gaps.clear()
                await self._drop_macro_flag(state, uid)
            elif 0 < gap <= MACRO_MAX_GAP:
                state.gaps.append(gap)
                if not state.flagged_at and cadence_locked(list(state.gaps)):
                    state.flagged_at = now
                    state.logged_steps = -1
                    log.info(
                        "Macro detected: %s betting every %.2fs. Win chance stays %.0f%% for 5 minutes, then drops 5%% every 5 minutes (floor %.0f%%).",
                        state.label,
                        statistics.median(state.gaps),
                        PLAYER_WIN_CHANCE * 100,
                        (PLAYER_WIN_CHANCE - MACRO_PENALTY_CAP) * 100,
                    )

        state.last_at = now
        if state.flagged_at:
            await self._save_macro_flag(uid, state.flagged_at, now)

    async def _hydrate_macro_flag(self, state: _GambleRhythm, uid: int, now: float) -> None:
        data = await self._load_macro_flag(uid)
        if not data:
            return
        try:
            flagged_at = float(data.get("flagged_at") or 0)
            last_at = float(data.get("last_at") or 0)
        except (TypeError, ValueError):
            return
        if not flagged_at or not last_at or now - last_at >= MACRO_IDLE_RESET:
            await self._clear_macro_flag(uid)
            return
        state.flagged_at = flagged_at
        state.last_at = last_at
        chance = macro_win_chance(flagged_at, now)
        log.info(
            "Macro still active: %s - win chance %.0f%%",
            state.label or uid,
            chance * 100,
        )

    async def _drop_macro_flag(self, state: _GambleRhythm, uid: int) -> None:
        if not state.flagged_at:
            return
        state.flagged_at = 0.0
        state.logged_steps = -1
        await self._clear_macro_flag(uid)
        log.info(
            "Macro cleared: %s - win chance back to %.0f%%",
            state.label or uid,
            PLAYER_WIN_CHANCE * 100,
        )

    def _macro_redis(self):
        redis = getattr(self.bot, "redis", None)
        if redis is None or not getattr(redis, "enabled", False):
            return None
        return redis

    async def _load_macro_flag(self, uid: int) -> dict | None:
        redis = self._macro_redis()
        if redis is None:
            return None
        try:
            data = await redis.get("gamble", "macro", uid)
        except Exception:
            log.debug("macro flag read failed user=%s", uid, exc_info=True)
            return None
        return data if isinstance(data, dict) else None

    async def _save_macro_flag(self, uid: int, flagged_at: float, last_at: float) -> None:
        redis = self._macro_redis()
        if redis is None:
            return
        try:
            await redis.set(
                "gamble",
                "macro",
                uid,
                value={"flagged_at": flagged_at, "last_at": last_at},
                ttl=MACRO_FLAG_TTL,
            )
        except Exception:
            log.debug("macro flag write failed user=%s", uid, exc_info=True)

    async def _clear_macro_flag(self, uid: int) -> None:
        redis = self._macro_redis()
        if redis is None:
            return
        try:
            await redis.delete("gamble", "macro", uid)
        except Exception:
            log.debug("macro flag delete failed user=%s", uid, exc_info=True)

    async def cog_load(self) -> None:
        pass

    async def cog_unload(self) -> None:
        pass

    # ----------------------------------------------------------------- Balance
    # ----------------------------------------------------------------- Balance
    @commands.command(
        name="balance",
        aliases=["bal", "wallet", "cash"],
        description="Check your or another member's coin balance",
        extras={
            "bot": "none",
            "syntax": "{prefix}balance [user]",
            "example": "{prefix}balance bob",
        },
    )
    @commands.cooldown(1, 3.0, commands.BucketType.user)
    async def balance(self, ctx: commands.Context, *, user: str | None = None) -> None:
        """Check balance command."""
        if user:
            result = await self.bot.find.user(ctx, user)
            if not result.found:
                return await embeds.warn(ctx, result.error)
            target = result.result
        else:
            target = ctx.author

        economy = await self.bot.economydb.get_economy(target.id)
        wallet = economy.get("wallet", 0)
        bank = economy.get("bank", 0)

        wallet_str = f"{wallet:,.0f}"
        coin_emote = emote.bloobcoins

        if bank > 0:
            bank_str = f" and a bank balance of **{bank:,.0f} coins**"
            if target.id == ctx.author.id:
                desc = f"{coin_emote} You have a wallet balance of **{wallet_str}**{bank_str}!"
            else:
                desc = f"{coin_emote} **{target.name}** has a wallet balance of **{wallet_str}**{bank_str}!"
        else:
            if target.id == ctx.author.id:
                desc = f"{coin_emote} You have a wallet balance of **{wallet_str} coins**!"
            else:
                desc = f"{coin_emote} **{target.name}** has a wallet balance of **{wallet_str} coins**!"

        await embeds.default(ctx, desc)

    # ---------------------------------------------------------------- Deposit
    @commands.command(
        name="deposit",
        aliases=["dep"],
        description="Deposit coins from your wallet into your bank",
        extras={
            "bot": "none",
            "syntax": "{prefix}deposit (amount)",
            "example": "{prefix}deposit 5000",
        },
    )
    @commands.cooldown(1, 3.0, commands.BucketType.user)
    async def deposit(self, ctx: commands.Context, amount_str: str | None = None) -> None:
        """Deposit coins into your bank."""
        if not amount_str:
            return await show_command_help(ctx)

        economy = await self.bot.economydb.get_economy(ctx.author.id)
        wallet = economy.get("wallet", 0)
        bank = economy.get("bank", 0)
        capacity = economy.get("bank_capacity", DEFAULT_BANK_CAPACITY)

        if wallet <= 0:
            return await embeds.warn(ctx, "You don't have any coins in your wallet to deposit!")

        space = max(0, capacity - bank)
        if space <= 0:
            return await embeds.warn(
                ctx,
                f"Your bank is already full (**{format_currency(bank)}** / **{format_currency(capacity)}** coins)!\n"
                "Buy banknotes in `/store browse` to expand your bank storage.",
            )

        clean = amount_str.lower().strip().replace(",", "")
        if clean in ("all", "max"):
            to_deposit = min(wallet, space)
        elif clean == "half":
            to_deposit = min(max(1, wallet // 2), space)
        elif clean.endswith("%"):
            try:
                pct = float(clean[:-1])
                if not math.isfinite(pct) or pct <= 0 or pct > 100:
                    return await show_command_help(ctx)
                to_deposit = int((pct / 100.0) * wallet)
                if to_deposit <= 0:
                    return await embeds.warn(ctx, "Amount too small to deposit.")
            except (ValueError, OverflowError):
                return await show_command_help(ctx)
        else:
            to_deposit = parse_amount(amount_str, wallet)
            if to_deposit is None or to_deposit <= 0:
                return await show_command_help(ctx)

        if to_deposit > wallet:
            return await embeds.warn(ctx, f"You only have **{format_currency(wallet)}** coins in your wallet!")

        if (bank + to_deposit) > capacity:
            return await embeds.warn(
                ctx,
                f"That deposit would exceed your bank capacity!\n"
                f"You can only deposit up to **{format_currency(space)}** more coins.\n"
                "Expand your storage with `/store browse`.",
            )

        res = await self.bot.economydb.atomic_deposit(ctx.author.id, to_deposit)
        if not res.get("success"):
            err = res.get("error")
            if err == "bank_full":
                max_allowed = res.get("max_allowed", 0)
                return await embeds.warn(
                    ctx,
                    f"Your bank can only hold **{format_currency(max_allowed)}** more coins! (Capacity: **{format_currency(res.get('capacity', capacity))}**)",
                )
            elif err == "insufficient_wallet":
                return await embeds.warn(ctx, "You don't have enough coins in your wallet.")
            return await embeds.warn(ctx, "Failed to complete deposit. Please try again.")

        return await embeds.success(
            ctx,
            f"Successfully deposited **{format_currency(to_deposit)}** coins into your bank!",
        )

    # ---------------------------------------------------------------- Withdraw
    @commands.command(
        name="withdraw",
        aliases=["with"],
        description="Withdraw coins from your bank into your wallet",
        extras={
            "bot": "none",
            "syntax": "{prefix}withdraw (amount)",
            "example": "{prefix}withdraw 5000",
        },
    )
    @commands.cooldown(1, 3.0, commands.BucketType.user)
    async def withdraw(self, ctx: commands.Context, amount_str: str | None = None) -> None:
        """Withdraw coins from your bank."""
        if not amount_str:
            return await show_command_help(ctx)

        economy = await self.bot.economydb.get_economy(ctx.author.id)
        bank = economy.get("bank", 0)

        if bank <= 0:
            return await embeds.warn(ctx, "You don't have any coins stored in your bank!")

        clean = amount_str.lower().strip().replace(",", "")
        if clean in ("all", "max"):
            to_withdraw = bank
        elif clean == "half":
            to_withdraw = max(1, bank // 2)
        elif clean.endswith("%"):
            try:
                pct = float(clean[:-1])
                if not math.isfinite(pct) or pct <= 0 or pct > 100:
                    return await show_command_help(ctx)
                to_withdraw = int((pct / 100.0) * bank)
                if to_withdraw <= 0:
                    return await embeds.warn(ctx, "Amount too small to withdraw.")
            except (ValueError, OverflowError):
                return await show_command_help(ctx)
        else:
            to_withdraw = parse_amount(amount_str, bank)
            if to_withdraw is None or to_withdraw <= 0:
                return await show_command_help(ctx)

        if to_withdraw > bank:
            return await embeds.warn(ctx, f"You only have **{format_currency(bank)}** coins in your bank!")

        res = await self.bot.economydb.atomic_withdraw(ctx.author.id, to_withdraw)
        if not res.get("success"):
            return await embeds.warn(ctx, "You don't have enough coins in your bank to withdraw that amount.")

        return await embeds.success(
            ctx,
            f"Successfully withdrew **{format_currency(to_withdraw)}** coins from your bank!",
        )

    # --------------------------------------------------------------------- Send
    @commands.command(
        name="send",
        aliases=["give", "pay"],
        description="Send coins from your wallet to another member with confirmation",
        extras={
            "bot": "none",
            "syntax": "{prefix}send (user) (amount)",
            "example": "{prefix}send bob 1000",
        },
    )
    @commands.cooldown(1, 3.0, commands.BucketType.user)
    async def send(self, ctx: commands.Context, user: str = None, amount: str = None) -> None:
        """Send coins to another user with confirmation buttons."""
        if not user or not amount:
            return await show_command_help(ctx)

        economy = await self.bot.economydb.get_economy(ctx.author.id)
        wallet = economy.get("wallet", 0)

        # Support flexible argument order: send (amount) (user) or send (user) (amount)
        first_amt = parse_amount(user, wallet)
        second_amt = parse_amount(amount, wallet)
        if first_amt is not None and second_amt is None:
            user, amount = amount, user

        result = await self.bot.find.user(ctx, user)
        if not result.found:
            return await embeds.warn(ctx, result.error)
        target = result.result

        if target.id == ctx.author.id:
            return await embeds.warn(ctx, "You cannot send coins to yourself!")

        if target.bot:
            return await embeds.warn(ctx, "You cannot send coins to bots!")

        transfer_amount = parse_amount(amount, wallet)
        if transfer_amount is None or transfer_amount <= 0:
            return await show_command_help(ctx)

        if transfer_amount > wallet:
            return await embeds.warn(
                ctx,
                f"You only have **{format_currency(wallet)}** coins in your wallet!",
            )

        view = ConfirmCard(
            ctx.author.id,
            f"Are you sure you want to send **{format_currency(transfer_amount)}** coins to {target.mention}?",
            timeout=30.0,
        )
        msg = await ctx.send(view=view, allowed_mentions=discord.AllowedMentions.none())

        await view.wait()

        if view.value is True:
            transfer_res = await self.bot.economydb.atomic_transfer(ctx.author.id, target.id, transfer_amount)
            if not transfer_res["success"]:
                return await embeds.warn(
                    ctx,
                    "Transaction failed: you do not have enough coins in your wallet anymore!",
                    message=msg,
                )

            success_card = _card(
                f"{emote.approve} Successfully sent **{format_currency(transfer_amount)}** coins to {target.mention}!"
            )
            return await msg.edit(view=success_card, allowed_mentions=discord.AllowedMentions.none())

        else:
            cancel_card = _card(f"{emote.warn} Transaction canceled.")
            return await msg.edit(view=cancel_card)

    # ------------------------------------------------------------------- Daily
    @commands.command(
        name="daily",
        aliases=["claim"],
        description="Claim your daily coin reward and build streaks",
        extras={
            "bot": "none",
            "syntax": "{prefix}daily",
            "example": "{prefix}daily",
        },
    )
    @commands.cooldown(1, 3.0, commands.BucketType.user)
    async def daily(self, ctx: commands.Context) -> None:
        """Claim daily coins."""
        res = await self.bot.economydb.claim_daily(ctx.author.id)

        if not res["success"]:
            unix_ts = res.get("next_claim_timestamp", 0)
            return await embeds.warn(
                ctx,
                f"You can claim your **daily reward** <t:{unix_ts}:R>",
            )

        reward = res["reward"]
        streak = res["streak"]
        next_reward = res["next_reward"]

        if streak > 1:
            desc = (
                f"Claimed **{format_currency(reward)}** coins! **{streak} day streak!**\n"
                f"-# Next daily reward: **{format_currency(next_reward)}** coins"
            )
        else:
            desc = (
                f"Claimed **{format_currency(reward)}** coins!\n"
                f"-# Keep your daily streak active for bonus coin multipliers!"
            )

        await self.bot.economydb.log_event(
            ctx.author.id,
            "daily",
            bet_amount=0,
            payout_amount=reward,
            profit=reward,
            multiplier=1.0,
            metadata={"streak": streak},
        )
        await embeds.success(ctx, desc)

    # =========================================================================
    # Earning Scenarios & Flavors
    # =========================================================================
    WORK_JOBS = [
        ("Software Engineer", "fixed a critical bug in production without breaking anything else"),
        ("Barista", "brewed 140 iced oat milk lattes during the morning rush hour"),
        ("Discord Moderator", "banned a wave of 50 crypto spam bots and kept the chat clean"),
        ("Dog Walker", "safely walked a pack of 6 hyperactive golden retrievers in the park"),
        ("Private Investigator", "uncovered the secret formula and delivered the confidential files"),
        ("Pastry Chef", "baked a fresh batch of warm flaky almond croissants that sold out instantly"),
        ("Twitch Streamer", "streamed for 4 hours and received a generous raid of supporters"),
        ("Graphic Designer", "designed a stunning minimalist brand logo on the very first try"),
        ("Stunt Double", "jumped off a moving train onto a giant safety cushion for an action scene"),
        ("Astronaut", "conducted a spacewalk to repair the space station solar array"),
        ("Archaeologist", "carefully brushed centuries of dust off a buried ancient gold relic"),
        ("Food Critic", "reviewed a hidden underground ramen shop and awarded it 5 stars"),
        ("Mechanic", "tuned a twin-turbo V8 engine until it purred like a kitten"),
        ("Librarian", "re-cataloged hundreds of rare vintage mystery manuscripts"),
        ("Wildlife Photographer", "captured an award-winning close-up of a snow leopard"),
    ]

    BEG_FAILS = [
        "A pedestrian gave you a judgmental side-eye and speed-walked across the street.",
        "Someone threw an empty boba cup at your feet and told you to get a real job.",
        "You begged Elon Musk, but he lectured you on Dogecoin and drove away in a Cybertruck.",
        "A stray pigeon swooped down, pecked at your shoelaces, and flew off.",
        "Someone handed you a paper napkin with an unsolicited motivational quote written on it.",
        "A grandma patted your head, offered you a dusty unwrapped butterscotch candy, and walked away.",
        "You shook your coin cup for 5 minutes, but nobody even made eye contact.",
        "A stray alley cat hissed loudly at you and swiped at your cup.",
        "A mall security guard walked up and politely asked you to move along.",
        "A hipster looked at you and sighed: *'Your aura is just so spiritually misaligned right now.'*",
        "Someone dropped a plastic arcade token into your cup thinking it was a coin.",
    ]

    BEG_SUCCESSES = [
        "A kindhearted stranger smiled warmly and tossed **{coins}** coins into your cup.",
        "An eccentric billionaire handed you **{coins}** coins just so you'd stop singing.",
        "You found **{coins}** coins resting in the coin return slot of a vending machine.",
        "A passerby took pity on your theatrical sob story and dropped **{coins}** coins in your hat.",
        "A friendly skater kid tipped you **{coins}** coins for having a funny cardboard sign.",
        "Someone dropped their grocery bag, and after you helped pick it up, they rewarded you with **{coins}** coins.",
    ]

    CRIME_SUCCESSES = [
        "You successfully hacked an offshore bank server and laundered **{coins}** coins!",
        "You shoplifted a crate of high-end graphics cards and fenced them for **{coins}** coins!",
        "You pickpocketed an arrogant crypto bro at an upscale gala for **{coins}** coins!",
        "You executed a daring art museum heist and sold a stolen painting for **{coins}** coins!",
        "You hijacked a rival gang's armored courier van and escaped with **{coins}** coins in unmarked cash!",
        "You ran an underground high-stakes poker room and raked in **{coins}** coins!",
        "You siphoned **{coins}** coins from a corrupt CEO's slush fund without leaving a trace!",
    ]

    CRIME_FAILS = [
        "You tripped the bank's silent alarm and SWAT surrounded the block!",
        "The store manager tackled you into a pyramid of soup cans and called the police!",
        "Your getaway driver got stuck in rush hour traffic and abandoned you on foot!",
        "You accidentally attempted to pickpocket an undercover federal agent!",
        "A pack of trained guard dogs cornered you in the museum courtyard!",
        "The security camera footage went viral on TikTok and the authorities tracked you down!",
    ]

    PRAY_BLESSINGS = [
        "Cupid heard your humble prayers and fired an arrow of good fortune, blessing you with **{coins}** coins!",
        "The clouds parted with a soft golden radiance, showering you with a divine blessing of **{coins}** coins.",
        "A gentle celestial breeze swept past your hands, leaving behind **{coins}** coins.",
        "You bowed your head in solemn devotion, and the gods of luck answered with a gift of **{coins}** coins.",
        "A guardian angel visited in a dream and gifted you a sacred pouch containing **{coins}** coins.",
        "The divine pantheon acknowledged your loyalty and rewarded you with **{coins}** coins.",
    ]

    # ------------------------------------------------------------------- Work
    @commands.command(
        name="work",
        aliases=["job"],
        description="Work a random shift to earn coins",
        extras={
            "bot": "none",
            "syntax": "{prefix}work",
            "example": "{prefix}work",
        },
    )
    @commands.cooldown(1, 600.0, commands.BucketType.user)
    async def work(self, ctx: commands.Context) -> None:
        """Do a random job and earn coins."""
        job, action = random.choice(self.WORK_JOBS)
        payout = random.randint(500, 2500)
        await self.bot.economydb.add_wallet(ctx.author.id, payout)
        await self.bot.economydb.log_event(
            ctx.author.id,
            "work",
            bet_amount=0,
            payout_amount=payout,
            profit=payout,
            multiplier=1.0,
            metadata={"job": job},
        )
        await embeds.success(
            ctx,
            f"You worked as a **{job}** and {action}. You earned **{format_currency(payout)}** coins!",
        )

    # ------------------------------------------------------------------- Beg
    @commands.command(
        name="beg",
        description="Beg strangers on the street for spare coins",
        extras={
            "bot": "none",
            "syntax": "{prefix}beg",
            "example": "{prefix}beg",
        },
    )
    @commands.cooldown(1, 120.0, commands.BucketType.user)
    async def beg(self, ctx: commands.Context) -> None:
        """Beg for scraps with high fail flavor."""
        # 50% chance of failing
        if random.random() < 0.50:
            fail_msg = random.choice(self.BEG_FAILS)
            await self.bot.economydb.log_event(
                ctx.author.id,
                "beg",
                bet_amount=0,
                payout_amount=0,
                profit=0,
                multiplier=0.0,
                metadata={"outcome": "fail"},
            )
            return await embeds.warn(ctx, fail_msg)

        payout = random.randint(50, 600)
        await self.bot.economydb.add_wallet(ctx.author.id, payout)
        await self.bot.economydb.log_event(
            ctx.author.id,
            "beg",
            bet_amount=0,
            payout_amount=payout,
            profit=payout,
            multiplier=1.0,
            metadata={"outcome": "success"},
        )
        scenario = random.choice(self.BEG_SUCCESSES)
        await embeds.success(ctx, scenario.format(coins=format_currency(payout)), emoji=emote.beg)

    # ------------------------------------------------------------------- Pray
    @commands.hybrid_command(
        name="pray",
        aliases=["bless"],
        description="Pray to the deities for a divine coin blessing",
        extras={
            "bot": "none",
            "syntax": "{prefix}pray",
            "example": "{prefix}pray",
        },
    )
    @commands.cooldown(1, 7200.0, commands.BucketType.user)
    async def pray(self, ctx: commands.Context) -> None:
        """Pray for a small blessing payout with a long cooldown."""
        payout = random.randint(300, 1500)
        await self.bot.economydb.add_wallet(ctx.author.id, payout)
        await self.bot.economydb.log_event(
            ctx.author.id,
            "pray",
            bet_amount=0,
            payout_amount=payout,
            profit=payout,
            multiplier=1.0,
            metadata={},
        )
        scenario = random.choice(self.PRAY_BLESSINGS)
        await embeds.success(ctx, scenario.format(coins=format_currency(payout)))

    async def _place_bet(self, ctx: commands.Context, amount: str | None) -> int | None:
        """Validate a stake and deduct it atomically. Wrong usage opens command help."""
        if not amount:
            await show_command_help(ctx)
            return None

        economy = await self.bot.economydb.get_economy(ctx.author.id)
        wallet = economy.get("wallet", 0)
        if wallet <= 0:
            await embeds.warn(ctx, "You do not have any coins in your wallet to bet!")
            return None

        bet_amount = parse_amount(amount, wallet, max_amount=MAX_GAMBLE_BET)
        if bet_amount is None or bet_amount <= 0:
            await show_command_help(ctx)
            return None

        bet_amount = min(bet_amount, MAX_GAMBLE_BET)
        if bet_amount > wallet:
            await embeds.warn(
                ctx,
                f"You only have **{format_currency(wallet)}** coins in your wallet!",
            )
            return None

        result = await self.bot.economydb.atomic_deduct_wallet(ctx.author.id, bet_amount)
        if not result.get("success"):
            if result.get("error") == "insufficient_wallet":
                current = int(result.get("wallet", 0))
                await embeds.warn(
                    ctx,
                    f"You only have **{format_currency(current)}** coins in your wallet!",
                )
            return None

        uid = int(ctx.author.id)
        self._active_bet_2x.discard(uid)

        await self._track_gamble_cadence(ctx)
        await gamble_xp(self.bot, ctx)
        return bet_amount

    async def _open_gamble(
        self,
        ctx: commands.Context,
        view: discord.ui.LayoutView,
    ):
        """Send the opening gamble message. None means the stake should be refunded."""
        try:
            return await ctx.reply(view=view, mention_author=False)
        except Exception:
            try:
                return await ctx.send(view=view)
            except Exception:
                return None

    async def _pay_win(self, ctx: commands.Context, bet_amount: int, *, is_2x: bool = False) -> int:
        """Return profit amount. Pays 1:1 normally, or 2:1 net profit if is_2x is True."""
        profit = bet_amount * 2 if is_2x else bet_amount
        payout = bet_amount + profit
        await self.bot.economydb.add_wallet(ctx.author.id, payout)
        return profit

    # ---------------------------------------------------------------- Coinflip
    @commands.command(
        name="coinflip",
        aliases=["cf", "flip"],
        description="Flip a coin. 50% chance it matches your call, pays 1:1",
        extras={
            "bot": "none",
            "syntax": "{prefix}coinflip (amount) [heads/tails]",
            "example": "{prefix}coinflip 100 heads",
        },
    )
    @commands.cooldown(1, 3.0, commands.BucketType.user)
    async def coinflip(self, ctx: commands.Context, amount: str = None, choice: str | None = None) -> None:
        """Flip a coin. One roll, 50% for the player, pays 1:1."""
        async with self._gamble_session(ctx) as allowed:
            if not allowed:
                return

            sides = ("heads", "tails", "head", "tail", "h", "t")
            if amount and amount.lower().strip() in sides:
                if choice:
                    amount, choice = choice, amount
                else:
                    choice = amount
                    amount = "100"

            if choice:
                called = choice.lower().strip()
                if called in ("t", "tail", "tails"):
                    user_choice = "tails"
                elif called in ("h", "head", "heads"):
                    user_choice = "heads"
                else:
                    return await show_command_help(ctx)
            else:
                user_choice = _rng.choice(("heads", "tails"))

            bet_amount = await self._place_bet(ctx, amount)
            if bet_amount is None:
                return

            is_2x = self._pop_bet_2x(ctx.author.id)

            flip_card = _card(f"{COINFLIP} Spinning a coin for **{format_currency(bet_amount)}** coins...")
            msg = await self._open_gamble(ctx, flip_card)
            if msg is None:
                await self.bot.economydb.add_wallet(ctx.author.id, bet_amount)
                if is_2x:
                    await self._restore_bet_2x(ctx.author.id)
                return

            await asyncio.sleep(1.5)
            won = await self._roll(ctx, bet_amount)
            outcome = user_choice if won else ("tails" if user_choice == "heads" else "heads")
            outcome_emoji = HEAD if outcome == "heads" else TAIL

            if won:
                profit = await self._pay_win(ctx, bet_amount, is_2x=is_2x)
                bonus_tag = " (2x Super Luck)" if is_2x else ""
                res_card = _card(
                    f"{outcome_emoji} You chose **{user_choice}** and it landed on **{outcome}**!\n"
                    f"{emote.approve} You won **{format_currency(profit)}** coins!{bonus_tag}"
                )
            else:
                res_card = _card(
                    f"{outcome_emoji} You chose **{user_choice}**, but it landed on **{outcome}**!\n"
                    f"You lost **{format_currency(bet_amount)}** coins!"
                )

            try:
                await msg.edit(view=res_card)
            except Exception:
                log.exception("coinflip failed")

    # -------------------------------------------------------------------- Dice
    @commands.hybrid_command(
        name="dice",
        aliases=["roll"],
        description="Roll dice against the house. You win 50% of rolls, pays 1:1",
        extras={
            "bot": "none",
            "syntax": "{prefix}dice (amount)",
            "example": "{prefix}dice 100",
        },
    )
    @app_commands.describe(amount="How many coins to bet, or 'all' / 'half'")
    @commands.cooldown(1, 3.0, commands.BucketType.user)
    async def dice(self, ctx: commands.Context, amount: str = None) -> None:
        """Roll 2d6 against the house. One roll, 50% for the player, pays 1:1."""
        async with self._gamble_session(ctx) as allowed:
            if not allowed:
                return

            bet_amount = await self._place_bet(ctx, amount)
            if bet_amount is None:
                return

            is_2x = self._pop_bet_2x(ctx.author.id)

            roll_card = _card(f"Rolling the dice for **{format_currency(bet_amount)}** coins...")
            msg = await self._open_gamble(ctx, roll_card)
            if msg is None:
                await self.bot.economydb.add_wallet(ctx.author.id, bet_amount)
                if is_2x:
                    await self._restore_bet_2x(ctx.author.id)
                return

            await asyncio.sleep(1.2)
            won = await self._roll(ctx, bet_amount)
            p1, p2, player_total, c1, c2, cupi_total = opposed_dice(won)
            player_dice = f"{DICE_FACES.get(p1, '⚀')} {DICE_FACES.get(p2, '⚀')}"
            cupi_dice = f"{DICE_FACES.get(c1, '⚀')} {DICE_FACES.get(c2, '⚀')}"

            if won:
                profit = await self._pay_win(ctx, bet_amount, is_2x=is_2x)
                bonus_tag = " (2x Super Luck)" if is_2x else ""
                await self.bot.economydb.log_event(
                    ctx.author.id,
                    "dice",
                    bet_amount=bet_amount,
                    payout_amount=bet_amount + profit,
                    profit=profit,
                    multiplier=2.0 if is_2x else 1.0,
                    metadata={"player_roll": player_total, "house_roll": cupi_total},
                )
                res_card = _card(
                    f"You rolled **{player_total}** ({player_dice}) against the house's **{cupi_total}** ({cupi_dice}).\n"
                    f"{emote.approve} You won **{format_currency(profit)}** coins.{bonus_tag}"
                )
            else:
                await self.bot.economydb.log_event(
                    ctx.author.id,
                    "dice",
                    bet_amount=bet_amount,
                    payout_amount=0,
                    profit=-bet_amount,
                    multiplier=0.0,
                    metadata={"player_roll": player_total, "house_roll": cupi_total},
                )
                res_card = _card(
                    f"You rolled **{player_total}** ({player_dice}) against the house's **{cupi_total}** ({cupi_dice}).\n"
                    f"You lost **{format_currency(bet_amount)}** coins."
                )

            try:
                await msg.edit(view=res_card)
            except Exception:
                log.exception("dice failed")

    # ------------------------------------------------------------------- Slots
    @commands.command(
        name="slot",
        aliases=["slots", "spin"],
        description="Spin the slots. OWO (10x), Cow (5x), Cherry (3x), Heart (2x), Eggplant (break-even)",
        extras={
            "bot": "none",
            "syntax": "{prefix}slot (amount)",
            "example": "{prefix}slot 100\n{prefix}slot 5k",
        },
    )
    @commands.cooldown(1, 3.0, commands.BucketType.user)
    async def slot(self, ctx: commands.Context, amount: str = None) -> None:
        """Spin three reels. Tiered payouts: OWO (10x), Cow (5x), Cherry (3x), Heart (2x), Eggplant (1x break-even)."""
        async with self._gamble_session(ctx) as allowed:
            if not allowed:
                return

            bet_amount = await self._place_bet(ctx, amount)
            if bet_amount is None:
                return

            is_2x = self._pop_bet_2x(ctx.author.id)

            # Payout tiers:
            # - OWO: 10x
            # - Cowoncy: 5x
            # - Cherry: 3x
            # - Heart: 2x
            # - Eggplant: 1x (Break-even: full refund, no profit no loss)
            # - 2 match or no match: 0x (Lose it all)
            win_tiers = [
                ("bob", [SLOT_B, SLOT_O, SLOT_B], 10, 0.02),
                ("cow", [COWONCY, COWONCY, COWONCY], 5, 0.06),
                ("cherry", [CHERRY, CHERRY, CHERRY], 3, 0.14),
                ("heart", [HEART, HEART, HEART], 2, 0.26),
                ("egg", [EGGPLANT, EGGPLANT, EGGPLANT], 1, 0.52),
            ]

            won = await self._roll(ctx, bet_amount)
            if won:
                tier_names = [t[0] for t in win_tiers]
                tier_weights = [t[3] for t in win_tiers]
                chosen_name = _rng.choices(tier_names, weights=tier_weights, k=1)[0]
                chosen_tier = next(t for t in win_tiers if t[0] == chosen_name)
                _, (s1, s2, s3), multiplier, _ = chosen_tier
            else:
                symbols = [COWONCY, HEART, CHERRY, EGGPLANT, SLOT_O, SLOT_B]
                multiplier = 0
                while True:
                    s1, s2, s3 = _rng.choice(symbols), _rng.choice(symbols), _rng.choice(symbols)
                    if not (s1 == s2 == s3) and not (s1 == SLOT_B and s2 == SLOT_O and s3 == SLOT_B):
                        break

            display_reels = [SLOT_GIF, SLOT_GIF, SLOT_GIF]
            invis = get_emoji("invis", "\u200b")

            def slot_card(
                reels: list[str], *, author_name: str = "slot machine", note: str = "Please wait while for the result"
            ) -> discord.ui.LayoutView:
                return _card(
                    f"### {author_name}\n# {invis}{reels[0]}{reels[1]}{reels[2]}{invis}",
                    footer=note,
                    thumbnail=ctx.author.display_avatar.url,
                )

            msg = await self._open_gamble(
                ctx, slot_card(display_reels, author_name="slot machine", note="Please wait while for the result")
            )
            if msg is None:
                await self.bot.economydb.add_wallet(ctx.author.id, bet_amount)
                if is_2x:
                    await self._restore_bet_2x(ctx.author.id)
                return

            final_reels = [s1, s2, s3]
            for index in range(3):
                await asyncio.sleep(1.5 if index == 2 else 1.0)
                display_reels[index] = final_reels[index]
                try:
                    await msg.edit(
                        view=slot_card(
                            display_reels, author_name="slot machine", note="Please wait while for the result"
                        )
                    )
                except Exception:
                    log.exception("slot failed")

            bonus_tag = " (2x Super Luck)" if is_2x else ""
            if multiplier > 1:
                base_profit = bet_amount * (multiplier - 1)
                profit = base_profit * 2 if is_2x else base_profit
                payout = bet_amount + profit
                await self.bot.economydb.add_wallet(ctx.author.id, payout)
                author_name = f"You won {format_currency(payout)}"
                if multiplier == 10:
                    result_text = f"JACKPOT! You won {format_currency(profit)} coins! (10x){bonus_tag}"
                else:
                    result_text = f"You won {format_currency(profit)} coins! ({multiplier}x){bonus_tag}"
                await self.bot.economydb.log_event(
                    ctx.author.id,
                    "slots",
                    bet_amount=bet_amount,
                    payout_amount=payout,
                    profit=profit,
                    multiplier=float(multiplier),
                    metadata={"reels": [str(s1), str(s2), str(s3)], "is_2x": is_2x},
                )
            elif multiplier == 1:
                # Eggplant triple: 0 net profit / no loss, original bet returned
                await self.bot.economydb.add_wallet(ctx.author.id, bet_amount)
                author_name = f"You won {format_currency(bet_amount)}"
                result_text = "You broke even. Your bet was returned!"
                await self.bot.economydb.log_event(
                    ctx.author.id,
                    "slots",
                    bet_amount=bet_amount,
                    payout_amount=bet_amount,
                    profit=0,
                    multiplier=1.0,
                    metadata={"reels": [str(s1), str(s2), str(s3)]},
                )
            else:
                # 2 match or no match: lose it all
                author_name = f"You lost {format_currency(bet_amount)}"
                result_text = f"You lost {format_currency(bet_amount)} coins!"
                await self.bot.economydb.log_event(
                    ctx.author.id,
                    "slots",
                    bet_amount=bet_amount,
                    payout_amount=0,
                    profit=-bet_amount,
                    multiplier=0.0,
                    metadata={"reels": [str(s1), str(s2), str(s3)]},
                )

            try:
                await msg.edit(view=slot_card(final_reels, author_name=author_name, note=result_text))
            except Exception:
                log.exception("slot failed")

    # -------------------------------------------------------------- Blackjack
    @commands.hybrid_command(
        name="blackjack",
        aliases=["bj"],
        description="Play blackjack against the dealer with Hit (👊) and Stand (🛑) reactions",
        extras={
            "bot": "add_reactions,read_message_history",
            "syntax": "{prefix}blackjack (amount)",
            "example": "{prefix}blackjack 100\n{prefix}bj 5k",
        },
    )
    @app_commands.describe(amount="How many coins to bet, or 'all' / 'half'")
    @commands.cooldown(1, 3.0, commands.BucketType.user)
    async def blackjack(self, ctx: commands.Context, amount: str = None) -> None:
        """Play blackjack against the dealer with Hit (👊) and Stand (🛑) reactions."""
        async with self._gamble_session(ctx) as allowed:
            if not allowed:
                return

            bet_amount = await self._place_bet(ctx, amount)
            if bet_amount is None:
                return

            is_2x = self._pop_bet_2x(ctx.author.id)

            deck = _new_bj_deck()
            player_hand = [deck.pop(), deck.pop()]
            dealer_hand = [deck.pop(), deck.pop()]

            initial_card = _make_bj_card(
                ctx.author,
                dealer_hand,
                player_hand,
                hide_dealer=True,
                status="game in progress",
                bet_amount=bet_amount,
            )

            msg = await self._open_gamble(ctx, initial_card)
            if msg is None:
                await self.bot.economydb.add_wallet(ctx.author.id, bet_amount)
                if is_2x:
                    await self._restore_bet_2x(ctx.author.id)
                return

            for emoji in ("👊", "🛑"):
                try:
                    await msg.add_reaction(emoji)
                except Exception:
                    log.exception("blackjack failed")

            def check(reaction: discord.Reaction, user: discord.User | discord.Member) -> bool:
                return (
                    user.id == ctx.author.id and reaction.message.id == msg.id and str(reaction.emoji) in ("👊", "🛑")
                )

            while True:
                try:
                    reaction, user = await self.bot.wait_for("reaction_add", timeout=60.0, check=check)
                except TimeoutError:
                    _, _, status, _ = await _resolve_bj_dealer(
                        self.bot, ctx.author.id, bet_amount, deck, player_hand, dealer_hand, is_2x=is_2x
                    )
                    timeout_card = _make_bj_card(
                        ctx.author,
                        dealer_hand,
                        player_hand,
                        hide_dealer=False,
                        status=f"{status} (Timed out)",
                        bet_amount=bet_amount,
                    )
                    try:
                        await msg.edit(view=timeout_card)
                    except Exception:
                        log.exception("blackjack failed")
                    break

                emoji_str = str(reaction.emoji)

                # Process reaction immediately. Once reacted, action is locked in.
                try:
                    await msg.remove_reaction(reaction.emoji, user)
                except Exception:
                    log.exception("blackjack failed")

                if emoji_str == "🛑":
                    _, _, status, _ = await _resolve_bj_dealer(
                        self.bot, ctx.author.id, bet_amount, deck, player_hand, dealer_hand, is_2x=is_2x
                    )
                    final_card = _make_bj_card(
                        ctx.author,
                        dealer_hand,
                        player_hand,
                        hide_dealer=False,
                        status=status,
                        bet_amount=bet_amount,
                    )
                    try:
                        await msg.edit(view=final_card)
                    except Exception:
                        log.exception("blackjack failed")
                    break

                if emoji_str == "👊":
                    player_hand.append(deck.pop())

                    p_total, _ = _calculate_bj_hand(player_hand)

                    if p_total > 21:
                        bust_card = _make_bj_card(
                            ctx.author,
                            dealer_hand,
                            player_hand,
                            hide_dealer=False,
                            status=f"You busted and lost {format_currency(bet_amount)} coins!",
                            bet_amount=bet_amount,
                        )
                        try:
                            await msg.edit(view=bust_card)
                        except Exception:
                            log.exception("blackjack failed")
                        break

                    if p_total == 21:
                        _, _, status, _ = await _resolve_bj_dealer(
                            self.bot, ctx.author.id, bet_amount, deck, player_hand, dealer_hand, is_2x=is_2x
                        )
                        final_card = _make_bj_card(
                            ctx.author,
                            dealer_hand,
                            player_hand,
                            hide_dealer=False,
                            status=status,
                            bet_amount=bet_amount,
                        )
                        try:
                            await msg.edit(view=final_card)
                        except Exception:
                            log.exception("blackjack failed")
                        break

                    progress_card = _make_bj_card(
                        ctx.author,
                        dealer_hand,
                        player_hand,
                        hide_dealer=True,
                        status="game in progress",
                        bet_amount=bet_amount,
                    )
                    try:
                        await msg.edit(view=progress_card)
                    except Exception:
                        log.exception("blackjack failed")

    # ------------------------------------------------------------------- Mines
    @commands.hybrid_command(
        name="mines",
        aliases=["mine", "sweeper", "minesweeper"],
        description="Pick safe tiles on a 3x3 board. Cash out grows with each safe tile",
        extras={
            "bot": "none",
            "syntax": "{prefix}mines (amount) [mines]",
            "example": "{prefix}mines 1000 3",
        },
    )
    @app_commands.describe(
        amount="How many coins to bet, or 'all' / 'half'",
        mines="How many mines are hidden on the board (1-8, default 3)",
    )
    @commands.cooldown(1, 3.0, commands.BucketType.user)
    async def mine(
        self,
        ctx: commands.Context,
        amount: str | None = None,
        mines: app_commands.Range[int, 1, 8] | None = None,
    ) -> None:
        """3x3 mines. The grid is inside the card. Cash out is the button below it."""
        if not amount:
            return await show_command_help(ctx)

        mines_count = 3
        if mines is not None:
            if not 1 <= int(mines) <= 8:
                return await embeds.warn(ctx, "Mines must be between **1** and **8**.")
            mines_count = int(mines)

        async with self._gamble_session(ctx) as allowed:
            if not allowed:
                return

            bet_amount = await self._place_bet(ctx, amount)
            if bet_amount is None:
                return

            is_2x = self._pop_bet_2x(ctx.author.id)

            try:
                game_view = MinesGameView(self, ctx.author, bet_amount, mines_count, is_2x=is_2x)
                self.active_mines.add(ctx.author.id)
                msg = await cv2.reply(ctx, game_view)
                game_view.message = msg
            except Exception:
                self.active_mines.discard(ctx.author.id)
                await self.bot.economydb.add_wallet(ctx.author.id, bet_amount)
                if is_2x:
                    await self._restore_bet_2x(ctx.author.id)
                raise


async def setup(bot: commands.Bot) -> None:
    """Extension load entrypoint.

    Bloob already ships native implementations of several economy commands
    (balance/deposit/withdraw, transfer-coins via ``send``, leaderboard, daily,
    beg-via-pick, crime, coinflip, slots). We drop the ported duplicates from the
    cog before injection so the native commands keep their registrations and no
    ``CommandRegistrationError`` is raised.
    """
    cog = Economy(bot)
    _NATIVE_DUPLICATES = {
        "balance",
        "deposit",
        "withdraw",
        "send",
        "leaderboard",
        "daily",
        "beg",
        "crime",
        "coinflip",
        "slot",
        "work",
        "job",
    }
    cog.__cog_commands__ = tuple(
        c for c in cog.__cog_commands__ if not (c.parent is None and c.name in _NATIVE_DUPLICATES)
    )
    slash.mount(bot, cog, "economy", {"pray": None})
    slash.mount(bot, cog, "bet", {"dice": "dice", "blackjack": "blackjack", "mines": "mines"})
    await bot.add_cog(cog)
