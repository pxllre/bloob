import logging
from datetime import datetime

import aiohttp
import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from utils import slash
from utils.setup import hybrid

log = logging.getLogger(__name__)


class Crypto(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.api_url = "https://api.blockcypher.com/v1"

        # Supported blockchains
        self.chains = {
            "btc": {"name": "Bitcoin", "symbol": "BTC", "chain": "btc", "network": "main"},
            "bitcoin": {"name": "Bitcoin", "symbol": "BTC", "chain": "btc", "network": "main"},
            "ltc": {"name": "Litecoin", "symbol": "LTC", "chain": "ltc", "network": "main"},
            "litecoin": {"name": "Litecoin", "symbol": "LTC", "chain": "ltc", "network": "main"},
            "eth": {"name": "Ethereum", "symbol": "ETH", "chain": "eth", "network": "main"},
            "ethereum": {"name": "Ethereum", "symbol": "ETH", "chain": "eth", "network": "main"},
        }

    async def fetch_transaction(self, chain: str, network: str, tx_hash: str) -> dict:
        """Fetch transaction data from BlockCypher API"""
        url = f"{self.api_url}/{chain}/{network}/txs/{tx_hash}"

        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

        async with aiohttp.ClientSession() as session:
            async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                if resp.status == 404:
                    raise ValueError(f"Transaction **{tx_hash[:16]}...** not found on the blockchain")
                elif resp.status == 429:
                    raise ValueError("API rate limit exceeded. Please try again later")
                elif resp.status != 200:
                    raise Exception("BlockCypher API error")

                return await resp.json()

    def get_explorer_url(self, chain: str, tx_hash: str = None, address: str = None) -> str:
        """Get blockchain explorer URL"""
        if chain == "btc":
            if address:
                return f"https://www.blockchain.com/btc/address/{address}"
            return f"https://www.blockchain.com/btc/tx/{tx_hash}"
        elif chain == "ltc":
            if address:
                return f"https://blockchair.com/litecoin/address/{address}"
            return f"https://blockchair.com/litecoin/transaction/{tx_hash}"
        elif chain == "eth":
            if address:
                return f"https://etherscan.io/address/{address}"
            return f"https://etherscan.io/tx/{tx_hash}"
        return None

    def get_chain_icon(self, chain: str) -> str:
        """Get chain icon URL"""
        icons = {
            "btc": "https://cryptologos.cc/logos/bitcoin-btc-logo.png",
            "ltc": "https://cryptologos.cc/logos/litecoin-ltc-logo.png",
            "eth": "https://cryptologos.cc/logos/ethereum-eth-logo.png",
        }
        return icons.get(chain, "")

    async def get_crypto_price(self, symbol: str) -> float:
        """Get current crypto price in USD"""
        try:
            url = f"https://api.coingecko.com/api/v3/simple/price?ids={symbol}&vs_currencies=usd"
            async with aiohttp.ClientSession() as session:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=5)) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        return data.get(symbol, {}).get("usd", 0)
        except Exception:
            log.exception("get_crypto_price failed")
        return 0

    async def build_embed(self, ctx, tx_data: dict, chain_info: dict) -> discord.Embed:
        """Build transaction information embed"""
        embed_color = await embeds.getcolor(ctx)
        tx_hash = tx_data.get("hash", "N/A")

        # Get explorer URL
        explorer_url = self.get_explorer_url(chain_info["chain"], tx_hash)

        # Create title without hyperlink
        title = f"{tx_hash[:16]}...{tx_hash[-16:]}"

        embed = discord.Embed(title=title, url=explorer_url, color=embed_color)

        # Set author
        embed.set_author(name=ctx.author.name, icon_url=ctx.author.display_avatar.url)

        # Build description
        description_parts = []

        # Timestamp
        received = tx_data.get("received")
        if received:
            try:
                dt = datetime.fromisoformat(received.replace("Z", "+00:00"))
                unix_timestamp = int(dt.timestamp())
                description_parts.append(f"**Seen**: <t:{unix_timestamp}:R>")
            except Exception:
                log.exception("build_embed failed")

        # Block height
        block_height = tx_data.get("block_height")
        if block_height:
            description_parts.append(f"**Block**: {block_height:,}")

        # Features (check for SegWit, RBF, etc.)
        features = []
        # Check for SegWit (witness data present)
        if any(inp.get("witness") for inp in tx_data.get("inputs", [])):
            features.append("SegWit")
        # Check for RBF (Replace-By-Fee)
        if tx_data.get("preference") == "high":
            features.append("RBF")

        if features:
            description_parts.append(f"**Features**: {', '.join(features)}")

        # Get crypto price for USD conversion
        price_map = {"btc": "bitcoin", "ltc": "litecoin", "eth": "ethereum"}
        crypto_price = await self.get_crypto_price(price_map.get(chain_info["chain"], ""))

        # Inputs & Outputs
        inputs = tx_data.get("inputs", [])
        outputs = tx_data.get("outputs", [])

        # Build input/output line
        input_part = ""
        output_part = ""

        # Get first input
        if inputs:
            inp = inputs[0]
            addresses = inp.get("addresses", [])
            if addresses:
                addr = addresses[0]
                addr_short = f"{addr[:12]}...{addr[-12:]}"
                value = inp.get("output_value", 0)

                # Calculate USD value
                if crypto_price > 0:
                    if chain_info["chain"] == "eth":
                        usd = (value / 1_000_000_000_000_000_000) * crypto_price
                    else:
                        usd = (value / 100_000_000) * crypto_price
                    input_part = f"{addr_short} (${usd:,.2f})"
                else:
                    input_part = addr_short

        # Get first output
        if outputs:
            out = outputs[0]
            addresses = out.get("addresses", [])
            if addresses:
                addr = addresses[0]
                addr_short = f"{addr[:12]}...{addr[-12:]}"
                value = out.get("value", 0)

                # Calculate USD value
                if crypto_price > 0:
                    if chain_info["chain"] == "eth":
                        usd = (value / 1_000_000_000_000_000_000) * crypto_price
                    else:
                        usd = (value / 100_000_000) * crypto_price
                    output_part = f"{addr_short} (${usd:,.2f})"
                else:
                    output_part = addr_short

        # Add single line with input -> output
        if input_part and output_part:
            description_parts.append(f"\n**Inputs & Outputs**\n{input_part} -> {output_part}")

        embed.description = "\n".join(description_parts)

        # Footer with chain icon and confirmations
        confirmations = tx_data.get("confirmations", 0)
        embed.set_footer(
            text=f"{chain_info['symbol']} • {confirmations:,} confirmation{'s' if confirmations != 1 else ''}",
            icon_url=self.get_chain_icon(chain_info["chain"]),
        )

        return embed

    @hybrid.command(
        name="transaction",
        aliases=["tx", "txhash", "cryptotx"],
        description="Get information about a cryptocurrency transaction",
        syntax="{prefix}transaction (transaction_hash)",
        example="{prefix}transaction 660d1ee9434720ab8a567...",
        permission="none",
        bot="none",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @app_commands.describe(tx_hash="Transaction hash to lookup")
    async def transaction(self, ctx: commands.Context, *, tx_hash: str = None):

        if not tx_hash:
            return await ctx.invoke(self.bot.get_command("help"), command="transaction")

        # Validate transaction hash format
        tx_hash = tx_hash.strip()
        if len(tx_hash) < 32:
            return await embeds.warn(ctx, "Invalid transaction hash format")

        async with ctx.typing():
            try:
                # Auto-detect: try each chain
                chains_to_try = ["btc", "eth", "ltc"]

                for chain_key in chains_to_try:
                    chain_info = self.chains[chain_key]
                    try:
                        tx_data = await self.fetch_transaction(chain_info["chain"], chain_info["network"], tx_hash)
                        embed = await self.build_embed(ctx, tx_data, chain_info)
                        return await ctx.send(
                            view=layout_view(*embed_items(embed), accent=embed.color.value if embed.color else None),
                            allowed_mentions=ALLOWED_MENTIONS,
                        )
                    except ValueError:
                        continue
                    except Exception:
                        continue

                # If we get here, none of the chains worked
                return await embeds.warn(
                    ctx, f"Transaction **{tx_hash[:16]}...** not found on any supported blockchain"
                )

            except ValueError as e:
                return await embeds.warn(ctx, str(e))
            except Exception:
                return await embeds.api_error(ctx, "BlockCypher")


async def setup(bot: commands.Bot):
    cog = Crypto(bot)
    slash.mount(bot, cog, "utility", {"transaction": "transaction"})
    await bot.add_cog(cog)
