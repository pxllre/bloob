import asyncio
import json
import re
from pathlib import Path

import aiohttp
import discord
from discord.ext import commands
from discord.ext.commands import UserConverter

MessageChannel = discord.TextChannel | discord.Thread

# The color-name-list dataset, shipped locally so a color lookup needs no
# network. The remote copy is the fallback for a checkout missing the file.
COLOR_DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "colornames.json"
COLOR_DATA_URL = "https://unpkg.com/color-name-list@latest/dist/colornames.bestof.json"
COLOR_API_URL = "https://www.thecolorapi.com/id?hex={hex}"

COLOR_HTTP_TIMEOUT = aiohttp.ClientTimeout(total=10)
COLOR_NETWORK_ERRORS = (aiohttp.ClientError, asyncio.TimeoutError, OSError)


def webhook_thread_kwargs(thread: discord.Thread | None = None) -> dict:
    """Only pass thread= to webhook.send when it is a real Thread.

    discord.py does `thread.id` without a None check, so thread=None crashes.
    """
    if isinstance(thread, discord.Thread):
        return {"thread": thread}
    return {}


def _as_text(value):
    """Slash options hand over resolved objects (Member, Role, channel).

    The finders work on user input text, so turn an object into its mention,
    which every finder already resolves by ID.
    """
    if value is None or isinstance(value, str):
        return value
    mention = getattr(value, "mention", None)
    if isinstance(mention, str):
        return mention
    return str(value)


class FindResult:
    def __init__(self, found: bool, result=None, error: str = None, isglobal: bool = False):
        self.found = found
        self.result = result
        self.error = error
        self.isglobal = isglobal


class ColorResult:
    def __init__(self, found: bool, hex: str = None, name: str = None, error: str = None):
        self.found = found
        self.hex = hex
        self.name = name
        self.error = error

    @property
    def value(self) -> int | None:
        """Return the color as an integer value."""
        if self.hex:
            return int(self.hex, 16)
        return None


