import asyncio
import logging
import re
import urllib.parse
from io import BytesIO

import aiohttp
import discord
import embeds.embed as embeds
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from embeds.views import ConfirmView
from utils import slash
from utils.setup import hybrid

log = logging.getLogger(__name__)

try:
    import emoji as emoji_lib

    HAS_EMOJI_LIB = True
except ImportError:
    HAS_EMOJI_LIB = False


class Emoji(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.emoji_pattern = re.compile(r"<(a?):(\w+):(\d+)>")

    def parse_emojis(self, text: str) -> list[tuple[bool, str, str]]:
        """Parse custom Discord emojis from text. Returns list of (animated, name, id)"""
        matches = self.emoji_pattern.findall(text)
        return [(bool(m[0]), m[1], m[2]) for m in matches]

    def parse_unicode_emojis(self, text: str) -> list[str]:
        """Parse Unicode emojis from text using the emoji library for reliable detection"""
        if HAS_EMOJI_LIB:
            # Use emoji library for reliable detection of all Unicode emojis
            found = []
            for char_data in emoji_lib.analyze(text):
                if hasattr(char_data, "chars"):
                    found.append(char_data.chars)
            return found

        # Fallback to regex if emoji library not installed
        emoji_pattern = re.compile(
            r"[\U0001F600-\U0001F64F]|"
            r"[\U0001F300-\U0001F5FF]|"
            r"[\U0001F680-\U0001F6FF]|"
            r"[\U0001F1E0-\U0001F1FF]|"
            r"[\U00002600-\U000026FF]|"
            r"[\U00002700-\U000027BF]|"
            r"[\U0001F900-\U0001F9FF]|"
            r"[\U0001FA70-\U0001FAFF]|"
            r"[\U0001FA00-\U0001FA6F]|"
            r"[\U00002702-\U000027B0]|"
            r"[\U0000FE00-\U0000FE0F]|"
            r"[\U0000200D]|"
            r"[\U000020E3]|"
            r"[\U00003297]|"
            r"[\U00003299]|"
            r"[\U0000231A-\U0000231B]|"
            r"[\U000023E9-\U000023F3]|"
            r"[\U000023F8-\U000023FA]|"
            r"[\U000025AA-\U000025AB]|"
            r"[\U000025B6]|"
            r"[\U000025C0]|"
            r"[\U000025FB-\U000025FE]"
        )
        return emoji_pattern.findall(text)

    async def download_file(self, url: str) -> bytes:
        """Download a file from URL and return as bytes"""
        async with aiohttp.ClientSession() as session:
            async with session.get(url) as resp:
                if resp.status == 200:
                    return await resp.read()
                else:
                    raise aiohttp.ClientError(f"Failed to download: {resp.status}")

    def emoji_to_codepoints(self, emoji: str) -> str:
        """Convert emoji to codepoint string for API"""
        codepoints = []
        for char in emoji:
            codepoint = ord(char)
            codepoints.append(f"{codepoint:x}")
        return "_".join(codepoints)

    async def download_asset(self, url: str) -> bytes:
        """Download an asset from URL"""
        async with aiohttp.ClientSession() as session:
            async with session.get(url) as resp:
                if resp.status == 200:
                    return await resp.read()
        return None

    @hybrid.group(
        name="emoji",
        aliases=["emote", "emojis", "emotes"],
        description="Manage server emojis",
        syntax="{prefix}emoji (subcommand)",
        example="{prefix}emoji add :emoji:",
        permission="manage_expressions",
        bot="none",
        invoke_without_command=True,
        fallback="show",
    )
    async def emoji(self, ctx: commands.Context):
        return await ctx.invoke(self.emoji_list)

    @emoji.command(
        name="add",
        aliases=["create", "steal"],
        description="Download an emote and add it to the server",
        syntax="{prefix}emoji add (emojis...)",
        example="{prefix}emoji add :emoji1: :emoji2:",
        permission="manage_expressions",
        bot="manage_expressions",
    )
    async def emoji_add(self, ctx: commands.Context, *, emojis: str = None):
        if not emojis:
            return await embeds.warn(ctx, "Please provide **emojis** to add")

        parsed = self.parse_emojis(emojis)
        if not parsed:
            return await embeds.warn(ctx, "No valid **emojis** provided")

        results = []
        for animated, name, emoji_id in parsed:
            ext = "gif" if animated else "png"
            url = f"https://cdn.discordapp.com/emojis/{emoji_id}.{ext}?size=128"

            data = await self.download_asset(url)
            if not data:
                results.append(f"Failed to download **{name}**")
                continue

            try:
                emoji = await ctx.guild.create_custom_emoji(name=name, image=data)
                results.append(f"Added {emoji} **{name}**")
            except discord.HTTPException as e:
                print(f"[Emoji] Failed to add emoji {name}: {e}")
                if "maximum" in str(e).lower():
                    results.append("Server has reached the **emoji limit**")
                    break
                results.append(f"Failed to add **{name}**")

        if results:
            return await embeds.success(ctx, "\n".join(results))

    @emoji.command(
        name="remove",
        aliases=["delete", "del", "rm"],
        description="Remove an emote from the server",
        syntax="{prefix}emoji remove (emojis...)",
        example="{prefix}emoji remove :emoji1: :emoji2:",
        permission="manage_expressions",
        bot="manage_expressions",
    )
    async def emoji_remove(self, ctx: commands.Context, *, emojis: str = None):
        if not emojis:
            return await embeds.warn(ctx, "Please provide **emojis** to remove")

        guild = ctx.guild
        if guild is None:
            return

        parsed = self.parse_emojis(emojis)
        targets = []
        tokens = emojis.split()

        for _, _, emoji_id in parsed:
            guild_emoji = discord.utils.get(guild.emojis, id=int(emoji_id))
            if guild_emoji and guild_emoji not in targets:
                targets.append(guild_emoji)

        for token in tokens:
            cleaned = token.strip(":")
            if cleaned.isdigit():
                guild_emoji = discord.utils.get(guild.emojis, id=int(cleaned))
                if guild_emoji and guild_emoji not in targets:
                    targets.append(guild_emoji)
            else:
                guild_emoji = discord.utils.get(guild.emojis, name=cleaned)
                if guild_emoji and guild_emoji not in targets:
                    targets.append(guild_emoji)

        if not targets:
            if parsed:
                return await embeds.warn(ctx, "Those **emojis** are not from this server")
            return await embeds.warn(ctx, "No matching **emojis** found in this server")

        results = []
        for guild_emoji in targets:
            try:
                await guild_emoji.delete(reason=f"Removed by {ctx.author}")
                results.append(f"Removed **{guild_emoji.name}**")
            except discord.HTTPException as e:
                print(f"[Emoji] Failed to remove emoji {guild_emoji.name}: {e}")
                results.append(f"Failed to remove **{guild_emoji.name}**")

        if results:
            return await embeds.success(ctx, "\n".join(results))

    @emoji.command(
        name="removeall",
        aliases=["deleteall", "delall", "clear"],
        description="Remove all emojis from the server",
        syntax="{prefix}emoji removeall (type)",
        example="{prefix}emoji removeall",
        permission="manage_expressions",
        bot="manage_expressions",
    )
    async def emoji_removeall(self, ctx: commands.Context, scope: str = "all"):
        guild = ctx.guild
        if guild is None:
            return

        scope_clean = scope.lower().strip()
        if scope_clean in ("static", "normal"):
            targets = [e for e in guild.emojis if not e.animated]
            scope_name = "static "
        elif scope_clean in ("animated", "gif"):
            targets = [e for e in guild.emojis if e.animated]
            scope_name = "animated "
        elif scope_clean in ("all", "*"):
            targets = list(guild.emojis)
            scope_name = ""
        else:
            return await embeds.warn(ctx, f"Invalid filter `{scope}`. Use `all`, `static`, or `animated`")

        if not targets:
            return await embeds.warn(ctx, f"This server doesn't have any **{scope_name}emojis**")

        count = len(targets)
        view = ConfirmView(ctx.author.id, timeout=30.0)
        prompt = await embeds.warn(
            ctx,
            f"Are you sure you want to delete all **{count}** {scope_name}emoji{'s' if count != 1 else ''}?",
            view=view,
        )
        view.message = prompt
        await view.wait()

        if not view.value:
            return await embeds.warn(ctx, "**Cancelled**, emojis were not removed", message=prompt)

        status = await embeds.wait(
            ctx,
            f"Removing **{count}** emoji{'s' if count != 1 else ''}...",
            message=prompt,
        )

        deleted = 0
        failed = 0
        for emoji in targets:
            retries = 0
            while retries < 5:
                try:
                    await emoji.delete(reason=f"Emoji removeall by {ctx.author} ({ctx.author.id})")
                    deleted += 1
                    break
                except discord.RateLimited as exc:
                    retries += 1
                    wait_time = max(float(getattr(exc, "retry_after", 1.0)), 0.5)
                    await asyncio.sleep(wait_time)
                except discord.HTTPException as exc:
                    if exc.status == 429:
                        retries += 1
                        await asyncio.sleep(1.5)
                    else:
                        failed += 1
                        break
                except Exception:
                    failed += 1
                    break
            else:
                failed += 1

        if deleted > 0 and failed == 0:
            await embeds.success(
                ctx,
                f"Removed all **{deleted}** emoji{'s' if deleted != 1 else ''}",
                message=status,
            )
        elif deleted > 0:
            await embeds.success(
                ctx,
                f"Removed **{deleted}** emoji{'s' if deleted != 1 else ''} (failed **{failed}**)",
                message=status,
            )
        else:
            await embeds.deny(ctx, "Failed to remove emojis", message=status)

    # The embed view behind /enlarge (its fallback for custom emojis). It is not a command of its own:
    # /utility enlarge already covers it, so /utility emoji enlarge was a duplicate.
    async def emoji_enlarge(self, ctx: commands.Context, *, emoji: str = None):
        if not emoji:
            return await embeds.warn(ctx, "Please provide an **emoji** to enlarge")

        parsed = self.parse_emojis(emoji)
        if not parsed:
            return await embeds.warn(ctx, "No valid **emoji** provided")

        if len(parsed) > 1:
            return await embeds.warn(ctx, "Please provide only **one emoji** at a time")

        animated, name, emoji_id = parsed[0]
        ext = "gif" if animated else "png"

        emoji_url = f"https://cdn.discordapp.com/emojis/{emoji_id}.{ext}?size=2048"
        emoji_type = "Animated" if animated else "Static"

        embed = discord.Embed(
            title=f":{name}:",
            color=await embeds.getcolor(ctx),
        )
        embed.set_image(url=emoji_url)
        embed.add_field(name="Type", value=emoji_type, inline=True)
        embed.add_field(name="ID", value=f"`{emoji_id}`", inline=True)
        embed.add_field(
            name="Format",
            value=f"`<{'a' if animated else ''}:{name}:{emoji_id}>`",
            inline=False,
        )

        row = discord.ui.ActionRow()
        for size_label, size_value in [("256px", 256), ("512px", 512), ("1024px", 1024)]:
            size_url = f"https://cdn.discordapp.com/emojis/{emoji_id}.{ext}?size={size_value}"
            row.add_item(discord.ui.Button(label=size_label, url=size_url, style=discord.ButtonStyle.link))

        view = layout_view(*embed_items(embed), row, accent=embed.color.value if embed.color else None)
        await ctx.send(view=view, allowed_mentions=ALLOWED_MENTIONS)

    @emoji.command(
        name="list",
        description="List all server emojis",
        syntax="{prefix}emoji list",
        example="{prefix}emoji list",
        permission="none",
        bot="none",
    )
    async def emoji_list(self, ctx: commands.Context):
        emojis = ctx.guild.emojis

        # Sort emojis: static first, then animated
        static = [e for e in emojis if not e.animated]
        animated = [e for e in emojis if e.animated]
        all_emojis = static + animated

        def format_emoji(idx: int, emoji: discord.Emoji) -> str:
            emoji_url = f"https://cdn.discordapp.com/emojis/{emoji.id}.{'gif' if emoji.animated else 'png'}"
            prefix = "a" if emoji.animated else ""
            return f"{idx}. [{emoji}]({emoji_url}) `(<{prefix}:{emoji.name}:{emoji.id}>)`"

        return await embeds.list_paginated(
            ctx=ctx,
            items=all_emojis,
            title=f"Server Emojis ({len(emojis)}) • {len(static)} static, {len(animated)} animated",
            formatter=format_emoji,
            empty_message="This server doesn't have any **emojis**",
        )

    @hybrid.command(
        name="enlarge",
        aliases=["e", "jumbo"],
        description="Enlarge an emoji or emote and send it as a file",
        syntax="{prefix}enlarge (emoji)",
        example="{prefix}enlarge 🥹",
        permission="none",
        bot="attach_files,read_message_history",
    )
    async def enlarge(self, ctx: commands.Context, *, emoji: str = None):
        """Enlarge emoji/emote - works with custom Discord emojis and Unicode emojis"""
        try:
            content = emoji or ""

            # Check if replying to a message
            if ctx.message.reference and not content:
                try:
                    replied_message = await ctx.channel.fetch_message(ctx.message.reference.message_id)
                    if replied_message and replied_message.content:
                        content = replied_message.content
                except Exception:
                    log.exception("enlarge failed")

            if not content:
                return await embeds.warn(ctx, "Please provide an **emoji/emote** or reply to a message containing one")

            # Check for custom Discord emojis first
            custom_emojis = self.parse_emojis(content)
            if custom_emojis:
                animated, name, emoji_id = custom_emojis[0]  # Take first emoji
                ext = "gif" if animated else "png"

                # Get high quality custom emoji
                emoji_url = f"https://cdn.discordapp.com/emojis/{emoji_id}.{ext}?size=512&quality=lossless"

                try:
                    data = await self.download_file(emoji_url)
                    if data:
                        file = discord.File(fp=BytesIO(data), filename=f"{name}.{ext}")
                        return await ctx.send(file=file)
                    else:
                        # Fallback to embed method
                        return await self.emoji_enlarge(ctx, emoji=content)
                except Exception as e:
                    print(f"[Enlarge] Custom emoji error: {e}")
                    # Fallback to embed method
                    return await self.emoji_enlarge(ctx, emoji=content)

            # Check for Unicode emojis
            unicode_emojis = self.parse_unicode_emojis(content)
            if unicode_emojis:
                # If 2+ emojis, try emoji kitchen mix first
                if len(unicode_emojis) >= 2:
                    emoji1 = unicode_emojis[0]
                    emoji2 = unicode_emojis[1]
                    mixed_emojis = f"{emoji1}_{emoji2}"

                    # Try emoji kitchen API
                    kitchen_url = f"https://emojik.vercel.app/s/{urllib.parse.quote(mixed_emojis)}?size=512"

                    try:
                        data = await self.download_file(kitchen_url)
                        if data:
                            file = discord.File(fp=BytesIO(data), filename="emoji_kitchen_mix.png")
                            return await ctx.send(file=file)
                    except Exception as e:
                        print(f"[Enlarge] Kitchen mix error: {e}")
                        pass  # Kitchen failed, fall through to single emoji

                # Single emoji or kitchen not available - enlarge first emoji
                emoji_char = unicode_emojis[0]

                # Convert emoji to hex codepoint for Twemoji
                def emoji_to_twemoji_code(emoji_str):
                    # Filter out variation selectors (FE0F) for Twemoji compatibility
                    codepoints = []
                    for c in emoji_str:
                        cp = ord(c)
                        if cp != 0xFE0F:  # Skip variation selector
                            codepoints.append(f"{cp:x}")
                    return "-".join(codepoints)

                twemoji_code = emoji_to_twemoji_code(emoji_char)

                # Try multiple emoji APIs - prioritize PNG sources
                emoji_apis = [
                    (f"https://cdn.jsdelivr.net/gh/twitter/twemoji@14.0.2/assets/72x72/{twemoji_code}.png", "png"),
                    (f"https://emojiapi.dev/{urllib.parse.quote(emoji_char)}/512.png", "png"),
                    (f"https://emojik.vercel.app/s/{urllib.parse.quote(emoji_char)}?size=512", "png"),
                ]

                for api_url, fmt in emoji_apis:
                    try:
                        data = await self.download_file(api_url)
                        if data:
                            codepoint_str = self.emoji_to_codepoints(emoji_char)
                            filename = f"emoji_{codepoint_str}.{fmt}"
                            file = discord.File(fp=BytesIO(data), filename=filename)
                            return await ctx.send(file=file)
                    except Exception as e:
                        print(f"[Enlarge] API {api_url} failed: {e}")
                        continue

                return await embeds.deny(ctx, "Failed to download the **emoji**. Please try again")

            return await embeds.warn(ctx, "No **emoji or emote** found in the message")

        except Exception:
            raise


async def setup(bot: commands.Bot):
    cog = Emoji(bot)
    slash.mount(bot, cog, "utility", {"emoji": "emoji", "enlarge": "enlarge"})
    await bot.add_cog(cog)
