import asyncio
import logging

import discord
import embeds.embed as embeds
from commands.fun.economy.core import parse_amount
from discord import app_commands
from discord.ext import commands
from utils import slash
from utils.setup import emote, hybrid, resolve_usernames

log = logging.getLogger(__name__)

BLOOBCOINS = "<:bloobcoin:1578347063140286467>"
BLOOBBANK = "<:bloobbank:1578342458327310427>"
BANK_CAPACITY = 100_000


def get_custom_emoji(bot: commands.Bot, name: str, fallback: str) -> str:
    """Find a custom emoji in the bot cache or fall back to string."""
    emoji = discord.utils.get(getattr(bot, "emojis", []), name=name)
    if emoji:
        return str(emoji)
    return fallback


class DepositModal(discord.ui.Modal, title="Deposit "):
    amount = discord.ui.TextInput(
        label="Amount",
        required=True,
    )

    def __init__(self, cog: "Balance", balance_view: "BalanceLayoutView"):
        super().__init__()
        self.cog = cog
        self.balance_view = balance_view

    async def on_submit(self, interaction: discord.Interaction):
        try:
            economy = await self.cog.bot.usersdb.get_gambling_economy(str(interaction.user.id))
            wallet = economy.get("wallet", 0)

            deposit_amount = parse_amount(self.amount.value, wallet)
            if deposit_amount is None or deposit_amount <= 0:
                return await embeds.interaction_respond(
                    interaction, level="warn", description="Please provide a **valid amount**"
                )

            if deposit_amount > wallet:
                return await embeds.interaction_respond(
                    interaction,
                    level="warn",
                    description=f"You only have **{self.cog.format_currency(wallet)}** coins in your wallet!",
                )

            economy = await self.cog.bot.usersdb.get_gambling_economy(str(interaction.user.id))
            bank_capacity = max(int(economy.get("bank_capacity") or BANK_CAPACITY), BANK_CAPACITY)
            result = await self.cog.bot.usersdb.atomic_deposit(str(interaction.user.id), deposit_amount, bank_capacity)

            if not result.get("success"):
                if result.get("error") == "insufficient_wallet":
                    return await embeds.interaction_respond(
                        interaction,
                        level="warn",
                        description=f"You only have **{self.cog.format_currency(wallet)}** coins in your wallet!",
                    )
                elif result.get("error") == "bank_full":
                    return await embeds.interaction_respond(
                        interaction, level="warn", description="Your bank is **full**"
                    )
                else:
                    return await embeds.interaction_respond(
                        interaction,
                        level="deny",
                        description="Failed to **deposit**, please try again later",
                    )

            await embeds.interaction_respond(
                interaction,
                level="success",
                description=f"Deposited **{self.cog.format_currency(result['deposited'])}** coins to your bank!",
            )
            await self.balance_view.refresh(interaction)
        except Exception as e:
            print(f"[Balance] DepositModal error: {e}")
            await embeds.interaction_respond(
                interaction, level="deny", description="Failed to **deposit**, please try again later"
            )


