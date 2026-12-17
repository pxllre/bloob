import io
import re

import aiohttp
import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from utils.setup import hybrid


class Steal(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.emoji_pattern = re.compile(r"<(a?):(\w+):(\d+)>")
        self.url_pattern = re.compile(
            r"https?://(?:cdn|media)\.discordapp\.(?:com|net)/emojis/(\d+)\.(png|gif|webp|avif)(\?[^\s>)\]]*)?"
        )
        self.link_pattern = re.compile(
            r"https?://(?:ptb\.|canary\.)?discord(?:app)?\.com/channels/(\d+|@me)/(\d+)/(\d+)"
        )

        self.steal_context_menu = app_commands.ContextMenu(
            name="Steal",
            callback=self.steal_context_callback,
        )
        self.steal_context_menu.allowed_installs = app_commands.AppInstallationType(guild=True, user=False)
        self.steal_context_menu.allowed_contexts = app_commands.AppCommandContext(
            guild=True, dm_channel=False, private_channel=False
        )
        self.bot.tree.add_command(self.steal_context_menu)

    async def cog_unload(self):
        self.bot.tree.remove_command(self.steal_context_menu.name, type=self.steal_context_menu.type)

    def parse_emojis(self, text: str) -> list[tuple[bool, str, str]]:
        """Parse emojis from text. Returns list of (animated, name, id)"""
        if not text:
            return []
        matches = self.emoji_pattern.findall(text)
        return [(bool(m[0]), m[1], m[2]) for m in matches]

    def parse_emoji_urls(self, text: str) -> list[tuple[bool, str, str]]:
        """Parse emoji URLs from text. Returns list of (animated, name, id)"""
        if not text:
            return []
        matches = self.url_pattern.findall(text)
        return [(m[1] == "gif" or "animated=true" in m[2], f"emoji_{m[0]}", m[0]) for m in matches]

    def walk(self, node, found: list[tuple[bool, str, str]]) -> None:
        """Collect emojis from any payload: every string (emoji tags and emoji CDN links)
        and every `emoji` object (buttons, select options) at any depth."""
        if isinstance(node, str):
            found.extend(self.parse_emojis(node))
            found.extend(self.parse_emoji_urls(node))
        elif isinstance(node, dict):
            emoji = node.get("emoji")
            if isinstance(emoji, dict) and emoji.get("id"):
                found.append(
                    (bool(emoji.get("animated")), emoji.get("name") or f"emoji_{emoji['id']}", str(emoji["id"]))
                )
            for value in node.values():
                self.walk(value, found)
        elif isinstance(node, (list, tuple)):
            for value in node:
                self.walk(value, found)

    def extract_from_embed(self, embed: discord.Embed) -> list[tuple[bool, str, str]]:
        """Extract emojis from every text and image URL in an embed."""
        found = []
        self.walk(embed.to_dict(), found)
        return found

    def extract_from_components(self, components) -> list[tuple[bool, str, str]]:
        """Extract emojis from buttons, select menus and Components V2 layouts
        (container text, sections, thumbnails, galleries)."""
        found = []
        for component in components or []:
            try:
                self.walk(component.to_dict(), found)
            except Exception:
                continue
        return found

    def extract_from_message(self, message: discord.Message) -> list[tuple[bool, str, str]]:
        """Extract deduplicated custom emojis from a message's text, embeds, components and reactions."""
        parsed = self.parse_emojis(message.content)
        parsed.extend(self.parse_emoji_urls(message.content))

        for embed in message.embeds:
            parsed.extend(self.extract_from_embed(embed))

        parsed.extend(self.extract_from_components(message.components))

        for reaction in message.reactions:
            if isinstance(reaction.emoji, (discord.PartialEmoji, discord.Emoji)) and reaction.emoji.id:
                parsed.append((reaction.emoji.animated, reaction.emoji.name, str(reaction.emoji.id)))

        return self.dedupe(parsed)

    @staticmethod
    def dedupe(parsed: list[tuple[bool, str, str]]) -> list[tuple[bool, str, str]]:
        seen = set()
        unique = []
        for item in parsed:
            if item[2] not in seen:
                seen.add(item[2])
                unique.append(item)
        return unique

    async def fetch_source(self, ctx: commands.Context, text: str | None) -> discord.Message | None:
        """The message to steal from: a message link, a bare message ID, or the replied-to message."""
        text = (text or "").strip()
        link = self.link_pattern.search(text)
        try:
            if link:
                channel = self.bot.get_channel(int(link.group(2))) or await self.bot.fetch_channel(int(link.group(2)))
                return await channel.fetch_message(int(link.group(3)))
            if text.isdigit() and 17 <= len(text) <= 20:
                return await ctx.channel.fetch_message(int(text))
            if not text and ctx.message.reference and ctx.message.reference.message_id:
                return await ctx.channel.fetch_message(ctx.message.reference.message_id)
        except (discord.HTTPException, AttributeError):
            return None
        return None

    async def download_asset(self, url: str) -> bytes | None:
        """Download an asset from URL"""
        async with aiohttp.ClientSession() as session:
            async with session.get(url) as resp:
                if resp.status == 200:
                    return await resp.read()
        return None

    async def steal_emoji(self, guild: discord.Guild, animated: bool, name: str, emoji_id: str) -> tuple[bool, str]:
        """Steal a single emoji. Returns (success, message)"""
        ext = "gif" if animated else "png"
        url = f"https://cdn.discordapp.com/emojis/{emoji_id}.{ext}?size=128"

        data = await self.download_asset(url)
        if not data:
            return False, f"Failed to download **{name}**"

        try:
            emoji = await guild.create_custom_emoji(name=name, image=data)
            return True, f"Added {emoji} **{name}**"
        except discord.HTTPException as e:
            print(f"[Steal] Failed to add emoji {name}: {e}")
            if "maximum" in str(e).lower():
                return False, "Server has reached the **emoji limit**"
            return False, f"Failed to add **{name}**"

    async def steal_sticker(self, guild: discord.Guild, sticker: discord.StickerItem) -> tuple[bool, str]:
        """Steal a single sticker. Returns (success, message)"""
        try:
            fetched = await sticker.fetch()
        except Exception:
            return False, f"Failed to fetch sticker **{sticker.name}**"

        data = await self.download_asset(fetched.url)
        if not data:
            return False, f"Failed to download sticker **{sticker.name}**"

        try:
            file = discord.File(fp=io.BytesIO(data), filename=f"{sticker.name}.png")
            created = await guild.create_sticker(
                name=sticker.name,
                description=fetched.description or "Stolen sticker",
                emoji="😀",
                file=file,
            )
            return True, f"Added sticker **{created.name}**"
        except discord.HTTPException as e:
            print(f"[Steal] Failed to add sticker {sticker.name}: {e}")
            if "maximum" in str(e).lower():
                return False, "Server has reached the **sticker limit**"
            return False, f"Failed to add sticker **{sticker.name}**"

    @staticmethod
    def _summarize_results(results: list[str]) -> tuple[str, str]:
        """Return (level, summary_text) for stolen item results."""
        success_count = sum(1 for r in results if "Added" in r)
        fail_count = sum(1 for r in results if "Failed" in r or "reached" in r)

        if fail_count > 0 and success_count > 0:
            return "success", f"Successfully added **{success_count}** and failed **{fail_count}** emotes"
        if fail_count > 0:
            return "warn", f"Failed to add **{fail_count}** emote{'s' if fail_count != 1 else ''}"
        return "success", f"Successfully added **{success_count}** emote{'s' if success_count != 1 else ''}"

    async def steal_context_callback(self, interaction: discord.Interaction, message: discord.Message):
        """Steal emojis or stickers from a message via right-click Apps > Steal."""
        if not interaction.guild:
            return await embeds.interaction_respond(
                interaction,
                "This command can only be used in a **server**",
                level="warn",
            )

        # Check user permissions (including fake permissions / fake owner if available)
        has_user_perm = False
        if isinstance(interaction.user, discord.Member):
            if (
                interaction.user.guild_permissions.manage_expressions
                or interaction.user.guild_permissions.administrator
            ):
                has_user_perm = True
            elif hasattr(self.bot.perms, "resolve"):
                try:
                    # resolve() returns (allowed, reason); the tuple itself is always truthy
                    has_user_perm, _ = await self.bot.perms.resolve(
                        interaction.guild, interaction.user, "manage_expressions"
                    )
                except Exception:
                    has_user_perm = False

        if not has_user_perm:
            return await embeds.interaction_respond(
                interaction,
                "You need the **Manage Expressions** permission to steal emotes",
                level="warn",
            )

        if not interaction.guild.me.guild_permissions.manage_expressions:
            return await embeds.interaction_respond(
                interaction,
                "I need the **Manage Expressions** permission to add emotes",
                level="warn",
            )

        parsed = self.extract_from_message(message)
        if not parsed and not message.stickers:
            return await embeds.interaction_respond(
                interaction,
                "No **emojis** or **stickers** found in that message",
                level="warn",
            )

        await interaction.response.defer()

        results = await self.steal_all(interaction.guild, parsed, message.stickers)
        level, summary = self._summarize_results(results)
        await embeds.interaction_respond(interaction, summary, level=level, ephemeral=False)

    async def steal_all(self, guild: discord.Guild, parsed, stickers=()) -> list[str]:
        results = []
        for animated, name, emoji_id in parsed:
            _, msg = await self.steal_emoji(guild, animated, name, emoji_id)
            results.append(msg)
        for sticker in stickers:
            _, msg = await self.steal_sticker(guild, sticker)
            results.append(msg)
        return results

    @hybrid.command(
        name="steal",
        description="Steal custom emojis and add them to this server",
        syntax="/steal (emojis or message link)",
        example="/steal :emoji1: :emoji2:",
        permission="manage_expressions",
        bot="manage_expressions,read_message_history",
    )
    @commands.guild_only()
    @app_commands.describe(
        emojis="Custom emojis, emoji URLs, or a message link/ID to take every emoji from (embeds included)"
    )
    @commands.cooldown(1, 10, commands.BucketType.user)
    async def steal(self, ctx: commands.Context, *, emojis: str = None):
        # Emojis typed straight into the command win; otherwise a message link, a
        # message ID or a reply supplies them, including its embeds and V2 layout.
        parsed = self.dedupe(self.parse_emojis(emojis or "") + self.parse_emoji_urls(emojis or ""))
        stickers = []
        if not parsed:
            source = await self.fetch_source(ctx, emojis)
            if source:
                parsed = self.extract_from_message(source)
                stickers = list(source.stickers)
            elif not emojis and not ctx.message.reference:
                return await ctx.invoke(self.bot.get_command("help"), command="steal")

        if not parsed and not stickers:
            return await embeds.warn(ctx, "No **emojis** or **stickers** found")

        if ctx.interaction and not ctx.interaction.response.is_done():
            await ctx.defer()

        results = await self.steal_all(ctx.guild, parsed, stickers)
        level, summary = self._summarize_results(results)
        if level == "warn":
            return await embeds.warn(ctx, summary)
        return await embeds.success(ctx, summary)


async def setup(bot: commands.Bot):
    await bot.add_cog(Steal(bot))