class Finder:
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        # Color dataset, parsed on first use and kept for the process. The lock
        # stops a burst of concurrent lookups each doing the same 1.2 MB parse.
        self._colors: list | None = None
        self._colors_lock = asyncio.Lock()

    async def member(self, guild: discord.Guild, userinput: str) -> FindResult:
        """Find a member in the guild only - never fetches globally"""
        if isinstance(userinput, discord.Role):
            return FindResult(False, error=f"{userinput.mention} is a **role**, not a member")
        # A slash member picker hands over the member itself.
        if isinstance(userinput, discord.Member) and guild and userinput.guild.id == guild.id:
            return FindResult(True, userinput)
        if isinstance(userinput, discord.abc.User) and guild:
            member = guild.get_member(userinput.id)
            if member:
                return FindResult(True, member)
            return FindResult(False, error=f"{userinput.mention} is **not** in this server")
        userinput = _as_text(userinput)
        if not userinput:
            return FindResult(False, error="Invalid input")

        if not guild:
            return FindResult(False, error="Invalid guild")

        match = re.match(r"^<@!?(\d+)>$", userinput)
        if match:
            userid = int(match.group(1))
            member = guild.get_member(userid)
            if member:
                return FindResult(True, member)
            return FindResult(False, error=f"I was unable to find a **member** with the ID: **{userid}**")

        if userinput.isdigit():
            member = guild.get_member(int(userinput))
            if member:
                return FindResult(True, member)
            # an ID only ever means that person: never guess someone whose name happens to contain the digits
            if len(userinput) >= 15:
                return FindResult(False, error=f"I was unable to find a **member** with the ID: **{userinput}**")

        inputlower = userinput.lower()

        # Exact match
        for member in guild.members:
            username = member.name.lower()
            displayname = member.display_name.lower()
            if username == inputlower or displayname == inputlower:
                return FindResult(True, member)

        # Starts with input
        for member in guild.members:
            username = member.name.lower()
            displayname = member.display_name.lower()
            if username.startswith(inputlower) or displayname.startswith(inputlower):
                return FindResult(True, member)

        # Contains input
        for member in guild.members:
            username = member.name.lower()
            displayname = member.display_name.lower()
            if inputlower in username or inputlower in displayname:
                return FindResult(True, member)

        # Fuzzy match
        best_match = None
        best_score = 0.0
        for member in guild.members:
            score = max(self._similarity(inputlower, member.name), self._similarity(inputlower, member.display_name))
            if score > best_score and score >= 0.6:
                best_score = score
                best_match = member

        if best_match:
            return FindResult(True, best_match)

        return FindResult(False, error=f"I was unable to find a **member** with the name: **{userinput}**")

    async def user(self, ctx_or_guild, userinput: str) -> FindResult:
        """Find a user - uses discord.py's UserConverter, then falls back to fuzzy matching"""
        # A slash user picker hands over the user (or member) itself.
        if isinstance(userinput, discord.abc.User):
            guild = ctx_or_guild.guild if isinstance(ctx_or_guild, commands.Context) else ctx_or_guild
            member = guild.get_member(userinput.id) if guild else None
            if member or isinstance(userinput, discord.Member):
                return FindResult(True, member or userinput)
            return FindResult(True, userinput, isglobal=True)
        userinput = _as_text(userinput)
        if not userinput:
            return FindResult(False, error="Invalid input")

        # Determine guild and context
        if isinstance(ctx_or_guild, commands.Context):
            ctx = ctx_or_guild
            guild = ctx.guild
        else:
            ctx = None
            guild = ctx_or_guild

        # Check guild members first for exact matches
        if guild:
            member = guild.get_member_named(userinput)
            if member:
                return FindResult(True, member)

        # Try discord.py's UserConverter if we have context
        if ctx:
            try:
                converter = UserConverter()
                user = await converter.convert(ctx, userinput)
                # Check if user is a member of the guild
                if guild:
                    member = guild.get_member(user.id)
                    if member:
                        return FindResult(True, member)
                return FindResult(True, user, isglobal=True)
            except commands.UserNotFound:
                pass

        # Manual ID-based lookup if no context
        match = re.match(r"^<@!?(\d+)>$", userinput)
        if match:
            userid = int(match.group(1))
        elif re.match(r"^\d{17,19}$", userinput):
            userid = int(userinput)
        else:
            userid = None

        if userid:
            if guild:
                member = guild.get_member(userid)
                if member:
                    return FindResult(True, member)
            try:
                globaluser = await self.bot.fetch_user(userid)
                return FindResult(True, globaluser, isglobal=True)
            except (discord.NotFound, discord.HTTPException):
                return FindResult(False, error=f"I was unable to find a **user** with the ID: **{userid}**")

        inputlower = userinput.lower()

        # Exact match on guild members
        if guild:
            for member in guild.members:
                username = member.name.lower()
                displayname = member.display_name.lower()
                if username == inputlower or displayname == inputlower:
                    return FindResult(True, member)

        # Starts with on guild members
        if guild:
            for member in guild.members:
                username = member.name.lower()
                displayname = member.display_name.lower()
                if username.startswith(inputlower) or displayname.startswith(inputlower):
                    return FindResult(True, member)

        # Contains on guild members
        if guild:
            for member in guild.members:
                username = member.name.lower()
                displayname = member.display_name.lower()
                if inputlower in username or inputlower in displayname:
                    return FindResult(True, member)

        # Fuzzy match on guild members
        if guild:
            best_match = None
            best_score = 0.0
            for member in guild.members:
                score = max(
                    self._similarity(inputlower, member.name), self._similarity(inputlower, member.display_name)
                )
                if score > best_score and score >= 0.6:
                    best_score = score
                    best_match = member
            if best_match:
                return FindResult(True, best_match)

        # Exact/contains on bot's user cache
        for user in self.bot.users:
            username = user.name.lower()
            displayname = user.display_name.lower()
            if username == inputlower or displayname == inputlower:
                return FindResult(True, user, isglobal=True)

        for user in self.bot.users:
            username = user.name.lower()
            displayname = user.display_name.lower()
            if username.startswith(inputlower) or displayname.startswith(inputlower):
                return FindResult(True, user, isglobal=True)

        for user in self.bot.users:
            username = user.name.lower()
            displayname = user.display_name.lower()
            if inputlower in username or inputlower in displayname:
                return FindResult(True, user, isglobal=True)

        # Fuzzy match on bot's user cache
        best_match = None
        best_score = 0.0
        for user in self.bot.users:
            score = max(self._similarity(inputlower, user.name), self._similarity(inputlower, user.display_name))
            if score > best_score and score >= 0.6:
                best_score = score
                best_match = user
        if best_match:
            return FindResult(True, best_match, isglobal=True)

        return FindResult(False, error=f"I was unable to find a **user** with the name: **{userinput}**")

    async def globaluser(self, userinput: str) -> FindResult:
        """Find a user globally - fetches from Discord API"""
        userinput = _as_text(userinput)
        if not userinput:
            return FindResult(False, error="Invalid input")

        match = re.match(r"^<@!?(\d+)>$", userinput)
        if match:
            userid = int(match.group(1))
            try:
                user = await self.bot.fetch_user(userid)
                return FindResult(True, user, isglobal=True)
            except (discord.NotFound, discord.HTTPException):
                return FindResult(False, error=f"I was unable to find a **user** with the ID: **{userid}**")

        if re.match(r"^\d{17,19}$", userinput):
            try:
                user = await self.bot.fetch_user(int(userinput))
                return FindResult(True, user, isglobal=True)
            except (discord.NotFound, discord.HTTPException):
                return FindResult(False, error=f"I was unable to find a **user** with the ID: **{userinput}**")

        return FindResult(False, error=f"I was unable to find a **user** with the name: **{userinput}**")

    def _similarity(self, a: str, b: str) -> float:
        """Calculate similarity ratio between two strings (0.0 to 1.0)"""
        if not a or not b:
            return 0.0
        a, b = a.lower(), b.lower()
        if a == b:
            return 1.0

        # Levenshtein distance
        if len(a) < len(b):
            a, b = b, a
        if len(b) == 0:
            return 0.0

        prev = list(range(len(b) + 1))
        for i, ca in enumerate(a):
            curr = [i + 1]
            for j, cb in enumerate(b):
                curr.append(min(prev[j + 1] + 1, curr[j] + 1, prev[j] + (ca != cb)))
            prev = curr

        distance = prev[len(b)]
        max_len = max(len(a), len(b))
        return 1.0 - (distance / max_len)

    async def role(self, guild: discord.Guild, roleinput: str) -> FindResult:
        if isinstance(roleinput, discord.Role):
            return FindResult(True, roleinput)
        roleinput = _as_text(roleinput)
        if not guild or not roleinput:
            return FindResult(False, error="Invalid input")

        match = re.match(r"^<@&(\d+)>$", roleinput)
        if match:
            role = guild.get_role(int(match.group(1)))
            if not role:
                return FindResult(False, error=f"I was unable to find a **role** with the ID: **{match.group(1)}**")
            return FindResult(True, role)

        if roleinput.isdigit():
            role = guild.get_role(int(roleinput))
            if role:
                return FindResult(True, role)

        inputlower = roleinput.lower()

        # Exact match
        for role in guild.roles:
            if role.name.lower() == inputlower:
                return FindResult(True, role)

        # Starts with input
        for role in guild.roles:
            if role.name.lower().startswith(inputlower):
                return FindResult(True, role)

        # Contains input or input contains role name
        for role in guild.roles:
            rolename = role.name.lower()
            if inputlower in rolename or rolename in inputlower:
                return FindResult(True, role)

        # Fuzzy match with similarity threshold
        best_match = None
        best_score = 0.0
        for role in guild.roles:
            score = self._similarity(inputlower, role.name)
            if score > best_score and score >= 0.6:
                best_score = score
                best_match = role

        if best_match:
            return FindResult(True, best_match)

        return FindResult(False, error=f"I was unable to find a **role** with the name: **{roleinput}**")

    async def channel(self, guild: discord.Guild, channelinput: str) -> FindResult:
        channelinput = _as_text(channelinput)
        if not guild or not channelinput:
            return FindResult(False, error="Invalid input")

        match = re.match(r"^<#(\d+)>$", channelinput)
        if match:
            channel = guild.get_channel(int(match.group(1)))
            if not channel:
                return FindResult(False, error=f"I was unable to find a **channel** with the ID: **{match.group(1)}**")
            return FindResult(True, channel)

        if channelinput.isdigit():
            channel = guild.get_channel(int(channelinput))
            if channel:
                return FindResult(True, channel)

        inputlower = channelinput.lower()
        text_channels = [
            c for c in guild.channels if not isinstance(c, (discord.VoiceChannel, discord.CategoryChannel))
        ]

        # Exact match
        for channel in text_channels:
            if channel.name.lower() == inputlower:
                return FindResult(True, channel)

        # Starts with
        for channel in text_channels:
            if channel.name.lower().startswith(inputlower):
                return FindResult(True, channel)

        # Contains
        for channel in text_channels:
            channelname = channel.name.lower()
            if inputlower in channelname or channelname in inputlower:
                return FindResult(True, channel)

        # Fuzzy match
        best_match = None
        best_score = 0.0
        for channel in text_channels:
            score = self._similarity(inputlower, channel.name)
            if score > best_score and score >= 0.6:
                best_score = score
                best_match = channel

        if best_match:
            return FindResult(True, best_match)

        return FindResult(False, error=f"I was unable to find a **channel** with the name: **{channelinput}**")

    async def guild(self, guildinput: str) -> FindResult:
        if not guildinput:
            return FindResult(False, error="Invalid input")

        match = re.match(r"^<@!?(\d+)>$", guildinput)
        if match:
            guildinput = match.group(1)

        if re.match(r"^\d{17,19}$", guildinput):
            guild = self.bot.get_guild(int(guildinput))
            if guild:
                return FindResult(True, guild)
            return FindResult(False, error=f"I was unable to find a **server** with the ID: **{guildinput}**")

        inputlower = guildinput.lower()

        # Exact match
        for guild in self.bot.guilds:
            if guild.name.lower() == inputlower:
                return FindResult(True, guild)

        # Starts with
        for guild in self.bot.guilds:
            if guild.name.lower().startswith(inputlower):
                return FindResult(True, guild)

        # Contains
        for guild in self.bot.guilds:
            guildname = guild.name.lower()
            if inputlower in guildname or guildname in inputlower:
                return FindResult(True, guild)

        # Fuzzy match
        best_match = None
        best_score = 0.0
        for guild in self.bot.guilds:
            score = self._similarity(inputlower, guild.name)
            if score > best_score and score >= 0.6:
                best_score = score
                best_match = guild

        if best_match:
            return FindResult(True, best_match)

        return FindResult(False, error=f"I was unable to find a **server** with the name: **{guildinput}**")

    def _bestmatch(self, query: str, candidates, *, key=None, bidirectional: bool = True) -> object | None:
        """Exact, prefix, substring then fuzzy match on a candidate's name.

        Same ladder used inline elsewhere in this class, with every name
        lowercased once instead of once per pass. ``key`` pulls the name off a
        candidate and defaults to ``.name``. ``bidirectional`` also accepts a
        candidate whose name is contained *in* the query, which helps for roles
        and channels ("give them the mods role") but is wrong where names are
        short and numerous, since a two-letter name matches almost anything.
        """
        if key is None:

            def key(candidate):
                return getattr(candidate, "name", None)

        needle = query.strip().lower()
        pool = []
        for candidate in candidates:
            name = key(candidate)
            if name:
                pool.append((candidate, str(name).lower()))

        for candidate, name in pool:
            if name == needle:
                return candidate

        for candidate, name in pool:
            if name.startswith(needle):
                return candidate

        for candidate, name in pool:
            if needle in name or (bidirectional and name in needle):
                return candidate

        best_match = None
        best_score = 0.0
        for candidate, name in pool:
            score = self._similarity(needle, name)
            if score > best_score and score >= 0.6:
                best_score = score
                best_match = candidate

        return best_match

    def _channel_by_id(
        self,
        guild: discord.Guild,
        channelinput: str,
        kinds: tuple | None = None,
    ) -> tuple[object | None, bool, str | None]:
        """Resolve the mention/ID stages of a channel lookup.

        Returns ``(channel, stop, wrongtype)``. ``stop`` means the user pointed
        at exactly one channel with a mention, so the caller must not fall
        through to name matching on the raw ``<#id>`` text. ``wrongtype`` is the
        name of a channel that exists but is not one of ``kinds``, which
        deserves a clearer message than "not found".
        """
        match = re.match(r"^<#(\d+)>$", channelinput)
        if match:
            channelid = int(match.group(1))
            explicit = True
        elif channelinput.isdigit():
            channelid = int(channelinput)
            explicit = False
        else:
            return None, False, None

        channel = guild.get_channel(channelid) or guild.get_thread(channelid)
        if channel is None:
            return None, explicit, None
        if kinds is not None and not isinstance(channel, kinds):
            return None, explicit, channel.name
        return channel, False, None

    async def textchannel(self, guild: discord.Guild, channelinput: str) -> FindResult:
        """Find a plain text channel, excluding threads, forums and categories."""
        channelinput = _as_text(channelinput)
        if not guild or not channelinput:
            return FindResult(False, error="Invalid input")

        channel, stop, wrongtype = self._channel_by_id(guild, channelinput, (discord.TextChannel,))
        if channel is not None:
            return FindResult(True, channel)
        if wrongtype:
            return FindResult(False, error=f"**{wrongtype}** is not a text channel")
        if stop:
            return FindResult(
                False, error=f"I was unable to find a **text channel** with the ID: **{channelinput.strip('<#>')}**"
            )

        match = self._bestmatch(channelinput, guild.text_channels)
        if match:
            return FindResult(True, match)
        return FindResult(False, error=f"I was unable to find a **text channel** with the name: **{channelinput}**")

    async def text_or_voice_channel(self, guild: discord.Guild, channelinput: str) -> FindResult:
        channelinput = _as_text(channelinput)
        if not guild or not channelinput:
            return FindResult(False, error="Invalid input")

        match = re.match(r"^<#(\d+)>$", channelinput)
        if match:
            channel = guild.get_channel(int(match.group(1)))
            if channel and isinstance(channel, (discord.TextChannel, discord.VoiceChannel, discord.StageChannel)):
                return FindResult(True, channel)
            if not channel:
                return FindResult(False, error=f"I was unable to find a **channel** with the ID: **{match.group(1)}**")
            return FindResult(False, error=f"**{channel.name}** is not a text or voice channel")

        if channelinput.isdigit():
            channel = guild.get_channel(int(channelinput))
            if channel and isinstance(channel, (discord.TextChannel, discord.VoiceChannel, discord.StageChannel)):
                return FindResult(True, channel)

        inputlower = channelinput.lower()
        channels = [
            c
            for c in guild.channels
            if isinstance(c, (discord.TextChannel, discord.VoiceChannel, discord.StageChannel))
        ]

        # Exact match
        for channel in channels:
            if channel.name.lower() == inputlower:
                return FindResult(True, channel)

        # Starts with
        for channel in channels:
            if channel.name.lower().startswith(inputlower):
                return FindResult(True, channel)

        # Contains
        for channel in channels:
            channelname = channel.name.lower()
            if inputlower in channelname or channelname in inputlower:
                return FindResult(True, channel)

        # Fuzzy match
        best_match = None
        best_score = 0.0
        for channel in channels:
            score = self._similarity(inputlower, channel.name)
            if score > best_score and score >= 0.6:
                best_score = score
                best_match = channel

        if best_match:
            return FindResult(True, best_match)

        return FindResult(
            False, error=f"I was unable to find a **text or voice channel** with the name: **{channelinput}**"
        )

    @staticmethod
    def get_message_channel(guild: discord.Guild, channel_id: int) -> MessageChannel | None:
        """Resolve a cached text channel or thread by ID."""
        channel = guild.get_channel(channel_id)
        if isinstance(channel, (discord.TextChannel, discord.Thread)):
            return channel
        thread = guild.get_thread(channel_id)
        if thread:
            return thread
        return None

    async def resolve_message_channel(self, guild: discord.Guild, channel_id: int) -> MessageChannel | None:
        """Resolve a text channel or thread by ID, fetching if uncached."""
        channel = self.get_message_channel(guild, channel_id)
        if channel:
            return channel
        try:
            fetched = await self.bot.fetch_channel(channel_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            return None
        if isinstance(fetched, (discord.TextChannel, discord.Thread)):
            # Guard against a stored ID that belongs to another guild.
            if fetched.guild and fetched.guild.id == guild.id:
                return fetched
        return None

    @staticmethod
    def message_channel_perms(channel: MessageChannel, member: discord.Member) -> tuple[bool, bool]:
        """Return (can_send, can_embed) for a message channel."""
        perms = channel.permissions_for(member)
        if isinstance(channel, discord.Thread):
            return perms.send_messages_in_threads, perms.embed_links
        return perms.send_messages, perms.embed_links

    async def messagechannel(self, guild: discord.Guild, channelinput: str) -> FindResult:
        """Find a text channel or thread where the bot can send messages."""
        channelinput = _as_text(channelinput)
        if not guild or not channelinput:
            return FindResult(False, error="Invalid input")

        match = re.match(r"^<#(\d+)>$", channelinput)
        if match:
            channel_id = int(match.group(1))
            channel = self.get_message_channel(guild, channel_id)
            if channel is None:
                channel = await self.resolve_message_channel(guild, channel_id)
            if not channel:
                return FindResult(False, error=f"I was unable to find a **channel** with the ID: **{match.group(1)}**")
            return FindResult(True, channel)

        if channelinput.isdigit():
            channel_id = int(channelinput)
            channel = self.get_message_channel(guild, channel_id)
            if channel is None:
                channel = await self.resolve_message_channel(guild, channel_id)
            if channel:
                return FindResult(True, channel)

        inputlower = channelinput.lower()
        searchable = list(guild.text_channels) + list(guild.threads)

        for channel in searchable:
            if channel.name.lower() == inputlower:
                return FindResult(True, channel)

        for channel in searchable:
            if channel.name.lower().startswith(inputlower):
                return FindResult(True, channel)

        for channel in searchable:
            channelname = channel.name.lower()
            if inputlower in channelname or channelname in inputlower:
                return FindResult(True, channel)

        best_match = None
        best_score = 0.0
        for channel in searchable:
            score = self._similarity(inputlower, channel.name)
            if score > best_score and score >= 0.6:
                best_score = score
                best_match = channel

        if best_match:
            return FindResult(True, best_match)

        return FindResult(
            False, error=f"I was unable to find a **channel or thread** with the name: **{channelinput}**"
        )

    async def prepare_log_webhook(
        self,
        destination: MessageChannel,
        *,
        webhook_name: str = "bloob logs",
    ) -> tuple[discord.Webhook | None, discord.Thread | None]:
        """Get a webhook for logging to a text channel or thread."""
        thread: discord.Thread | None = None
        if isinstance(destination, discord.Thread):
            thread = destination
            channel = destination.parent
        elif isinstance(destination, discord.TextChannel):
            channel = destination
        else:
            return None, None

        if channel is None:
            return None, None

        store = getattr(self.bot, "webhooks", None)
        if store is not None:
            return await store.resolve(destination, name=webhook_name)

        # Fallback: no store attached (e.g. SKIP_DB bootstrap).
        try:
            webhooks = await channel.webhooks()
            for webhook in webhooks:
                if webhook.name == webhook_name and webhook.token:
                    return webhook, thread
                if webhook.name == webhook_name:
                    try:
                        await webhook.delete()
                    except discord.HTTPException:
                        pass

            avatar = None
            if self.bot.user and self.bot.user.display_avatar:
                avatar = await self.bot.user.display_avatar.read()
            webhook = await channel.create_webhook(name=webhook_name, avatar=avatar)
            return webhook, thread
        except (discord.Forbidden, discord.HTTPException, OSError, aiohttp.ClientError):
            return None, None

    async def category(self, guild: discord.Guild, categoryinput: str) -> FindResult:
        categoryinput = _as_text(categoryinput)
        if not guild or not categoryinput:
            return FindResult(False, error="Invalid input")

        channel, stop, wrongtype = self._channel_by_id(guild, categoryinput, (discord.CategoryChannel,))
        if channel is not None:
            return FindResult(True, channel)
        if wrongtype:
            return FindResult(False, error=f"**{wrongtype}** is not a category")
        if stop:
            return FindResult(
                False, error=f"I was unable to find a **category** with the ID: **{categoryinput.strip('<#>')}**"
            )

        match = self._bestmatch(categoryinput, guild.categories)
        if match:
            return FindResult(True, match)
        return FindResult(False, error=f"I was unable to find a **category** with the name: **{categoryinput}**")

    async def emoji(self, guild: discord.Guild, emojiinput: str) -> FindResult:
        if not emojiinput:
            return FindResult(False, error="Invalid input")

        emojiinput = emojiinput.strip()

        match = re.match(r"^<a?:(\w+):(\d+)>$", emojiinput)
        if match:
            emoji = self.bot.get_emoji(int(match.group(2)))
            if emoji:
                return FindResult(True, emoji, isglobal=bool(guild and emoji.guild_id != guild.id))
            # Still usable in a message even when uncached, so hand back a
            # partial instead of falling through to name matching on "<:x:1>".
            return FindResult(True, discord.PartialEmoji.from_str(emojiinput), isglobal=True)

        if emojiinput.isascii() and emojiinput.isdigit():
            emoji = self.bot.get_emoji(int(emojiinput))
            if emoji:
                return FindResult(True, emoji, isglobal=bool(guild and emoji.guild_id != guild.id))
            if re.match(r"^\d{17,20}$", emojiinput):
                return FindResult(False, error=f"I was unable to find an **emoji** with the ID: **{emojiinput}**")

        local = list(guild.emojis) if guild else []
        seen = {e.id for e in local}
        searchlist = local + [e for e in self.bot.emojis if e.id not in seen]

        found = self._bestmatch(emojiinput, searchlist)
        if found:
            return FindResult(True, found, isglobal=bool(guild and found.guild_id != guild.id))

        return FindResult(False, error=f"I was unable to find an **emoji** with the name: **{emojiinput}**")

    async def message(self, ctx: commands.Context, messageinput: str) -> FindResult:
        if not messageinput:
            return FindResult(False, error="Invalid input")

        messageinput = messageinput.strip()

        match = re.search(
            r"https?://(?:\w+\.)?discord(?:app)?\.com/channels/(\d+)/(\d+)/(\d+)",
            messageinput,
        )
        if match:
            _, channelid, messageid = match.groups()
            channel = self.bot.get_channel(int(channelid))
            if channel is None:
                # A link can point at a channel the gateway never cached.
                try:
                    channel = await self.bot.fetch_channel(int(channelid))
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    channel = None
            if channel is not None:
                try:
                    message = await channel.fetch_message(int(messageid))
                    return FindResult(True, message)
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    pass
            return FindResult(False, error="I was unable to find a **message** with that link")

        if messageinput.isascii() and messageinput.isdigit():
            try:
                message = await ctx.channel.fetch_message(int(messageinput))
                return FindResult(True, message)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException, ValueError):
                pass

        return FindResult(False, error=f"I was unable to find a **message** with the ID: **{messageinput}**")

    @staticmethod
    def parse_hex(color_input: str) -> str | None:
        """Normalise ``#abc``, ``aabbcc`` or ``255, 128, 0`` to six hex digits."""
        color_input = color_input.strip().lower().lstrip("#")

        result = None
        # 6-digit hex
        if re.fullmatch(r"[a-f0-9]{6}", color_input):
            result = color_input.upper()
        # 3-digit hex (expand to 6)
        elif re.fullmatch(r"[a-f0-9]{3}", color_input):
            result = "".join(c * 2 for c in color_input).upper()
        else:
            # RGB format: 255, 128, 0
            rgb_match = re.fullmatch(r"(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})", color_input)
            if rgb_match:
                channels = tuple(int(c) for c in rgb_match.groups())
                if all(0 <= c <= 255 for c in channels):
                    result = "{:02X}{:02X}{:02X}".format(*channels)

        # In Discord, #000000 is treated as default/transparent, so black is
        # #000001. Normalised here, after every branch, so the hex and RGB paths
        # agree instead of only the RGB one.
        if result == "000000":
            return "000001"
        return result

    async def _color_table(self) -> list:
        """The ``{name, hex}`` dataset, loaded once and kept for the process.

        Local file first. Downloading 1.2 MB per colour lookup is exactly what
        the shipped copy exists to avoid, and it also means a color lookup needs
        no egress at all.
        """
        if self._colors is not None:
            return self._colors

        async with self._colors_lock:
            if self._colors is not None:
                return self._colors

            colors = []
            if COLOR_DATA_PATH.is_file():
                try:
                    # Off the event loop: parsing 1.2 MB of JSON blocks long
                    # enough to stall the gateway heartbeat.
                    colors = await asyncio.to_thread(lambda: json.loads(COLOR_DATA_PATH.read_text(encoding="utf-8")))
                except (OSError, ValueError) as exc:
                    print(f"[ERROR] Could not read {COLOR_DATA_PATH.name}: {exc!r}")

            if not colors:
                try:
                    async with aiohttp.ClientSession(timeout=COLOR_HTTP_TIMEOUT) as session:
                        async with session.get(COLOR_DATA_URL) as resp:
                            if resp.status == 200:
                                colors = await resp.json(content_type=None)
                except (*COLOR_NETWORK_ERRORS, ValueError) as exc:
                    print(f"[ERROR] Could not fetch the color dataset: {exc!r}")

            if isinstance(colors, list):
                # Discord renders #000000 as default, so black has to be #000001.
                for entry in colors:
                    name = str(entry.get("name", "")).lower()
                    hexval = str(entry.get("hex", "")).lstrip("#").lower()
                    if name == "black" or hexval == "000000":
                        entry["hex"] = "#000001"
                self._colors = colors
            else:
                self._colors = []
            return self._colors

    async def _color_by_name(self, colorinput: str) -> dict | None:
        """Match a colour name against the dataset."""
        table = await self._color_table()
        if not table:
            return None

        # One direction only, unlike the guild lookups. The table has 30k short
        # entries, so "query contains name" fires constantly on nothing:
        # "nonsense" contains "onsen", which is a real colour.
        found = self._bestmatch(
            colorinput,
            table,
            key=lambda entry: entry.get("name"),
            bidirectional=False,
        )
        if not found:
            return None

        hex_value = str(found["hex"]).lstrip("#").upper()
        if hex_value == "000000" or str(found["name"]).lower() == "black":
            hex_value = "000001"
        return {"hex": hex_value, "name": found["name"]}

    async def _color_name_for_hex(self, hex_code: str) -> str | None:
        """Ask thecolorapi.com what to call a hex code. None on any failure."""
        if hex_code in ("000000", "000001"):
            return "Black"

        try:
            async with aiohttp.ClientSession(timeout=COLOR_HTTP_TIMEOUT) as session:
                async with session.get(COLOR_API_URL.format(hex=hex_code)) as resp:
                    if resp.status != 200:
                        return None
                    data = await resp.json(content_type=None)
        except (*COLOR_NETWORK_ERRORS, ValueError):
            return None

        return (data.get("name") or {}).get("value") or None

    async def color(self, colorinput: str) -> ColorResult:
        """Find a color by hex code, RGB values, or color name."""
        if not colorinput:
            return ColorResult(False, error="Invalid input")

        hex_code = self.parse_hex(colorinput)
        if hex_code:
            # Naming is cosmetic, so a lookup failure still returns the colour.
            name = await self._color_name_for_hex(hex_code)
            return ColorResult(True, hex=hex_code, name=name or "Custom")

        data = await self._color_by_name(colorinput)
        if data:
            return ColorResult(True, hex=data["hex"], name=data["name"])

        return ColorResult(False, error=f"I was unable to find a **color** with the input: **{colorinput}**")


async def setup(bot: commands.Bot):
    bot.find = Finder(bot)