class WithdrawModal(discord.ui.Modal, title="Withdraw "):
    amount = discord.ui.TextInput(
        label="Amount",
        required=True,
    )

    def __init__(self, cog: "Balance", balance_view: "BalanceLayoutView"):
        super().__init__()
        self.cog = cog
        self.balance_view = balance_view

    async def on_submit(self, interaction: discord.Interaction):
        try:
            economy = await self.cog.bot.usersdb.get_gambling_economy(str(interaction.user.id))
            bank = economy.get("bank", 0)

            withdraw_amount = parse_amount(self.amount.value, bank)
            if withdraw_amount is None or withdraw_amount <= 0:
                return await embeds.interaction_respond(
                    interaction, level="warn", description="Please provide a **valid amount**"
                )

            if withdraw_amount > bank:
                return await embeds.interaction_respond(
                    interaction,
                    level="warn",
                    description=f"You only have **{self.cog.format_currency(bank)}** coins in your bank!",
                )

            result = await self.cog.bot.usersdb.atomic_withdraw(str(interaction.user.id), withdraw_amount)

            if not result.get("success"):
                if result.get("error") == "insufficient_bank":
                    return await embeds.interaction_respond(
                        interaction,
                        level="warn",
                        description=f"You only have **{self.cog.format_currency(bank)}** coins in your bank!",
                    )
                else:
                    return await embeds.interaction_respond(
                        interaction,
                        level="deny",
                        description="Failed to **withdraw**, please try again later",
                    )

            await embeds.interaction_respond(
                interaction,
                level="success",
                description=f"Withdrew **{self.cog.format_currency(result['withdrawn'])}** coins from your bank!",
            )
            await self.balance_view.refresh(interaction)
        except Exception as e:
            print(f"[Balance] WithdrawModal error: {e}")
            await embeds.interaction_respond(
                interaction, level="deny", description="Failed to **withdraw**, please try again later"
            )


class TransferModal(discord.ui.Modal, title="Transfer "):
    member = discord.ui.Label(
        text="Member",
        component=discord.ui.UserSelect(
            placeholder="Select a member...",
            min_values=1,
            max_values=1,
            required=True,
        ),
    )
    amount = discord.ui.Label(
        text="Amount",
        component=discord.ui.TextInput(
            placeholder="Enter amount...",
            required=True,
        ),
    )

    def __init__(self, cog: "Balance", balance_view: "BalanceLayoutView"):
        super().__init__()
        self.cog = cog
        self.balance_view = balance_view

    async def on_submit(self, interaction: discord.Interaction):
        try:
            selected_users = (
                getattr(self.member, "values", None)
                or getattr(getattr(self.member, "component", None), "values", None)
                or []
            )
            if not selected_users:
                return await embeds.interaction_respond(
                    interaction, level="warn", description="Please **specify a member** to transfer to"
                )

            target_user = selected_users[0]
            if isinstance(target_user, (int, str)):
                find_res = await self.cog.bot.find.user(interaction.guild or interaction, str(target_user))
                if find_res.found:
                    target_user = find_res.result
                else:
                    target_user = self.cog.bot.get_user(int(target_user))

            if not target_user:
                return await embeds.interaction_respond(
                    interaction, level="warn", description="Selected member **could not be found**"
                )

            if target_user.id == interaction.user.id:
                return await embeds.interaction_respond(
                    interaction, level="warn", description="You **cannot transfer** coins to yourself"
                )

            if getattr(target_user, "bot", False):
                return await embeds.interaction_respond(
                    interaction, level="warn", description="You **cannot transfer** coins to bots"
                )

            economy = await self.cog.bot.usersdb.get_gambling_economy(str(interaction.user.id))
            wallet = economy.get("wallet", 0)

            amount_val = getattr(self.amount, "value", None)
            if amount_val is None:
                amount_val = getattr(getattr(self.amount, "component", None), "value", None)

            transfer_amount = parse_amount(amount_val, wallet)
            if transfer_amount is None or transfer_amount <= 0:
                return await embeds.interaction_respond(
                    interaction, level="warn", description="Please provide a **valid amount**"
                )

            if transfer_amount > wallet:
                return await embeds.interaction_respond(
                    interaction,
                    level="warn",
                    description=f"You only have **{self.cog.format_currency(wallet)}** coins in your **wallet**",
                )

            result = await self.cog.bot.usersdb.atomic_transfer(
                str(interaction.user.id), str(target_user.id), transfer_amount
            )

            if not result.get("success"):
                if result.get("error") == "insufficient_wallet":
                    return await embeds.interaction_respond(
                        interaction,
                        level="warn",
                        description=f"You only have **{self.cog.format_currency(wallet)}** coins in your **wallet**",
                    )
                else:
                    return await embeds.interaction_respond(
                        interaction,
                        level="deny",
                        description="Failed to **transfer**, please try again later",
                    )

            # Log to BloobChain for both sender and receiver
            transferred = result.get("transferred", transfer_amount)
            await self.cog.bot.economydb.log_event(
                interaction.user.id,
                "transfer_out",
                bet_amount=0,
                payout_amount=0,
                profit=-transferred,
                multiplier=1.0,
                metadata={"to_user": str(target_user.id), "to_name": target_user.name, "amount": transferred},
            )
            await self.cog.bot.economydb.log_event(
                target_user.id,
                "transfer_in",
                bet_amount=0,
                payout_amount=transferred,
                profit=transferred,
                multiplier=1.0,
                metadata={
                    "from_user": str(interaction.user.id),
                    "from_name": interaction.user.name,
                    "amount": transferred,
                },
            )

            await embeds.interaction_respond(
                interaction,
                level="success",
                description=f"Transferred **{self.cog.format_currency(result['transferred'])}** coins to **{target_user.name}**!",
            )
            await self.balance_view.refresh(interaction)
        except Exception as e:
            print(f"[Balance] TransferModal error: {e}")
            await embeds.interaction_respond(
                interaction, level="deny", description="Failed to **transfer**, please try again later"
            )


