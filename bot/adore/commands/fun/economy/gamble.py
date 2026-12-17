import asyncio
import logging
import random

import discord
import embeds.embed as embeds
from commands.fun.economy._level import gamble_xp
from discord import app_commands
from discord.ext import commands
from embeds.components import text_card
from utils import slash
from utils.emojis import BLOOBCOINS, COINFLIP, get_emoji
from utils.setup import hybrid

log = logging.getLogger(__name__)

MAX_BET = 500_000


class Gamble(commands.Cog):
    """Gambling game commands"""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def format_currency(self, amount: int) -> str:
        """Format currency with commas"""
        return f"{int(amount):,}"

    @hybrid.command(
        name="coinflip",
        aliases=["cf", "flip"],
        description="Flip a coin and bet on the outcome",
        syntax="{prefix}coinflip (amount) [choice]",
        example="{prefix}coinflip 100 heads",
        bot="none",
    )
    @app_commands.describe(amount="How many coins to bet, or 'all' / 'half'", choice="Heads or tails (random if empty)")
    @app_commands.choices(
        choice=[
            app_commands.Choice(name="Heads", value="heads"),
            app_commands.Choice(name="Tails", value="tails"),
        ]
    )
    async def coinflip(self, ctx: commands.Context, amount: str = None, choice: str = None):
        """Coinflip gambling game with optional choice"""
        if not amount:
            return await embeds.warn(ctx, "You must give an **amount** to bet!")

        async with ctx.typing():
            try:
                # Get gambling economy data
                economy = await self.bot.usersdb.get_gambling_economy(str(ctx.author.id))
                wallet = economy.get("wallet", 0)

                # Support swapped arguments (e.g., ,cf heads 100)
                sides = ["heads", "tails", "head", "tail", "h", "t"]
                if amount and amount.lower() in sides and choice:
                    amount, choice = choice, amount

                # Parse choice if provided (support h/head/heads, t/tail/tails, d for default/random)
                user_choice = None
                if choice:
                    choice_lower = choice.lower()
                    if choice_lower in ["h", "head", "heads"]:
                        user_choice = "heads"
                    elif choice_lower in ["t", "tail", "tails"]:
                        user_choice = "tails"
                    elif choice_lower in ["d", "default", "random"]:
                        user_choice = None  # Will be randomly chosen
                    else:
                        # Invalid choice - just randomly choose instead of showing error
                        user_choice = None

                # Parse amount with percentage, m, and k notation support
                if amount.lower() in ["all", "max"]:
                    bet_amount = wallet
                elif amount.lower() in ["half", "50-50", "50/50", "50:50"]:
                    bet_amount = wallet // 2
                elif amount.endswith("%"):
                    try:
                        percentage = float(amount[:-1])
                        if percentage < 0 or percentage > 100:
                            return await embeds.deny(ctx, "Please provide a **valid amount**")
                        bet_amount = int((percentage / 100) * wallet)
                    except ValueError:
                        return await embeds.deny(ctx, "Please provide a **valid amount**")
                elif "m" in amount.lower():
                    # Handle m notation (e.g., 1m = 1000000, 1.5m = 1500000)
                    parts = amount.lower().replace(",", "").split("m")
                    if len(parts) == 2:
                        try:
                            before_m = float(parts[0])
                            after_m = float(parts[1]) if parts[1] else 0
                            bet_amount = int(before_m * 1000000 + after_m)
                        except ValueError:
                            return await embeds.deny(ctx, "Please provide a **valid amount**")
                    else:
                        return await embeds.deny(ctx, "Please provide a **valid amount**")
                elif "k" in amount.lower():
                    # Handle k notation (e.g., 3k = 3000, 500k50 = 500050)
                    parts = amount.lower().replace(",", "").split("k")
                    if len(parts) == 2:
                        try:
                            before_k = float(parts[0])
                            after_k = float(parts[1]) if parts[1] else 0
                            bet_amount = int(before_k * 1000 + after_k)
                        except ValueError:
                            return await embeds.deny(ctx, "Please provide a **valid amount**")
                    else:
                        return await embeds.deny(ctx, "Please provide a **valid amount**")
                else:
                    try:
                        bet_amount = int(amount.replace(",", ""))
                    except ValueError:
                        return await embeds.deny(ctx, "Please provide a **valid amount**")

                # Validation
                if bet_amount <= 0:
                    return await embeds.deny(ctx, "Please provide a **valid amount**")

                # Cap at 500,000 max bet
                if bet_amount > MAX_BET:
                    bet_amount = MAX_BET

                if bet_amount > wallet:
                    return await embeds.deny(
                        ctx, f"You only have **{self.format_currency(wallet)}** coins in your **wallet**"
                    )

                deduct_res = await self.bot.economydb.atomic_deduct_wallet(
                    ctx.author.id, bet_amount, reason="coinflip_bet"
                )
                if not deduct_res.get("success"):
                    cur_wallet = int(deduct_res.get("wallet", 0))
                    return await embeds.deny(
                        ctx, f"You only have **{self.format_currency(cur_wallet)}** coins in your **wallet**"
                    )
                await gamble_xp(self.bot, ctx)

                print(f"[COINFLIP] User {ctx.author.id} betting {bet_amount} coins (wallet: {wallet})")

                # Create loading message using default embed
                loading_message = await embeds.default(
                    ctx, f"{COINFLIP} Flipping coin for **{self.format_currency(bet_amount)}** coins..."
                )

                # Wait for excitement (2 seconds)
                await asyncio.sleep(2)

                # If user didn't specify a choice, randomly choose for them
                if user_choice is None:
                    user_choice = random.choice(["heads", "tails"])

                # Determine if player wins (50% win chance)
                player_wins = random.random() < 0.50

                # Determine coin result based on whether player should win
                if player_wins:
                    coin_result = user_choice  # Player wins - coin shows their choice
                else:
                    coin_result = "tails" if user_choice == "heads" else "heads"  # Player loses - coin shows opposite

                won = user_choice == coin_result

                if won:
                    # User wins - payout bet + profit
                    profit = bet_amount
                    payout = bet_amount + profit
                    new_wallet = await self.bot.economydb.add_wallet(ctx.author.id, payout)
                    bonus_tag = ""

                    print(f"[COINFLIP] User {ctx.author.id} WON {payout} coins (new_wallet: {new_wallet})")

                    # Log to BloobChain
                    await self.bot.economydb.log_event(
                        ctx.author.id,
                        "coinflip",
                        bet_amount=bet_amount,
                        payout_amount=payout,
                        profit=profit,
                        multiplier=2.0,
                        metadata={"choice": user_choice, "result": coin_result},
                    )

                    description = f"{BLOOBCOINS} You chose **{user_choice}** and it's **{coin_result}**!\nYou won **{self.format_currency(profit)}** {BLOOBCOINS}{bonus_tag}, in total you have **{self.format_currency(new_wallet)}** {BLOOBCOINS}"

                    await loading_message.edit(view=text_card(description))
                else:
                    # User loses - bet was already deducted up front atomically
                    econ = await self.bot.economydb.get_economy(ctx.author.id)
                    new_wallet = econ.get("wallet", 0)

                    print(f"[COINFLIP] User {ctx.author.id} LOST {bet_amount} coins (new_wallet: {new_wallet})")

                    # Log to BloobChain
                    await self.bot.economydb.log_event(
                        ctx.author.id,
                        "coinflip",
                        bet_amount=bet_amount,
                        payout_amount=0,
                        profit=-bet_amount,
                        multiplier=0.0,
                        metadata={"choice": user_choice, "result": coin_result},
                    )

                    description = f"{BLOOBCOINS} You chose **{user_choice}**, but it's **{coin_result}**!\nYou lost **{self.format_currency(bet_amount)}** {BLOOBCOINS}, in total you have **{self.format_currency(new_wallet)}** {BLOOBCOINS}"

                    await loading_message.edit(view=text_card(description))

            except Exception as e:
                print(f"[Gamble] coinflip command failed: {e}")
                if (
                    "bet_amount" in locals()
                    and bet_amount > 0
                    and "deduct_res" in locals()
                    and deduct_res.get("success")
                    and not locals().get("won", False)
                ):
                    await self.bot.economydb.add_wallet(ctx.author.id, bet_amount)
                return await embeds.deny(ctx, "An error occurred while **flipping the coin**")

    @hybrid.command(
        name="slots",
        aliases=["slot", "spin"],
        description="Play the slot machine! Match symbols to win!",
        syntax="{prefix}slots (amount)",
        example="{prefix}slots 100",
        bot="none",
    )
    @app_commands.describe(amount="How many coins to bet, or 'all' / 'half'")
    async def slots(self, ctx: commands.Context, amount: str = None):
        """Slot machine gambling game with animation"""
        if not amount:
            return await embeds.warn(ctx, "You must give an **amount** to bet!")

        async with ctx.typing():
            try:
                # Get gambling economy data
                economy = await self.bot.usersdb.get_gambling_economy(str(ctx.author.id))
                wallet = economy.get("wallet", 0)

                if wallet <= 0:
                    return await embeds.deny(ctx, "You don't have any **money** in your wallet to gamble")

                # Parse amount with percentage, m, and k notation support
                if amount.lower() in ["all", "max"]:
                    bet_amount = wallet
                elif amount.lower() in ["half", "50-50", "50/50", "50:50"]:
                    bet_amount = wallet // 2
                elif amount.endswith("%"):
                    try:
                        percentage = float(amount[:-1])
                        if percentage < 0 or percentage > 100:
                            return await embeds.deny(ctx, "Please provide a **valid amount**")
                        bet_amount = int((percentage / 100) * wallet)
                    except ValueError:
                        return await embeds.deny(ctx, "Please provide a **valid amount**")
                elif "m" in amount.lower():
                    # Handle m notation (e.g., 1m = 1000000, 1.5m = 1500000)
                    parts = amount.lower().replace(",", "").split("m")
                    if len(parts) == 2:
                        try:
                            before_m = float(parts[0])
                            after_m = float(parts[1]) if parts[1] else 0
                            bet_amount = int(before_m * 1000000 + after_m)
                        except ValueError:
                            return await embeds.deny(ctx, "Please provide a **valid amount**")
                    else:
                        return await embeds.deny(ctx, "Please provide a **valid amount**")
                elif "k" in amount.lower():
                    # Handle k notation (e.g., 3k = 3000, 500k50 = 500050)
                    parts = amount.lower().replace(",", "").split("k")
                    if len(parts) == 2:
                        try:
                            before_k = float(parts[0])
                            after_k = float(parts[1]) if parts[1] else 0
                            bet_amount = int(before_k * 1000 + after_k)
                        except ValueError:
                            return await embeds.deny(ctx, "Please provide a **valid amount**")
                    else:
                        return await embeds.deny(ctx, "Please provide a **valid amount**")
                else:
                    try:
                        bet_amount = int(amount.replace(",", ""))
                    except ValueError:
                        return await embeds.deny(ctx, "Please provide a **valid amount**")

                # Validation
                if bet_amount <= 0:
                    return await embeds.deny(ctx, "Please provide a **valid amount**")

                # Cap at 500,000 max bet
                if bet_amount > MAX_BET:
                    bet_amount = MAX_BET

                if bet_amount > wallet:
                    return await embeds.deny(
                        ctx, f"You only have **{self.format_currency(wallet)}** coins in your **wallet**"
                    )

                # Deduct bet amount atomically up front
                deduct_res = await self.bot.economydb.atomic_deduct_wallet(
                    ctx.author.id, bet_amount, reason="slots_bet"
                )
                if not deduct_res.get("success"):
                    cur_wallet = int(deduct_res.get("wallet", 0))
                    return await embeds.deny(
                        ctx, f"You only have **{self.format_currency(cur_wallet)}** coins in your **wallet**"
                    )
                await gamble_xp(self.bot, ctx)

                INVIS = get_emoji("invis", "\u200b")
                SLOT_GIF = get_emoji("slot_gif", "\U0001f3b0")
                SLOT_O = get_emoji("slot_o", "\u2b55")
                SLOT_B = get_emoji("slot_b", "\U0001f171\ufe0f")
                CHERRY = get_emoji("cherry", "\U0001f352")
                COWONCY = get_emoji("cowoncy", "\U0001fa99")
                HEART = get_emoji("heart", "\u2764\ufe0f")
                EGGPLANT = get_emoji("eggplant", "\U0001f346")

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

                won = random.random() < 0.50
                if won:
                    tier_names = [t[0] for t in win_tiers]
                    tier_weights = [t[3] for t in win_tiers]
                    chosen_name = random.choices(tier_names, weights=tier_weights, k=1)[0]
                    chosen_tier = next(t for t in win_tiers if t[0] == chosen_name)
                    _, (s1, s2, s3), multiplier, _ = chosen_tier
                else:
                    symbols = [COWONCY, HEART, CHERRY, EGGPLANT, SLOT_O, SLOT_B]
                    multiplier = 0
                    while True:
                        s1, s2, s3 = random.choice(symbols), random.choice(symbols), random.choice(symbols)
                        if not (s1 == s2 == s3) and not (s1 == SLOT_B and s2 == SLOT_O and s3 == SLOT_B):
                            break

                display_reels = [SLOT_GIF, SLOT_GIF, SLOT_GIF]

                def make_slot_card(reels, *, title="Slot Machine", footer_text="Please wait for the result..."):
                    children = [
                        discord.ui.Section(
                            discord.ui.TextDisplay(f"## {title}"),
                            discord.ui.TextDisplay(f"-# {ctx.author.name}"),
                            accessory=discord.ui.Thumbnail(ctx.author.display_avatar.url),
                        ),
                        discord.ui.TextDisplay(f"# {INVIS}{reels[0]}{reels[1]}{reels[2]}{INVIS}"),
                    ]
                    if footer_text:
                        children.append(discord.ui.TextDisplay(f"-# {footer_text}"))
                    view = discord.ui.LayoutView()
                    view.add_item(discord.ui.Container(*children))
                    return view

                slot_message = await ctx.send(view=make_slot_card(display_reels))

                final_reels = [s1, s2, s3]
                for index in range(3):
                    await asyncio.sleep(1.5 if index == 2 else 1.0)
                    display_reels[index] = final_reels[index]
                    try:
                        await slot_message.edit(view=make_slot_card(display_reels))
                    except Exception:
                        log.exception("slots failed")

                if multiplier > 1:
                    profit = bet_amount * (multiplier - 1)
                    payout = bet_amount + profit
                    await self.bot.economydb.add_wallet(ctx.author.id, payout)
                    title = f"Slot Machine - Won {self.format_currency(payout)} Coins"
                    if multiplier == 10:
                        footer_text = f"JACKPOT! You won {self.format_currency(payout)} coins! (10x)"
                    else:
                        footer_text = f"You won {self.format_currency(payout)} coins! ({multiplier}x)"
                    # Log win to BloobChain
                    await self.bot.economydb.log_event(
                        ctx.author.id,
                        "slots",
                        bet_amount=bet_amount,
                        payout_amount=payout,
                        profit=profit,
                        multiplier=float(multiplier),
                        metadata={"reels": [str(s1), str(s2), str(s3)]},
                    )
                elif multiplier == 1:
                    await self.bot.economydb.add_wallet(ctx.author.id, bet_amount)
                    title = "Slot Machine - Broke Even"
                    footer_text = "You broke even. Your bet was returned!"
                    # Log break-even to BloobChain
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
                    title = f"Slot Machine - Lost {self.format_currency(bet_amount)} Coins"
                    footer_text = f"You lost {self.format_currency(bet_amount)} coins!"
                    # Log loss to BloobChain
                    await self.bot.economydb.log_event(
                        ctx.author.id,
                        "slots",
                        bet_amount=bet_amount,
                        payout_amount=0,
                        profit=-bet_amount,
                        multiplier=0.0,
                        metadata={"reels": [str(s1), str(s2), str(s3)]},
                    )

                final_card = make_slot_card(final_reels, title=title, footer_text=footer_text)
                await slot_message.edit(view=final_card)

            except Exception as e:
                print(f"[Gamble] slots command failed: {e}")
                if (
                    "bet_amount" in locals()
                    and bet_amount > 0
                    and "deduct_res" in locals()
                    and deduct_res.get("success")
                    and "multiplier" not in locals()
                ):
                    await self.bot.economydb.add_wallet(ctx.author.id, bet_amount)
                return await embeds.deny(ctx, "An error occurred while **playing slots**")


async def setup(bot: commands.Bot):
    cog = Gamble(bot)
    slash.mount(bot, cog, "bet", {"coinflip": "coinflip", "slots": "slot"})
    await bot.add_cog(cog)