class BalanceLayoutView(discord.ui.LayoutView):
    def __init__(
        self,
        cog: "Balance",
        guild: discord.Guild | None,
        target_user: discord.User | discord.Member,
        rank_str: str,
        wallet: int,
        bank: int,
        bank_capacity: int,
        coin_emoji: str,
        bank_emoji: str,
        timeout: float = 180.0,
    ):
        super().__init__(timeout=timeout)
        self.cog = cog
        self.guild = guild
        self.target_user = target_user
        self.coin_emoji = coin_emoji
        self.bank_emoji = bank_emoji
        self.message: discord.Message | None = None

        # Gray secondary buttons without emojis
        self.withdraw_btn = discord.ui.Button(
            label="withdraw",
            style=discord.ButtonStyle.secondary,
        )
        self.deposit_btn = discord.ui.Button(
            label="deposit",
            style=discord.ButtonStyle.secondary,
        )
        self.transfer_btn = discord.ui.Button(
            label="transfer",
            style=discord.ButtonStyle.secondary,
        )

        self.withdraw_btn.callback = self.on_withdraw
        self.deposit_btn.callback = self.on_deposit
        self.transfer_btn.callback = self.on_transfer

        self.row = discord.ui.ActionRow(self.withdraw_btn, self.deposit_btn, self.transfer_btn)
        self.rebuild(rank_str, wallet, bank, bank_capacity)

    def rebuild(self, rank_str: str, wallet: int, bank: int, bank_capacity: int):
        self.clear_items()
        container = discord.ui.Container(accent_colour=None)

        # Section with rank accessory button
        rank_btn = discord.ui.Button(
            label=rank_str,
            url="https://bloob.lol/",
            style=discord.ButtonStyle.link,
        )
        section = discord.ui.Section(accessory=rank_btn)
        section.add_item(discord.ui.TextDisplay(f"### {self.target_user.name}'s balance"))
        container.add_item(section)

        # Balances text
        bal_text = (
            f"{self.coin_emoji} Balance **{wallet:,}**\n{self.bank_emoji} Balance **{bank:,}** / **{bank_capacity:,}**"
        )
        container.add_item(discord.ui.TextDisplay(bal_text))

        # Separator
        container.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))

        # Action row with buttons
        container.add_item(self.row)

        self.add_item(container)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.target_user.id:
            await embeds.interaction_respond(
                interaction,
                level="warn",
                description="You can only manage your own balance",
            )
            return False
        return True

    async def on_withdraw(self, interaction: discord.Interaction):
        await interaction.response.send_modal(WithdrawModal(self.cog, self))

    async def on_deposit(self, interaction: discord.Interaction):
        await interaction.response.send_modal(DepositModal(self.cog, self))

    async def on_transfer(self, interaction: discord.Interaction):
        await interaction.response.send_modal(TransferModal(self.cog, self))

    async def refresh(self, interaction: discord.Interaction):
        try:
            economy = await self.cog.bot.usersdb.get_gambling_economy(str(self.target_user.id))
            wallet = economy.get("wallet", 0)
            bank = economy.get("bank", 0)
            bank_capacity = max(int(economy.get("bank_capacity") or BANK_CAPACITY), BANK_CAPACITY)

            rank = await self.cog.get_user_server_rank(self.guild, self.target_user.id)
            rank_str = f"# {rank:,}" if rank is not None else "# -"

            self.rebuild(rank_str, wallet, bank, bank_capacity)

            msg = interaction.message or self.message
            if msg:
                await msg.edit(view=self)
        except Exception as e:
            print(f"[BalanceLayoutView] refresh error: {e}")

    async def on_timeout(self):
        try:
            self.withdraw_btn.disabled = True
            self.deposit_btn.disabled = True
            self.transfer_btn.disabled = True
            if self.message:
                await self.message.edit(view=self)
        except Exception:
            log.exception("on_timeout failed")


def text_card(text: str) -> discord.ui.LayoutView:
    """A colourless one-text card."""
    view = discord.ui.LayoutView()
    view.add_item(discord.ui.Container(discord.ui.TextDisplay(text)))
    return view


class TransferConfirmView(discord.ui.LayoutView):
    """Interactive confirmation card for transfers: the question and its buttons in one container."""

    def __init__(
        self,
        author: discord.User | discord.Member,
        target: discord.User | discord.Member,
        amount: int,
        text: str,
        timeout: float = 30.0,
    ):
        super().__init__(timeout=timeout)
        self.author = author
        self.target = target
        self.amount = amount
        self.value: bool | None = None
        self.message: discord.Message | None = None
        self.confirm = discord.ui.Button(label="Confirm Transfer", style=discord.ButtonStyle.success)
        self.cancel = discord.ui.Button(label="Cancel", style=discord.ButtonStyle.secondary)
        self.confirm.callback = self.confirm_button
        self.cancel.callback = self.cancel_button
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(text),
                discord.ui.Separator(),
                discord.ui.ActionRow(self.confirm, self.cancel),
            )
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author.id:
            await embeds.interaction_respond(
                interaction, level="warn", description="This transfer confirmation is not for you!"
            )
            return False
        return True

    async def confirm_button(self, interaction: discord.Interaction):
        self.value = True
        self.confirm.disabled = self.cancel.disabled = True
        self.stop()
        await interaction.response.defer()

    async def cancel_button(self, interaction: discord.Interaction):
        self.value = False
        self.confirm.disabled = self.cancel.disabled = True
        self.stop()
        await interaction.response.defer()

    async def on_timeout(self):
        self.confirm.disabled = self.cancel.disabled = True
        if self.message:
            try:
                await self.message.edit(
                    view=text_card(f"{emote.warn} Transfer confirmation **timed out**. No coins were transferred.")
                )
            except Exception:
                log.exception("on_timeout failed")


class Balance(commands.Cog):
    """Balance and wallet management commands"""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self) -> None:
        if self.bot.pg:
            try:
                pool = getattr(self.bot.pg, "pool", None) or self.bot.pg
                await pool.execute(
                    "UPDATE user_gambling_economy SET bank_capacity = 100000 WHERE bank_capacity IS NULL"
                )
            except Exception as e:
                print(f"[Balance] Failed to ensure bank capacity baseline: {e}")

    def format_currency(self, amount: int) -> str:
        """Format currency with commas"""
        return f"{int(amount):,}"

    async def get_user_server_rank(self, guild: discord.Guild | None, user_id: int) -> int | None:
        """Fetch user's rank within the server based on total wealth."""
        if not guild:
            return None
        try:
            if not guild.chunked:
                try:
                    await asyncio.wait_for(guild.chunk(), timeout=1.5)
                except Exception:
                    log.exception("get_user_server_rank failed")
            member_ids = {m.id for m in guild.members if not m.bot}
            if user_id not in member_ids:
                member_ids.add(user_id)
            return await self.bot.economydb.get_rank(user_id, user_ids=member_ids)
        except Exception as e:
            print(f"[Balance] Error fetching server rank: {e}")
            return None

    @hybrid.command(
        name="balance",
        aliases=["bal", "wallet", "cash"],
        description="Check your or someone else's balance",
        syntax="{prefix}balance (user)",
        example="{prefix}balance bob",
        bot="none",
    )
    @app_commands.describe(user="Whose balance to check (defaults to you)")
    async def balance(self, ctx: commands.Context, user: discord.User = None):
        """Check balance command"""
        try:
            if user:
                result = await self.bot.find.user(ctx, user)
                if not result.found:
                    return await embeds.warn(ctx, result.error)
                target = result.result
            else:
                target = ctx.author

            print(f"[BALANCE] User {ctx.author.id} checking balance for {target.id}")

            economy = await self.bot.usersdb.get_gambling_economy(str(target.id))
            wallet = economy.get("wallet", 0)
            bank = economy.get("bank", 0)
            bank_capacity = max(int(economy.get("bank_capacity") or BANK_CAPACITY), BANK_CAPACITY)

            print(f"[BALANCE] Retrieved economy for {target.id}: wallet={wallet}, bank={bank}, cap={bank_capacity}")

            rank = await self.get_user_server_rank(ctx.guild, target.id)
            rank_str = f"# {rank:,}" if rank is not None else "# -"

            coin_emoji = get_custom_emoji(self.bot, "bloobcoins", BLOOBCOINS)
            bank_emoji = get_custom_emoji(self.bot, "bloobbank", BLOOBBANK)

            view = BalanceLayoutView(
                cog=self,
                guild=ctx.guild,
                target_user=target,
                rank_str=rank_str,
                wallet=wallet,
                bank=bank,
                bank_capacity=bank_capacity,
                coin_emoji=coin_emoji,
                bank_emoji=bank_emoji,
            )

            msg = await ctx.send(view=view)
            view.message = msg

        except Exception as e:
            print(f"[Balance] balance command failed: {e}")
            return await embeds.deny(
                ctx,
                "We **can not** connect to your wallet currently, please try later",
            )

    @hybrid.command(
        name="deposit",
        aliases=["dep"],
        description="Deposit coins from wallet to bank",
        syntax="{prefix}deposit (amount)",
        example="{prefix}deposit 1000",
        bot="none",
    )
    @app_commands.describe(amount="How many coins to deposit, or 'all' / 'half'")
    async def deposit(self, ctx: commands.Context, amount: str = None):
        """Deposit coins to bank"""
        try:
            if not amount:
                return await embeds.warn(ctx, "Please **specify an amount** to deposit")

            # Get gambling economy data
            economy = await self.bot.usersdb.get_gambling_economy(str(ctx.author.id))
            wallet = economy.get("wallet", 0)

            deposit_amount = parse_amount(amount, wallet)
            if deposit_amount is None or deposit_amount <= 0:
                return await embeds.deny(ctx, "Please provide a **valid amount**")

            if deposit_amount > wallet:
                return await embeds.deny(ctx, f"You only have **{self.format_currency(wallet)}** coins in your wallet!")

            bank_capacity = max(int(economy.get("bank_capacity") or BANK_CAPACITY), BANK_CAPACITY)

            print(
                f"[DEPOSIT] User {ctx.author.id} depositing {deposit_amount} coins (wallet: {wallet}, bank_capacity: {bank_capacity})"
            )

            # Use atomic deposit operation to prevent race conditions
            result = await self.bot.usersdb.atomic_deposit(str(ctx.author.id), deposit_amount, bank_capacity)

            print(
                f"[DEPOSIT] Result for {ctx.author.id}: success={result['success']}, deposited={result.get('deposited', 0)}"
            )

            if not result["success"]:
                if result.get("error") == "insufficient_wallet":
                    return await embeds.deny(
                        ctx, f"You only have **{self.format_currency(wallet)}** coins in your wallet!"
                    )
                elif result.get("error") == "bank_full":
                    return await embeds.deny(ctx, "Your bank is **full**")
                else:
                    return await embeds.deny(ctx, "Failed to **deposit**, please try again later")

            return await embeds.success(
                ctx, f"Deposited **{self.format_currency(result['deposited'])}** coins to your bank!"
            )

        except Exception as e:
            print(f"[Balance] deposit command failed: {e}")
            return await embeds.deny(ctx, "Failed to **deposit**, please try again later")

    @hybrid.command(
        name="withdraw",
        aliases=["with"],
        description="Withdraw coins from bank to wallet",
        syntax="{prefix}withdraw (amount)",
        example="{prefix}withdraw 1000",
        bot="none",
    )
    @app_commands.describe(amount="How many coins to withdraw, or 'all' / 'half'")
    async def withdraw(self, ctx: commands.Context, amount: str = None):
        """Withdraw coins from bank"""
        try:
            if not amount:
                return await embeds.warn(ctx, "Please **specify an amount** to withdraw")

            # Get gambling economy data
            economy = await self.bot.usersdb.get_gambling_economy(str(ctx.author.id))
            bank = economy.get("bank", 0)

            withdraw_amount = parse_amount(amount, bank)
            if withdraw_amount is None or withdraw_amount <= 0:
                return await embeds.deny(ctx, "Please provide a **valid amount**")

            if withdraw_amount > bank:
                return await embeds.deny(ctx, f"You only have **{self.format_currency(bank)}** coins in your bank!")

            print(f"[WITHDRAW] User {ctx.author.id} withdrawing {withdraw_amount} coins (bank: {bank})")

            # Use atomic withdraw operation to prevent race conditions
            result = await self.bot.usersdb.atomic_withdraw(str(ctx.author.id), withdraw_amount)

            print(
                f"[WITHDRAW] Result for {ctx.author.id}: success={result['success']}, withdrawn={result.get('withdrawn', 0)}"
            )

            if not result["success"]:
                if result.get("error") == "insufficient_bank":
                    return await embeds.deny(ctx, f"You only have **{self.format_currency(bank)}** coins in your bank!")
                else:
                    return await embeds.deny(ctx, "Failed to **withdraw**, please try again later")

            return await embeds.success(
                ctx, f"Withdrew **{self.format_currency(result['withdrawn'])}** coins from your bank!"
            )

        except Exception as e:
            print(f"[Balance] withdraw command failed: {e}")
            return await embeds.deny(ctx, "Failed to **withdraw**, please try again later")

    @hybrid.command(
        name="transfer",
        aliases=["give", "pay", "send"],
        description="Transfer coins from your wallet to another user",
        syntax="{prefix}transfer (user) (amount)",
        example="{prefix}transfer bob 1000",
        bot="none",
    )
    @app_commands.describe(user="Who receives the coins", amount="How many coins to send, or 'all' / 'half'")
    async def transfer(self, ctx: commands.Context, user: discord.User, amount: str):
        """Transfer coins to another user with interactive confirmation."""
        try:
            if not user or not amount:
                return await embeds.warn(ctx, "Please **specify a user and amount** to transfer")

            result = await self.bot.find.user(ctx, user)
            if not result.found:
                return await embeds.warn(ctx, result.error)

            target = result.result

            # Can't transfer to yourself
            if target.id == ctx.author.id:
                return await embeds.warn(ctx, "You **cannot transfer** coins to yourself")

            # Can't transfer to bots
            if target.bot:
                return await embeds.warn(ctx, "You **cannot transfer** coins to bots")

            # Get sender's gambling economy
            sender_economy = await self.bot.usersdb.get_gambling_economy(str(ctx.author.id))
            sender_wallet = sender_economy.get("wallet", 0)

            transfer_amount = parse_amount(amount, sender_wallet)
            if transfer_amount is None or transfer_amount <= 0:
                return await embeds.deny(ctx, "Please provide a **valid amount**")

            if transfer_amount > sender_wallet:
                return await embeds.deny(
                    ctx, f"You only have **{self.format_currency(sender_wallet)}** coins in your **wallet**"
                )

            # Prompt confirmation before transferring
            confirm_desc = (
                f"{emote.warn} Are you sure you want to transfer "
                f"**{self.format_currency(transfer_amount)}** coins to **{target.mention}**?\n"
                f"-# Wallet balance after: **{self.format_currency(sender_wallet - transfer_amount)}** coins"
            )
            view = TransferConfirmView(ctx.author, target, transfer_amount, confirm_desc, timeout=30.0)
            msg = await ctx.send(view=view, allowed_mentions=discord.AllowedMentions.none())
            view.message = msg

            await view.wait()

            if view.value is not True:
                if view.value is False:
                    cancel_card = text_card(
                        f"{emote.deny} Transfer of **{self.format_currency(transfer_amount)}** coins to **{target.name}** was **cancelled**."
                    )
                    try:
                        await msg.edit(view=cancel_card)
                    except Exception:
                        log.exception("transfer failed")
                return

            # Re-check sender wallet to prevent race condition during the 30s confirmation window
            latest_econ = await self.bot.usersdb.get_gambling_economy(str(ctx.author.id))
            current_wallet = latest_econ.get("wallet", 0)
            if current_wallet < transfer_amount:
                err_card = text_card(
                    f"{emote.deny} Transfer failed! You only have **{self.format_currency(current_wallet)}** coins in your wallet now."
                )
                return await msg.edit(view=err_card)

            print(
                f"[TRANSFER] User {ctx.author.id} transferring {transfer_amount} coins to {target.id} (sender_wallet: {current_wallet})"
            )

            # Use atomic transfer operation to prevent race conditions
            result = await self.bot.usersdb.atomic_transfer(str(ctx.author.id), str(target.id), transfer_amount)

            print(f"[TRANSFER] Result: success={result['success']}, transferred={result.get('transferred', 0)}")

            if not result["success"]:
                if result.get("error") == "insufficient_wallet":
                    err_card = text_card(
                        f"{emote.deny} You only have **{self.format_currency(current_wallet)}** coins in your **wallet**."
                    )
                    return await msg.edit(view=err_card)
                else:
                    err_card = text_card(f"{emote.deny} Failed to **transfer**, please try again later.")
                    return await msg.edit(view=err_card)

            # Log to BloobChain for both sender and receiver
            transferred = result.get("transferred", transfer_amount)
            await self.bot.economydb.log_event(
                ctx.author.id,
                "transfer_out",
                bet_amount=0,
                payout_amount=0,
                profit=-transferred,
                multiplier=1.0,
                metadata={"to_user": str(target.id), "to_name": target.name, "amount": transferred},
            )
            await self.bot.economydb.log_event(
                target.id,
                "transfer_in",
                bet_amount=0,
                payout_amount=transferred,
                profit=transferred,
                multiplier=1.0,
                metadata={"from_user": str(ctx.author.id), "from_name": ctx.author.name, "amount": transferred},
            )

            success_card = text_card(
                f"{emote.approve} Transferred **{self.format_currency(result['transferred'])}** coins to **{target.name}**!"
            )
            return await msg.edit(view=success_card)

        except Exception as e:
            print(f"[Balance] transfer command failed: {e}")
            return await embeds.deny(ctx, "Failed to **transfer**, please try again later")

    @hybrid.command(
        name="leaderboard",
        aliases=["lb", "baltop", "rich"],
        description="View the richest users in this server or globally",
        syntax="{prefix}leaderboard (scope)",
        example="{prefix}leaderboard global",
        bot="none",
    )
    @app_commands.describe(scope="This server or everyone")
    @app_commands.choices(
        scope=[
            app_commands.Choice(name="This server", value="server"),
            app_commands.Choice(name="Global", value="global"),
        ]
    )
    async def leaderboard(self, ctx: commands.Context, scope: str = None):
        """Display economy leaderboard for the server or globally."""
        try:
            is_global = False
            if scope:
                if scope.lower() in ("global", "g", "-g", "--global", "all", "world"):
                    is_global = True
                elif scope.lower() in ("server", "guild", "local", "here", "s"):
                    is_global = False
                else:
                    return await embeds.warn(
                        ctx,
                        f"Unknown scope **{scope}**. Use `/economy leaderboard` for this server or `/economy leaderboard scope:Global` for global.",
                    )
            elif not ctx.guild:
                is_global = True

            if is_global:
                rows = await self.bot.economydb.get_leaderboard(limit=100)
                if not rows:
                    return await embeds.warn(ctx, "No one has earned any **coins** yet!")

                user_ids = [int(r["user_id"]) for r in rows]
                names_map = await resolve_usernames(self.bot, user_ids, guild=ctx.guild)

                def format_entry(index: int, item: dict) -> str:
                    uid = item["user_id"]
                    total = item["total"]
                    name = names_map.get(uid, f"User {uid}")
                    return (
                        f"`{index}` **{discord.utils.escape_markdown(name)}** has "
                        f"**{self.format_currency(total)}** coins"
                    )

                position = next(
                    (idx for idx, r in enumerate(rows, 1) if r["user_id"] == ctx.author.id),
                    None,
                )
                if position is None:
                    position = await self.bot.economydb.get_rank(ctx.author.id)

                footer_text = f"Your global position: #{position}" if position else None
                title = "Global economy leaderboard"
            else:
                if not ctx.guild.chunked:
                    try:
                        await asyncio.wait_for(ctx.guild.chunk(), timeout=1.5)
                    except Exception:
                        log.exception("leaderboard failed")

                member_ids = {m.id for m in ctx.guild.members if not m.bot}
                rows = await self.bot.economydb.get_leaderboard(
                    limit=100, user_ids=member_ids if member_ids else None, guild_id=ctx.guild.id
                )
                # Ensure users who left the server are strictly excluded
                rows = [r for r in rows if ctx.guild.get_member(r["user_id"]) is not None]

                if not rows:
                    return await embeds.warn(ctx, "No members in this server have earned any **coins** yet!")

                def format_entry(index: int, item: dict) -> str:
                    uid = item["user_id"]
                    total = item["total"]
                    member = ctx.guild.get_member(uid)
                    if member:
                        name = member.name
                    else:
                        u = self.bot.get_user(uid)
                        name = u.name if u else f"User {uid}"
                    return (
                        f"`{index}` **{discord.utils.escape_markdown(name)}** has "
                        f"**{self.format_currency(total)}** coins"
                    )

                position = next(
                    (idx for idx, r in enumerate(rows, 1) if r["user_id"] == ctx.author.id),
                    None,
                )
                if position is None and member_ids and ctx.author.id in member_ids:
                    position = await self.bot.economydb.get_rank(ctx.author.id, user_ids=member_ids)

                footer_text = f"Your position: #{position}" if position else None
                title = "Economy leaderboard"

            return await embeds.leaderboard(
                ctx=ctx,
                items=rows,
                title=title,
                formatter=format_entry,
                empty_message="No one has earned any **coins** yet!",
                per_page=10,
                entry_noun=("member", "members"),
                footer_text=footer_text,
            )

        except Exception as e:
            print(f"[Balance] leaderboard command failed: {e}")
            return await embeds.deny(ctx, "Failed to **retrieve leaderboard**, please try again later")


async def setup(bot: commands.Bot):
    cog = Balance(bot)
    slash.mount(bot, cog, "economy", {"deposit": None, "withdraw": None, "transfer": None, "leaderboard": None})
    await bot.add_cog(cog)
