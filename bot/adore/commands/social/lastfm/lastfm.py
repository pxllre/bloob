"""/lastfm: your Last.fm stats in Discord. Names follow bleed.bot; the library and its caching follow
.fmbot (see _library.py), and so do crowns (_crowns.py) and streaks."""

from __future__ import annotations

import asyncio
import io
import logging
import random
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands, tasks
from discord.utils import escape_markdown
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view
from handlers.decorators import hybrid
from services.lyrics import lookup_lyrics
from services.music_player import spotify_match
from services.status_site import NotLinked as SiteNotLinked
from services.status_site import SiteError, StatusSite

from ._api import PERIODS, Lastfm, LastfmError, NotFound, as_list, image, text
from ._collage import collage as draw_collage
from ._crowns import Crowns
from ._extras import EMOJI, HEX, LAYOUT_VARS, Extras, fill_layout
from ._library import Library, NotLinked, key

log = logging.getLogger(__name__)


def card(e: discord.Embed) -> dict:
    """send() arguments that show a classic embed as a Components V2 card (the embed's colour is the accent)."""
    accent = e.colour.value if e.colour else None
    return {"view": layout_view(*embed_items(e), accent=accent), "allowed_mentions": ALLOWED_MENTIONS}


def container(e: discord.Embed, *controls: discord.ui.Item, accent: int | None = None) -> discord.ui.Container:
    """A classic embed as a container, with a separator and the buttons or select menus in rows at the bottom."""
    selects = [c for c in controls if isinstance(c, discord.ui.Select)]
    buttons = [c for c in controls if not isinstance(c, discord.ui.Select)]
    rows = ([discord.ui.ActionRow(*buttons)] if buttons else []) + [discord.ui.ActionRow(c) for c in selects]
    return discord.ui.Container(*embed_items(e), discord.ui.Separator(), *rows, accent_colour=accent)


PERIOD_CHOICES = [
    app_commands.Choice(name="Last 7 days", value="7day"),
    app_commands.Choice(name="Last month", value="1month"),
    app_commands.Choice(name="Last 3 months", value="3month"),
    app_commands.Choice(name="Last 6 months", value="6month"),
    app_commands.Choice(name="Last year", value="12month"),
    app_commands.Choice(name="All time", value="overall"),
]
PER_PAGE = 10


def md(value: str) -> str:
    return escape_markdown(value or "")


def link(name: str, url: str) -> str:
    """A markdown link whose text can't break out of the brackets."""
    return f"[{md(name).replace(']', '')}]({url})" if url else md(name)


def plural(n: int, word: str) -> str:
    return f"{n:,} {word}{'' if n == 1 else 's'}"


def profile_url(username: str) -> str:
    return f"https://www.last.fm/user/{username}"


class LastfmLoginView(discord.ui.LayoutView):
    """/lastfm account login: Last.fm's approve screen, then Done."""

    def __init__(self, cog: LastFM, uid: int, url: str, finish, text: str, accent: int | None):
        super().__init__(timeout=900)
        self.cog, self.uid, self.finish = cog, uid, finish
        done = discord.ui.Button(label="Done", style=discord.ButtonStyle.secondary)
        done.callback = self.done
        open_ = discord.ui.Button(label="Open Last.fm", url=url)
        self.add_item(container(discord.Embed(description=text), open_, done, accent=accent))

    async def done(self, interaction: discord.Interaction):
        if interaction.user.id != self.uid:
            return await interaction.response.send_message("This isn't your login", ephemeral=True)
        await interaction.response.defer()
        try:
            name = await self.finish()
        except (LastfmError, SiteError, SiteNotLinked) as e:
            msg = str(e) or "Last.fm hasn't been approved yet"
            return await interaction.followup.send(**card(discord.Embed(description=msg)), ephemeral=True)
        if not name:
            return await interaction.followup.send(
                **card(
                    discord.Embed(
                        description="Last.fm hasn't been approved yet. Press **Yes, allow access** there first"
                    )
                ),
                ephemeral=True,
            )
        self.stop()
        await self.cog.library.link(self.uid, name)
        await interaction.edit_original_response(
            embed=None,
            view=layout_view(
                discord.ui.TextDisplay(f"Linked **{md(name)}**. Your library is saved the first time you use a command")
            ),
        )


class LastFM(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.api = Lastfm()
        self.library = Library(bot, self.api)
        self.crowns = Crowns(bot, self.library)
        self.extras = Extras(bot)
        self.site = StatusSite()
        if self.api.enabled:
            self.refresh.start()

    async def cog_unload(self):
        self.refresh.cancel()
        await self.api.close()
        await self.site.close()

    @tasks.loop(minutes=10)
    async def refresh(self):
        try:
            await self.library.refresh_stale()
        except Exception:
            log.exception("lastfm background refresh failed")

    @refresh.before_loop
    async def before_refresh(self):
        await self.bot.wait_until_ready()

    # ---- helpers ------------------------------------------------------------

    async def _color(self, ctx) -> int:
        try:
            return await embeds.getcolor(ctx)
        except Exception:
            return None

    async def _send_layout(self, ctx, layout: str, values: dict[str, str]):
        """A custom now playing layout (/lastfm mode set): plain text, {embed} or {container} script."""
        script = fill_layout(layout, values)
        parser = self.bot.embedparser
        if script.startswith("{container}"):
            view, _, _, _ = parser.parse(script, ctx, allow_mention_flag=False)
            return await ctx.send(view=view, allowed_mentions=discord.AllowedMentions.none())
        if script.startswith("{embed}"):
            embed, view, content, _ = parser.parse(script, ctx, allow_mention_flag=False)
            kwargs = {"content": content or None, "embed": embed, "allowed_mentions": discord.AllowedMentions.none()}
            if view is not None:
                kwargs["view"] = view
            return await ctx.send(**kwargs)
        return await ctx.send(
            parser.replacevariables(script, ctx)[:2000], allowed_mentions=discord.AllowedMentions.none()
        )

    async def _react(self, ctx, msg, user_id: int) -> None:
        """Up/down reactions on a now playing post (personal ones, else the server's), counted for the boards."""
        if not ctx.guild or msg is None:
            return
        pair = await self.extras.reactions(ctx.guild.id, user_id)
        if not pair:
            return
        try:
            for emoji in pair:
                await msg.add_reaction(emoji)
        except (discord.Forbidden, discord.HTTPException):
            return  # no Add Reactions here, or an emoji bloob can't use
        await self.extras.record_post(msg.id, ctx.guild.id, user_id, *pair)

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent):
        if payload.guild_id and payload.user_id != self.bot.user.id:
            await self.extras.count_reaction(payload.message_id, str(payload.emoji), payload.user_id, 1)

    @commands.Cog.listener()
    async def on_raw_reaction_remove(self, payload: discord.RawReactionActionEvent):
        if payload.guild_id and payload.user_id != self.bot.user.id:
            await self.extras.count_reaction(payload.message_id, str(payload.emoji), payload.user_id, -1)

    async def _run(self, ctx: commands.Context, action):
        """Runs a command body and answers Last.fm's problems as warnings."""
        if not self.api.enabled:
            return await embeds.warn(ctx, "**Last.fm** isn't set up on bloob right now")
        await ctx.defer()
        try:
            return await action()
        except NotFound as e:
            return await embeds.warn(ctx, str(e) or "Not found on **Last.fm**")
        except LastfmError as e:
            return await embeds.warn(ctx, str(e))

    async def _who(self, ctx, member: discord.Member | None, *, update: bool = True):
        """The member (default: you), their account, library up to date when ``update``."""
        target = member or ctx.author
        acc = await self.library.account(target.id)
        if acc is None:
            raise NotLinked(
                "You haven't linked **Last.fm**. Use `/lastfm account login`"
                if target.id == ctx.author.id
                else f"{target.mention} hasn't linked **Last.fm**"
            )
        return target, (await self.library.ready(target.id) if update else acc)

    async def _now(self, username: str) -> dict | None:
        """Their song playing now, or the last one."""
        data = await self.api.recent(username, limit=2)
        tracks = as_list(data.get("track"))
        return tracks[0] if tracks else None

    def _author(self, embed: discord.Embed, title: str, member: discord.abc.User, username: str) -> discord.Embed:
        embed.set_author(name=f"{title} · {username}", icon_url=member.display_avatar.url, url=profile_url(username))
        return embed

    async def _pages(self, ctx, title: str, member, username: str, lines: list[str], footer: str = ""):
        color = await self._color(ctx)
        pages = []
        for i in range(0, max(len(lines), 1), PER_PAGE):
            e = discord.Embed(description="\n".join(lines[i : i + PER_PAGE]) or "Nothing here yet", color=color)
            self._author(e, title, member, username)
            count = (len(lines) - 1) // PER_PAGE + 1
            e.set_footer(
                text=" · ".join(x for x in (footer, f"Page {i // PER_PAGE + 1}/{count}" if count > 1 else "") if x)
            )
            pages.append(e)
        return await embeds.index(ctx, pages)

    # ---- /lastfm ------------------------------------------------------------

    @hybrid.group(
        name="lastfm",
        description="Your Last.fm stats: now playing, top lists, plays and more",
        syntax="/lastfm (subcommand)",
        example="/lastfm now",
        invoke_without_command=True,
        permission="none",
        bot="none",
    )
    async def lastfm(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="lastfm")

    # ---- account ------------------------------------------------------------

    @lastfm.group(
        name="account",
        description="Link, update or view a Last.fm account",
        syntax="/lastfm account (subcommand)",
        example="/lastfm account login",
        invoke_without_command=True,
        permission="none",
        bot="none",
    )
    async def account(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="lastfm account")

    @account.command(
        name="login",
        description="Log in and authenticate bloob to use your account",
        syntax="/lastfm account login",
        example="/lastfm account login",
        permission="none",
        bot="none",
    )
    async def account_login(self, ctx: commands.Context):
        if not self.api.enabled:
            return await embeds.warn(ctx, "**Last.fm** isn't set up on bloob right now")
        # private: whoever approves the link first would link their own Last.fm
        await ctx.defer(ephemeral=True)
        uid = ctx.author.id
        # with a bloob.lol account the site keeps the login too (status, scrobbles from bloob's music)
        try:
            url = await self.site.lastfm_start(uid) if self.site.enabled else None
            finish = lambda: self.site.lastfm_finish(uid)  # noqa: E731
        except SiteNotLinked:
            url = None
        except SiteError as e:
            return await embeds.warn(ctx, str(e))
        if url is None:
            try:
                token = await self.api.token()
            except LastfmError as e:
                return await embeds.warn(ctx, str(e))
            url = self.api.approve_url(token)
            finish = lambda: self.api.session_name(token)  # noqa: E731
        await ctx.send(
            view=LastfmLoginView(
                self,
                uid,
                url,
                finish,
                "Open **Last.fm**, press **Yes, allow access**, then come back and press **Done**",
                await self._color(ctx),
            ),
            ephemeral=True,
        )

    @account.command(
        name="logout",
        description="Disconnect your Last.fm account from bloob",
        syntax="/lastfm account logout",
        example="/lastfm account logout",
        permission="none",
        bot="none",
    )
    async def account_logout(self, ctx: commands.Context):
        if await self.library.username(ctx.author.id) is None:
            return await embeds.warn(ctx, "You haven't linked **Last.fm**")
        if self.site.enabled:
            try:
                await self.site.lastfm_disconnect(ctx.author.id)
            except (SiteError, SiteNotLinked):
                pass
        await self.library.unlink(ctx.author.id)
        return await embeds.success(ctx, "Unlinked your **Last.fm** account")

    @account.command(
        name="update",
        description="Update your Last.fm library and claim crowns",
        syntax="/lastfm account update (full)",
        example="/lastfm account update",
        permission="none",
        bot="none",
    )
    @app_commands.describe(
        full="Save your whole library again from Last.fm (slower)",
        claim_crowns="Take every crown you lead in this server",
    )
    @commands.cooldown(1, 30, commands.BucketType.user)
    async def account_update(self, ctx: commands.Context, full: bool = False, claim_crowns: bool = False):
        async def body():
            acc = (await self._who(ctx, None, update=False))[1]
            if full or acc.indexed_at is None:
                counts = await self.library.index(acc)
                text_ = (
                    f"Saved your library: **{plural(counts['artists'], 'artist')}**, "
                    f"**{plural(counts['albums'], 'album')}** and **{plural(counts['tracks'], 'track')}**"
                )
            else:
                new = await self.library.update(acc)
                text_ = f"Added **{plural(new, 'new play')}** to your library" if new else "Your library is up to date"
            if claim_crowns and ctx.guild:
                got = await self.crowns.claim(ctx.guild.id, ctx.author.id, await self._members(ctx))
                text_ += f", and claimed **{plural(got, 'crown')}**" if got else ". No new crowns to claim"
            return await embeds.success(ctx, text_)

        return await self._run(ctx, body)

    @account.command(
        name="whois",
        description="View Last.fm profile information",
        syntax="/lastfm account whois (member) (username)",
        example="/lastfm account whois @user",
        permission="none",
        bot="none",
    )
    @app_commands.describe(member="Whose profile (defaults to you)", username="Any Last.fm username instead")
    async def account_whois(self, ctx: commands.Context, member: discord.Member = None, username: str = None):
        async def body():
            target = member or ctx.author
            name = username or (await self._who(ctx, member, update=False))[1].username
            info = await self.api.user(name)
            reg = int((info.get("registered") or {}).get("unixtime") or 0)
            e = discord.Embed(title=md(info.get("name") or name), url=info.get("url"), color=await self._color(ctx))
            if info.get("realname"):
                e.description = md(info["realname"])
            e.add_field(name="Scrobbles", value=f"{int(info.get('playcount') or 0):,}")
            e.add_field(name="Artists", value=f"{int(info.get('artist_count') or 0):,}")
            e.add_field(name="Albums", value=f"{int(info.get('album_count') or 0):,}")
            e.add_field(name="Tracks", value=f"{int(info.get('track_count') or 0):,}")
            if reg:
                e.add_field(name="Since", value=f"<t:{reg}:D>")
            if info.get("country") and info["country"] != "None":
                e.add_field(name="Country", value=md(info["country"]))
            if not username:
                top = await self.library.top_artist(target.id)
                if top:
                    e.add_field(name="Top artist", value=f"**{md(top['name'])}** · {plural(top['plays'], 'play')}")
            if pic := image(info.get("image")):
                e.set_thumbnail(url=pic)
            return await ctx.send(**card(e))

        return await self._run(ctx, body)

    # ---- now / recent ----------------------------------------------------------

    @lastfm.command(
        name="now",
        description="Show your current song playing from Last.fm",
        syntax="/lastfm now (member)",
        example="/lastfm now @user",
        permission="none",
        bot="none",
    )
    @app_commands.describe(member="Whose song (defaults to you)")
    async def now(self, ctx: commands.Context, member: discord.Member = None):
        async def body():
            target, acc = await self._who(ctx, member)
            data = await self.api.recent(acc.username, limit=2)
            tracks = as_list(data.get("track"))
            if not tracks:
                return await embeds.warn(ctx, f"**{md(acc.username)}** hasn't scrobbled anything yet")
            t = tracks[0]
            playing = (t.get("@attr") or {}).get("nowplaying") == "true"
            artist, album, name = text(t.get("artist")), text(t.get("album")), t.get("name") or ""
            artist_url = (t.get("artist") or {}).get("url") if isinstance(t.get("artist"), dict) else ""
            cover = (await self.extras.artwork(artist, album) if album else None) or image(t.get("image"))
            track_plays = await self.library.plays("lastfm_tracks", target.id, key(artist, name)) or 0
            artist_plays = await self.library.plays("lastfm_artists", target.id, key(artist)) or 0
            color = await self.extras.color(target.id) or await self._color(ctx)

            layout = await self.extras.layout(target.id)
            if layout:
                msg = await self._send_layout(
                    ctx,
                    layout,
                    {
                        "{track.name}": name,
                        "{track.url}": t.get("url") or "",
                        "{track.plays}": f"{track_plays:,}",
                        "{artist.name}": artist,
                        "{artist.url}": artist_url or "",
                        "{artist.plays}": f"{artist_plays:,}",
                        "{album.name}": album,
                        "{album.cover}": cover or "",
                        "{lastfm.name}": acc.username,
                        "{lastfm.url}": profile_url(acc.username),
                        "{lastfm.scrobbles}": f"{acc.playcount:,}",
                        "{lastfm.status}": "Now playing" if playing else "Last played",
                    },
                )
            else:
                e = discord.Embed(color=color)
                self._author(e, "Now playing" if playing else "Last played", target, acc.username)
                e.description = f"**{link(name, t.get('url') or '')}**\nby **{link(artist, artist_url or '')}**"
                if album:
                    e.description += f" · *{md(album)}*"
                if len(tracks) > 1 and playing:
                    p = tracks[1]
                    e.description += f"\n\n-# Previous: {md(p.get('name') or '')} by {md(text(p.get('artist')))}"
                if cover:
                    e.set_thumbnail(url=cover)
                e.set_footer(
                    text=f"{plural(track_plays, 'play')} · {plural(artist_plays, 'artist play')} · "
                    f"{plural(acc.playcount, 'scrobble')}"
                )
                msg = await ctx.send(**card(e))
            await self._react(ctx, msg, target.id)
            return msg

        return await self._run(ctx, body)

    @hybrid.command(
        name="fm",
        description="Show your current song playing from Last.fm",
        syntax="/fm (member)",
        example="/fm @user",
        permission="none",
        bot="none",
    )
    @app_commands.describe(member="Whose song (defaults to you)")
    async def fm(self, ctx: commands.Context, member: discord.Member = None):
        """The quick one: the same card as /lastfm now."""
        return await self.now.callback(self, ctx, member)

    @lastfm.command(
        name="recent",
        description="View your recent tracks",
        syntax="/lastfm recent (member)",
        example="/lastfm recent @user",
        permission="none",
        bot="none",
    )
    @app_commands.describe(member="Whose tracks (defaults to you)")
    async def recent(self, ctx: commands.Context, member: discord.Member = None):
        async def body():
            target, acc = await self._who(ctx, member, update=False)
            data = await self.api.recent(acc.username, limit=50)
            lines = []
            for t in as_list(data.get("track")):
                uts = (t.get("date") or {}).get("uts")
                when = f"<t:{uts}:R>" if uts else "now playing"
                lines.append(
                    f"**{link(t.get('name') or '', t.get('url') or '')}** by {md(text(t.get('artist')))} · {when}"
                )
            total = int((data.get("@attr") or {}).get("total") or 0)
            return await self._pages(ctx, "Recent tracks", target, acc.username, lines, plural(total, "scrobble"))

        return await self._run(ctx, body)

    # ---- top ---------------------------------------------------------------------

    @lastfm.group(
        name="top",
        description="Your most listened artists, albums and tracks",
        syntax="/lastfm top (subcommand)",
        example="/lastfm top artists",
        invoke_without_command=True,
        permission="none",
        bot="none",
    )
    async def top(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="lastfm top")

    async def _top(self, ctx, kind: str, member, period: str):
        async def body():
            target, acc = await self._who(ctx, member, update=False)
            data = await self.api.top(kind, acc.username, period, limit=50)
            lines = []
            for i, it in enumerate(as_list(data.get(kind[:-1])), 1):
                plays = plural(int(it.get("playcount") or 0), "play")
                by = f" by {md(text(it.get('artist')))}" if kind != "artists" else ""
                lines.append(f"`{i}.` **{link(it.get('name') or '', it.get('url') or '')}**{by} · {plays}")
            title = f"Top {kind} · {PERIODS[period]}"
            return await self._pages(ctx, title, target, acc.username, lines)

        return await self._run(ctx, body)

    @top.command(
        name="artists",
        description="View your most listened to artists",
        syntax="/lastfm top artists (member) (period)",
        example="/lastfm top artists @user",
        permission="none",
        bot="none",
    )
    @app_commands.describe(member="Whose list (defaults to you)", period="How far back (defaults to all time)")
    @app_commands.choices(period=PERIOD_CHOICES)
    async def top_artists(self, ctx: commands.Context, member: discord.Member = None, period: str = "overall"):
        return await self._top(ctx, "artists", member, period)

    @top.command(
        name="albums",
        description="View your most listened to albums",
        syntax="/lastfm top albums (member) (period)",
        example="/lastfm top albums @user",
        permission="none",
        bot="none",
    )
    @app_commands.describe(member="Whose list (defaults to you)", period="How far back (defaults to all time)")
    @app_commands.choices(period=PERIOD_CHOICES)
    async def top_albums(self, ctx: commands.Context, member: discord.Member = None, period: str = "overall"):
        return await self._top(ctx, "albums", member, period)

    @top.command(
        name="tracks",
        description="View your most listened to tracks",
        syntax="/lastfm top tracks (member) (period)",
        example="/lastfm top tracks @user",
        permission="none",
        bot="none",
    )
    @app_commands.describe(member="Whose list (defaults to you)", period="How far back (defaults to all time)")
    @app_commands.choices(period=PERIOD_CHOICES)
    async def top_tracks(self, ctx: commands.Context, member: discord.Member = None, period: str = "overall"):
        return await self._top(ctx, "tracks", member, period)

    async def _ten(self, ctx, kind: str, artist: str | None, member, period: str):
        async def body():
            target, acc = await self._who(ctx, member)
            name = artist
            if not name:
                t = await self._now(acc.username)
                name = text(t.get("artist")) if t else ""
            if not name:
                return await embeds.warn(ctx, "Give an **artist**")
            info = await self.api.artist(name)
            name = info.get("name") or name
            if period == "overall":
                rows = await self.library.top_for_artist(f"lastfm_{kind}", target.id, name)
                items = [(r["name"], r["plays"]) for r in rows]
            else:
                data = await self.api.top(kind, acc.username, period, limit=1000)
                items = [
                    (it.get("name") or "", int(it.get("playcount") or 0))
                    for it in as_list(data.get(kind[:-1]))
                    if text(it.get("artist")).lower() == name.lower()
                ][:10]
            if not items:
                return await embeds.warn(ctx, f"No **{kind}** by **{md(name)}** in {PERIODS[period]}")
            lines = [f"`{i}.` **{md(n)}** · {plural(p, 'play')}" for i, (n, p) in enumerate(items, 1)]
            e = discord.Embed(description="\n".join(lines), color=await self._color(ctx))
            self._author(e, f"Top {kind} by {name}", target, acc.username)
            e.set_footer(text=PERIODS[period].capitalize())
            if pic := image(info.get("image")):
                e.set_thumbnail(url=pic)
            return await ctx.send(**card(e))

        return await self._run(ctx, body)

    @top.command(
        name="tenalbums",
        description="View your top ten albums for an artist",
        syntax="/lastfm top tenalbums (artist) (member) (period)",
        example="/lastfm top tenalbums Drake",
        permission="none",
        bot="none",
    )
    @app_commands.describe(
        artist="The artist (defaults to the one you're playing)",
        member="Whose list (defaults to you)",
        period="How far back (defaults to all time)",
    )
    @app_commands.choices(period=PERIOD_CHOICES)
    async def top_tenalbums(
        self, ctx: commands.Context, artist: str = None, member: discord.Member = None, period: str = "overall"
    ):
        return await self._ten(ctx, "albums", artist, member, period)

    @top.command(
        name="tentracks",
        description="View your top ten tracks for an artist",
        syntax="/lastfm top tentracks (artist) (member) (period)",
        example="/lastfm top tentracks Drake",
        permission="none",
        bot="none",
    )
    @app_commands.describe(
        artist="The artist (defaults to the one you're playing)",
        member="Whose list (defaults to you)",
        period="How far back (defaults to all time)",
    )
    @app_commands.choices(period=PERIOD_CHOICES)
    async def top_tentracks(
        self, ctx: commands.Context, artist: str = None, member: discord.Member = None, period: str = "overall"
    ):
        return await self._ten(ctx, "tracks", artist, member, period)

    # ---- plays ---------------------------------------------------------------------

    @lastfm.group(
        name="plays",
        description="How many times you've played something",
        syntax="/lastfm plays (subcommand)",
        example="/lastfm plays artist",
        invoke_without_command=True,
        permission="none",
        bot="none",
    )
    async def plays(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="lastfm plays")

    async def _resolve(self, kind: str, username: str, name: str | None, artist: str | None) -> tuple[str, str]:
        """(artist, name) from what was typed, a search, or the song they're playing."""
        if not name:
            t = await self._now(username)
            if not t:
                raise NotFound("Give a name: there's nothing playing")
            return text(t.get("artist")), (text(t.get("album")) if kind == "album" else t.get("name") or "")
        if not artist:
            hit = await self.api.search(kind, name)
            if not hit:
                raise NotFound(f"Couldn't find that {kind} on **Last.fm**")
            return text(hit.get("artist")), hit.get("name") or name
        return artist, name

    def _plays_embed(self, color, member, username, title: str, line: str, pic: str = "") -> discord.Embed:
        e = discord.Embed(description=line, color=color)
        self._author(e, title, member, username)
        if pic:
            e.set_thumbnail(url=pic)
        return e

    @plays.command(
        name="artist",
        description="Check how many plays you have for an artist",
        syntax="/lastfm plays artist (artist) (member)",
        example="/lastfm plays artist Drake",
        permission="none",
        bot="none",
    )
    @app_commands.describe(
        artist="The artist (defaults to the one you're playing)", member="Whose plays (defaults to you)"
    )
    async def plays_artist(self, ctx: commands.Context, artist: str = None, member: discord.Member = None):
        async def body():
            target, acc = await self._who(ctx, member)
            name = artist or text((await self._now(acc.username) or {}).get("artist"))
            if not name:
                raise NotFound("Give an artist: there's nothing playing")
            info = await self.api.artist(name, acc.username)
            name = info.get("name") or name
            plays = await self.library.plays("lastfm_artists", target.id, key(name))
            if plays is None:
                plays = int((info.get("stats") or {}).get("userplaycount") or 0)
            line = f"**{md(acc.username)}** has **{plural(plays, 'play')}** for **{link(name, info.get('url') or '')}**"
            return await ctx.send(
                **card(self._plays_embed(await self._color(ctx), target, acc.username, "Artist plays", line))
            )

        return await self._run(ctx, body)

    @plays.command(
        name="album",
        description="Check how many plays you have for an album",
        syntax="/lastfm plays album (album) (artist) (member)",
        example="/lastfm plays album Views Drake",
        permission="none",
        bot="none",
    )
    @app_commands.describe(
        album="The album (defaults to the one you're playing)",
        artist="Its artist (found for you if left out)",
        member="Whose plays (defaults to you)",
    )
    async def plays_album(
        self, ctx: commands.Context, album: str = None, artist: str = None, member: discord.Member = None
    ):
        async def body():
            target, acc = await self._who(ctx, member)
            a, name = await self._resolve("album", acc.username, album, artist)
            if not name:
                raise NotFound("That song has no album on **Last.fm**")
            info = await self.api.album(a, name, acc.username)
            a, name = text(info.get("artist")) or a, info.get("name") or name
            plays = await self.library.plays("lastfm_albums", target.id, key(a, name))
            if plays is None:
                plays = int(info.get("userplaycount") or 0)
            line = (
                f"**{md(acc.username)}** has **{plural(plays, 'play')}** for "
                f"**{link(name, info.get('url') or '')}** by **{md(a)}**"
            )
            e = self._plays_embed(
                await self._color(ctx), target, acc.username, "Album plays", line, image(info.get("image"))
            )
            return await ctx.send(**card(e))

        return await self._run(ctx, body)

    @plays.command(
        name="track",
        description="Check how many plays you have for a track",
        syntax="/lastfm plays track (track) (artist) (member)",
        example="/lastfm plays track Hotline Bling Drake",
        permission="none",
        bot="none",
    )
    @app_commands.describe(
        track="The track (defaults to the one you're playing)",
        artist="Its artist (found for you if left out)",
        member="Whose plays (defaults to you)",
    )
    async def plays_track(
        self, ctx: commands.Context, track: str = None, artist: str = None, member: discord.Member = None
    ):
        async def body():
            target, acc = await self._who(ctx, member)
            a, name = await self._resolve("track", acc.username, track, artist)
            info = await self.api.track(a, name, acc.username)
            a, name = text(info.get("artist")) or a, info.get("name") or name
            plays = await self.library.plays("lastfm_tracks", target.id, key(a, name))
            if plays is None:
                plays = int(info.get("userplaycount") or 0)
            line = (
                f"**{md(acc.username)}** has **{plural(plays, 'play')}** for "
                f"**{link(name, info.get('url') or '')}** by **{md(a)}**"
            )
            pic = image((info.get("album") or {}).get("image"))
            e = self._plays_embed(await self._color(ctx), target, acc.username, "Track plays", line, pic)
            return await ctx.send(**card(e))

        return await self._run(ctx, body)

    @plays.command(
        name="all",
        description="Check your plays for every song on an album",
        syntax="/lastfm plays all (album) (artist) (member)",
        example="/lastfm plays all Views Drake",
        permission="none",
        bot="none",
    )
    @app_commands.describe(
        album="The album (defaults to the one you're playing)",
        artist="Its artist (found for you if left out)",
        member="Whose plays (defaults to you)",
    )
    async def plays_all(
        self, ctx: commands.Context, album: str = None, artist: str = None, member: discord.Member = None
    ):
        async def body():
            target, acc = await self._who(ctx, member)
            a, name = await self._resolve("album", acc.username, album, artist)
            if not name:
                raise NotFound("That song has no album on **Last.fm**")
            info = await self.api.album(a, name, acc.username)
            a, name = text(info.get("artist")) or a, info.get("name") or name
            songs = as_list((info.get("tracks") or {}).get("track"))
            if not songs:
                return await embeds.warn(ctx, f"**Last.fm** has no track list for **{md(name)}**")
            lines, total = [], 0
            for i, s in enumerate(songs, 1):
                n = await self.library.plays("lastfm_tracks", target.id, key(a, s.get("name") or "")) or 0
                total += n
                lines.append(f"`{i}.` **{md(s.get('name') or '')}** · {plural(n, 'play')}")
            pages = []
            color = await self._color(ctx)
            for i in range(0, len(lines), 15):
                e = discord.Embed(description="\n".join(lines[i : i + 15]), color=color)
                self._author(e, f"{name} by {a}", target, acc.username)
                e.set_footer(text=f"{plural(total, 'play')} on this album")
                if pic := image(info.get("image")):
                    e.set_thumbnail(url=pic)
                pages.append(e)
            return await embeds.index(ctx, pages)

        return await self._run(ctx, body)

    @plays.command(
        name="total",
        description="View your total Last.fm scrobbles",
        syntax="/lastfm plays total (member)",
        example="/lastfm plays total @user",
        permission="none",
        bot="none",
    )
    @app_commands.describe(member="Whose scrobbles (defaults to you)")
    async def plays_total(self, ctx: commands.Context, member: discord.Member = None):
        async def body():
            target, acc = await self._who(ctx, member)
            line = f"**{md(acc.username)}** has **{plural(acc.playcount, 'scrobble')}**"
            if acc.registered_at:
                days = max(1, (datetime.now(UTC) - acc.registered_at).days)
                line += f" since <t:{int(acc.registered_at.timestamp())}:D>, about **{acc.playcount // days:,}** a day"
            return await ctx.send(
                **card(self._plays_embed(await self._color(ctx), target, acc.username, "Scrobbles", line))
            )

        return await self._run(ctx, body)

    # ---- whoknows / global ---------------------------------------------------------

    async def _members(self, ctx) -> set[int]:
        """The server's members who show on whoknows and can hold crowns (not bots, not hidden)."""
        if not ctx.guild:
            return set()
        hidden = await self.extras.hidden(ctx.guild.id)
        return {m.id for m in ctx.guild.members if not m.bot and m.id not in hidden}

    async def _listeners(self, table: str, k: str, members: set[int] | None, limit: int = 250):
        """(user id, Last.fm username, plays) for one artist / album / track, most first."""
        if members is None:
            return await self.bot.pg.fetch(
                f"""SELECT t.user_id, u.username, t.plays FROM {table} t JOIN lastfm_users u USING (user_id)
                    WHERE t.key = $1 AND t.plays > 0 ORDER BY t.plays DESC LIMIT $2""",
                k,
                limit,
            )
        return await self.bot.pg.fetch(
            f"""SELECT t.user_id, u.username, t.plays FROM {table} t JOIN lastfm_users u USING (user_id)
                WHERE t.key = $1 AND t.plays > 0 AND t.user_id = ANY($2::bigint[]) ORDER BY t.plays DESC LIMIT $3""",
            k,
            list(members),
            limit,
        )

    async def _whoknows(self, ctx, kind: str, name: str | None, artist: str | None, *, everywhere: bool = False):
        """Who knows an artist / album / track, in this server or everywhere (global)."""

        async def body():
            if not everywhere and not ctx.guild:
                return await embeds.warn(ctx, "Use this in a **server**")
            _, acc = await self._who(ctx, None)
            if kind == "artist":
                a = artist or text((await self._now(acc.username) or {}).get("artist"))
                if not a:
                    raise NotFound("Give an artist: there's nothing playing")
                info = await self.api.artist(a)
                a = info.get("name") or a
                title, k, table, pic = a, key(a), "lastfm_artists", image(info.get("image"))
            else:
                a, n = await self._resolve(kind, acc.username, name, artist)
                if not n:
                    raise NotFound("That song has no album on **Last.fm**")
                info = await (self.api.album(a, n) if kind == "album" else self.api.track(a, n))
                a, n = text(info.get("artist")) or a, info.get("name") or n
                title, k = f"{n} by {a}", key(a, n)
                table = "lastfm_albums" if kind == "album" else "lastfm_tracks"
                pic = image(info.get("image") if kind == "album" else (info.get("album") or {}).get("image"))
            members = None if everywhere else await self._members(ctx)
            rows = await self._listeners(table, k, members)

            crown = None
            if kind == "artist" and not everywhere:
                crown = await self.crowns.check(ctx.guild.id, a, [(r["user_id"], r["plays"]) for r in rows], members)

            lines = []
            for i, r in enumerate(rows, 1):
                if everywhere:
                    who = link(r["username"], profile_url(r["username"]))
                else:
                    m = ctx.guild.get_member(r["user_id"])
                    who = link(m.name if m else r["username"], profile_url(r["username"]))
                mark = "👑" if crown and crown.holder == r["user_id"] else f"`{i}.`"
                line = f"{mark} {who} · **{r['plays']:,}** plays"
                lines.append(f"**{line}**" if r["user_id"] == ctx.author.id else line)
            if not lines:
                where = "anyone on bloob" if everywhere else "anyone here"
                return await embeds.warn(ctx, f"No plays for **{md(title)}** from {where} yet")

            total = sum(r["plays"] for r in rows)
            footer = f"{plural(len(rows), 'listener')} · {plural(total, 'play')} · {total // len(rows):,} average"
            note = ""
            if crown and crown.stolen_from:
                old = ctx.guild.get_member(crown.stolen_from)
                note = (
                    f"👑 Crown stolen by **{md(ctx.guild.get_member(crown.holder).name)}**! "
                    f"Previous owner: **{md(old.name if old else 'someone')}** with {plural(crown.stolen_plays, 'play')}"
                )
            elif crown and crown.claimed:
                note = f"👑 Crown claimed by **{md(ctx.guild.get_member(crown.holder).name)}**!"

            color = await self._color(ctx)
            where = "on bloob" if everywhere else f"in {ctx.guild.name}"
            pages = []
            for i in range(0, len(lines), 15):
                desc = "\n".join(lines[i : i + 15])
                if note:
                    desc += f"\n\n{note}"
                e = discord.Embed(title=f"Who knows {md(title)} {md(where)}", description=desc, color=color)
                if pic:
                    e.set_thumbnail(url=pic)
                pages_n = (len(lines) - 1) // 15 + 1
                e.set_footer(text=footer + (f" · Page {i // 15 + 1}/{pages_n}" if pages_n > 1 else ""))
                pages.append(e)
            return await embeds.index(ctx, pages)

        return await self._run(ctx, body)

    @lastfm.group(
        name="whoknows",
        description="Who listens to an artist, album or track the most in this server",
        syntax="/lastfm whoknows (subcommand)",
        example="/lastfm whoknows artist",
        invoke_without_command=True,
        permission="none",
        bot="none",
    )
    async def whoknows(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="lastfm whoknows")

    @whoknows.command(
        name="artist",
        description="View the top listeners for an artist",
        syntax="/lastfm whoknows artist (artist)",
        example="/lastfm whoknows artist Drake",
        permission="none",
        bot="none",
    )
    @app_commands.describe(artist="The artist (defaults to the one you're playing)")
    async def whoknows_artist(self, ctx: commands.Context, *, artist: str = None):
        return await self._whoknows(ctx, "artist", None, artist)

    @whoknows.command(
        name="album",
        description="View the top listeners for an album by an artist",
        syntax="/lastfm whoknows album (album) (artist)",
        example="/lastfm whoknows album Views Drake",
        permission="none",
        bot="none",
    )
    @app_commands.describe(
        album="The album (defaults to the one you're playing)", artist="Its artist (found for you if left out)"
    )
    async def whoknows_album(self, ctx: commands.Context, album: str = None, artist: str = None):
        return await self._whoknows(ctx, "album", album, artist)

    @whoknows.command(
        name="track",
        description="View the top listeners for a song by an artist",
        syntax="/lastfm whoknows track (track) (artist)",
        example="/lastfm whoknows track Hotline Bling Drake",
        permission="none",
        bot="none",
    )
    @app_commands.describe(
        track="The track (defaults to the one you're playing)", artist="Its artist (found for you if left out)"
    )
    async def whoknows_track(self, ctx: commands.Context, track: str = None, artist: str = None):
        return await self._whoknows(ctx, "track", track, artist)

    @lastfm.group(
        name="global",
        description="Who listens to an artist, album or track the most on bloob",
        syntax="/lastfm global (subcommand)",
        example="/lastfm global whoknows",
        invoke_without_command=True,
        permission="none",
        bot="none",
    )
    async def global_(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="lastfm global")

    @global_.command(
        name="whoknows",
        description="View the top Last.fm listeners for an artist globally",
        syntax="/lastfm global whoknows (artist)",
        example="/lastfm global whoknows Drake",
        permission="none",
        bot="none",
    )
    @app_commands.describe(artist="The artist (defaults to the one you're playing)")
    async def global_whoknows(self, ctx: commands.Context, *, artist: str = None):
        return await self._whoknows(ctx, "artist", None, artist, everywhere=True)

    @global_.command(
        name="whoknowsalbum",
        description="View the top Last.fm listeners for an album globally",
        syntax="/lastfm global whoknowsalbum (album) (artist)",
        example="/lastfm global whoknowsalbum Views Drake",
        permission="none",
        bot="none",
    )
    @app_commands.describe(
        album="The album (defaults to the one you're playing)", artist="Its artist (found for you if left out)"
    )
    async def global_whoknowsalbum(self, ctx: commands.Context, album: str = None, artist: str = None):
        return await self._whoknows(ctx, "album", album, artist, everywhere=True)

    @global_.command(
        name="whoknowstrack",
        description="View the top Last.fm listeners for a track globally",
        syntax="/lastfm global whoknowstrack (track) (artist)",
        example="/lastfm global whoknowstrack Hotline Bling Drake",
        permission="none",
        bot="none",
    )
    @app_commands.describe(
        track="The track (defaults to the one you're playing)", artist="Its artist (found for you if left out)"
    )
    async def global_whoknowstrack(self, ctx: commands.Context, track: str = None, artist: str = None):
        return await self._whoknows(ctx, "track", track, artist, everywhere=True)

    # ---- board (crowns) ---------------------------------------------------------------

    @lastfm.group(
        name="board",
        description="Crowns in this server",
        syntax="/lastfm board (subcommand)",
        example="/lastfm board crowns",
        invoke_without_command=True,
        permission="none",
        bot="none",
    )
    async def board(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="lastfm board")

    @board.command(
        name="crowns",
        description="View a list of your crowns",
        syntax="/lastfm board crowns (member)",
        example="/lastfm board crowns @user",
        permission="none",
        bot="none",
    )
    @app_commands.describe(member="Whose crowns (defaults to you)")
    async def board_crowns(self, ctx: commands.Context, member: discord.Member = None):
        async def body():
            if not ctx.guild:
                return await embeds.warn(ctx, "Use this in a **server**")
            target, acc = await self._who(ctx, member, update=False)
            rows = await self.crowns.of(ctx.guild.id, target.id)
            if not rows:
                who = "You don't" if target.id == ctx.author.id else f"{target.mention} doesn't"
                return await embeds.warn(
                    ctx, f"{who} have any **crowns** here yet. Get one with `/lastfm whoknows artist`"
                )
            lines = [f"`{i}.` **{md(r['artist'])}** · {plural(r['plays'], 'play')}" for i, r in enumerate(rows, 1)]
            return await self._pages(ctx, "Crowns", target, acc.username, lines, plural(len(rows), "crown"))

        return await self._run(ctx, body)

    @board.command(
        name="mostcrowns",
        description="View a list of members with the most crowns",
        syntax="/lastfm board mostcrowns",
        example="/lastfm board mostcrowns",
        permission="none",
        bot="none",
    )
    async def board_mostcrowns(self, ctx: commands.Context):
        async def body():
            if not ctx.guild:
                return await embeds.warn(ctx, "Use this in a **server**")
            rows = await self.crowns.most(ctx.guild.id, await self._members(ctx))
            if not rows:
                return await embeds.warn(ctx, "Nobody has a **crown** here yet. Get one with `/lastfm whoknows artist`")
            lines = []
            for i, r in enumerate(rows, 1):
                m = ctx.guild.get_member(r["user_id"])
                line = f"`{i}.` **{md(m.name if m else str(r['user_id']))}** · {plural(r['crowns'], 'crown')}"
                lines.append(f"**{line}**" if r["user_id"] == ctx.author.id else line)
            color = await self._color(ctx)
            pages = []
            for i in range(0, len(lines), PER_PAGE):
                e = discord.Embed(
                    title=f"Most crowns in {md(ctx.guild.name)}",
                    description="\n".join(lines[i : i + PER_PAGE]),
                    color=color,
                )
                pages.append(e)
            return await embeds.index(ctx, pages)

        return await self._run(ctx, body)

    # ---- board server / global (votes on now playing) -----------------------------------

    async def _scoreboard(self, ctx, everywhere: bool):
        async def body():
            if not everywhere and not ctx.guild:
                return await embeds.warn(ctx, "Use this in a **server**")
            rows = await self.extras.scoreboard(None if everywhere else ctx.guild.id)
            if not rows:
                return await embeds.warn(
                    ctx, "No votes yet. Set reactions with `/lastfm config react`, then vote on `/lastfm now` posts"
                )
            lines = []
            for i, r in enumerate(rows, 1):
                if everywhere:
                    name = await self.library.username(r["user_id"]) or "someone"
                else:
                    m = ctx.guild.get_member(r["user_id"])
                    name = m.name if m else "someone who left"
                line = f"`{i}.` **{md(name)}** · {r['up'] - r['down']:+,} ({r['up']:,} up, {r['down']:,} down)"
                lines.append(f"**{line}**" if r["user_id"] == ctx.author.id else line)
            color = await self._color(ctx)
            title = "Now playing votes on bloob" if everywhere else f"Now playing votes in {md(ctx.guild.name)}"
            pages = [
                discord.Embed(title=title, description="\n".join(lines[i : i + PER_PAGE]), color=color)
                for i in range(0, len(lines), PER_PAGE)
            ]
            return await embeds.index(ctx, pages)

        return await self._run(ctx, body)

    @board.command(
        name="server",
        description="View the Last.fm server scoreboard (reactions)",
        syntax="/lastfm board server",
        example="/lastfm board server",
        permission="none",
        bot="none",
    )
    async def board_server(self, ctx: commands.Context):
        return await self._scoreboard(ctx, False)

    @board.command(
        name="global",
        description="View the global Last.fm scoreboard (reactions)",
        syntax="/lastfm board global",
        example="/lastfm board global",
        permission="none",
        bot="none",
    )
    async def board_global(self, ctx: commands.Context):
        return await self._scoreboard(ctx, True)

    # ---- config ------------------------------------------------------------------------

    @lastfm.group(
        name="config",
        description="Your now playing colour, reactions and album artwork",
        syntax="/lastfm config (subcommand)",
        example="/lastfm config color #d51007",
        invoke_without_command=True,
        permission="none",
        bot="none",
    )
    async def config(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="lastfm config")

    @config.command(
        name="color",
        description="Set the color of your now playing",
        syntax="/lastfm config color (value)",
        example="/lastfm config color #d51007",
        permission="none",
        bot="none",
    )
    @app_commands.describe(value="A hex colour like #d51007 (leave empty to go back to the default)")
    async def config_color(self, ctx: commands.Context, value: str = None):
        if not value:
            await self.extras.set_user(ctx.author.id, lastfm_color=None)
            return await embeds.success(ctx, "Your now playing uses the **default colour** again")
        m = HEX.match(value.strip())
        if not m:
            return await embeds.warn(ctx, "Give a **hex colour** like `#d51007`")
        await self.extras.set_user(ctx.author.id, lastfm_color=f"#{m.group(1).lower()}")
        e = discord.Embed(
            description=f"Your now playing colour is now **#{m.group(1).lower()}**", color=int(m.group(1), 16)
        )
        return await ctx.send(**card(e))

    async def _set_reactions(self, ctx, upvote: str | None, downvote: str | None, server: bool):
        if not upvote and not downvote:
            if server:
                await self.bot.guildsdb.update(str(ctx.guild.id), lastfm_reactions=None)
            else:
                await self.extras.set_user(ctx.author.id, lastfm_reactions=None)
            return await embeds.success(ctx, "Removed the **now playing reactions**")
        if not (upvote and downvote):
            return await embeds.warn(ctx, "Give both an **upvote** and a **downvote** reaction")
        up, down = upvote.strip(), downvote.strip()
        if not (EMOJI.match(up) and EMOJI.match(down)) or up == down:
            return await embeds.warn(ctx, "Use two different **emojis**")
        pair = {"up": up, "down": down}
        if server:
            await self.bot.guildsdb.update(str(ctx.guild.id), lastfm_reactions=pair)
        else:
            await self.extras.set_user(ctx.author.id, lastfm_reactions=pair)
        who = "This server's" if server else "Your"
        return await embeds.success(ctx, f"{who} now playing posts get {up} and {down}")

    @config.command(
        name="react",
        description="Set server upvote and downvote reactions for Now Playing",
        syntax="/lastfm config react (upvote) (downvote)",
        example="/lastfm config react 🔥 🗑️",
        permission="manage_guild",
        bot="none",
    )
    @commands.guild_only()
    @app_commands.describe(upvote="The upvote emoji (leave both empty to remove)", downvote="The downvote emoji")
    async def config_react(self, ctx: commands.Context, upvote: str = None, downvote: str = None):
        return await self._set_reactions(ctx, upvote, downvote, True)

    @config.command(
        name="customreactions",
        description="Set personal upvote and downvote reactions for Now Playing",
        syntax="/lastfm config customreactions (upvote) (downvote)",
        example="/lastfm config customreactions 💖 💔",
        permission="none",
        bot="none",
    )
    @app_commands.describe(upvote="The upvote emoji (leave both empty to remove)", downvote="The downvote emoji")
    async def config_customreactions(self, ctx: commands.Context, upvote: str = None, downvote: str = None):
        return await self._set_reactions(ctx, upvote, downvote, False)

    @config.command(
        name="url",
        description="Submit your own artwork for an album cover",
        syntax="/lastfm config url (album) (link) (attachment) (remove)",
        example="/lastfm config url Views https://i.imgur.com/cover.png",
        permission="none",
        bot="none",
    )
    @app_commands.describe(
        album="The album (defaults to the one you're playing); add the artist after a dash if it's ambiguous",
        link="An https link to the picture",
        attachment="Or upload the picture",
        remove="Take back your artwork for this album",
    )
    async def config_url(
        self,
        ctx: commands.Context,
        album: str = None,
        link: str = None,
        attachment: discord.Attachment = None,
        remove: bool = False,
    ):
        async def body():
            _, acc = await self._who(ctx, None, update=False)
            name, artist = (album.rsplit(" - ", 1) + [None])[:2] if album else (None, None)
            a, n = await self._resolve("album", acc.username, name, artist)
            if not n:
                raise NotFound("That song has no album on **Last.fm**")
            info = await self.api.album(a, n)
            a, n = text(info.get("artist")) or a, info.get("name") or n
            if remove:
                gone = await self.extras.remove_artwork(a, n, ctx.author.id)
                if not gone:
                    return await embeds.warn(ctx, f"You haven't submitted artwork for **{md(n)}**")
                return await embeds.success(ctx, f"Removed your artwork for **{md(n)}**")
            url = (link or "").strip()
            if attachment is not None:
                if not (attachment.content_type or "").startswith("image/"):
                    return await embeds.warn(ctx, "Upload a **picture**")
                # Discord's attachment links expire, so the picture is kept on bloob.lol
                try:
                    url = await self.site.upload(ctx.author.id, await attachment.read())
                except SiteNotLinked:
                    return await embeds.warn(
                        ctx, "Uploads need a **[bloob.lol](https://bloob.lol)** account. Use a **link** instead"
                    )
                except SiteError as e:
                    return await embeds.warn(ctx, str(e))
            if not url.lower().startswith("https://"):
                return await embeds.warn(ctx, "Give an **https link** or upload a **picture**")
            await self.extras.submit_artwork(a, n, url, ctx.author.id)
            e = discord.Embed(
                description=f"Submitted your artwork for **{md(n)}** by **{md(a)}**. "
                "People can vote for it with `/lastfm vote`",
                color=await self._color(ctx),
            )
            e.set_thumbnail(url=url)
            return await ctx.send(**card(e))

        return await self._run(ctx, body)

    @lastfm.command(
        name="vote",
        description="Vote for submitted album artwork to display on the Now Playing command",
        syntax="/lastfm vote (album) (artist)",
        example="/lastfm vote Views Drake",
        permission="none",
        bot="none",
    )
    @app_commands.describe(
        album="The album (defaults to the one you're playing)", artist="Its artist (found for you if left out)"
    )
    async def vote(self, ctx: commands.Context, album: str = None, artist: str = None):
        async def body():
            _, acc = await self._who(ctx, None, update=False)
            a, n = await self._resolve("album", acc.username, album, artist)
            if not n:
                raise NotFound("That song has no album on **Last.fm**")
            info = await self.api.album(a, n)
            a, n = text(info.get("artist")) or a, info.get("name") or n
            arts = await self.extras.artworks(a, n)
            if not arts:
                return await embeds.warn(
                    ctx, f"No artwork submitted for **{md(n)}** yet. Add one with `/lastfm config url`"
                )
            view = ArtworkVoteView(self, ctx.author.id, key(a, n), n, a, arts, await self._color(ctx))
            view.message = await ctx.send(view=view, allowed_mentions=ALLOWED_MENTIONS)
            return view.message

        return await self._run(ctx, body)

    # ---- mode (custom now playing layout) ------------------------------------------------

    @lastfm.group(
        name="mode",
        description="Your own now playing layout",
        syntax="/lastfm mode (subcommand)",
        example="/lastfm mode set",
        invoke_without_command=True,
        permission="none",
        bot="none",
    )
    async def mode(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="lastfm mode")

    @mode.command(
        name="set",
        description="Write a custom layout for your Now Playing",
        syntax="/lastfm mode set (reply)",
        example="/lastfm mode set {lastfm.status}: {track.name} by {artist.name}",
        permission="none",
        bot="none",
    )
    @app_commands.describe(reply="Text, or an {embed} / {container} script, with variables like {track.name}")
    async def mode_set(self, ctx: commands.Context, *, reply: str):
        if len(reply) > 2000:
            return await embeds.warn(ctx, "Keep the layout under **2000** characters")
        await self.extras.set_user(ctx.author.id, lastfm_mode=reply)
        return await embeds.success(ctx, "Saved your **now playing layout**. Try it with `/lastfm now`")

    @mode.command(
        name="view",
        description="View your custom Now Playing layout",
        syntax="/lastfm mode view",
        example="/lastfm mode view",
        permission="none",
        bot="none",
    )
    async def mode_view(self, ctx: commands.Context):
        layout = await self.extras.layout(ctx.author.id)
        variables = " ".join(f"`{v}`" for v in LAYOUT_VARS)
        if not layout:
            return await embeds.info(
                ctx, f"You're using the **default** layout. Variables for `/lastfm mode set`: {variables}"
            )
        e = discord.Embed(description=f"```\n{layout[:3900]}\n```", color=await self._color(ctx))
        e.add_field(name="Variables", value=variables[:1024], inline=False)
        return await ctx.send(**card(e))

    @mode.command(
        name="clear",
        description="Reset your Now Playing layout to the default",
        syntax="/lastfm mode clear",
        example="/lastfm mode clear",
        permission="none",
        bot="none",
    )
    async def mode_clear(self, ctx: commands.Context):
        await self.extras.set_user(ctx.author.id, lastfm_mode=None)
        return await embeds.success(ctx, "Your now playing is back to the **default layout**")

    # ---- hide (from whoknows) ------------------------------------------------------------

    @lastfm.group(
        name="hide",
        description="Members kept off whoknows and crowns in this server",
        syntax="/lastfm hide (subcommand)",
        example="/lastfm hide add @user",
        invoke_without_command=True,
        permission="none",
        bot="none",
    )
    async def hide(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="lastfm hide")

    @hide.command(
        name="add",
        description="Hide a member from appearing on whoknows commands",
        syntax="/lastfm hide add (member)",
        example="/lastfm hide add @user",
        permission="manage_guild",
        bot="none",
    )
    @commands.guild_only()
    @app_commands.describe(member="Who to hide")
    async def hide_add(self, ctx: commands.Context, member: discord.Member):
        ids = await self.extras.hidden(ctx.guild.id)
        if member.id in ids:
            return await embeds.warn(ctx, f"{member.mention} is already hidden")
        await self.extras.set_hidden(ctx.guild.id, ids | {member.id})
        return await embeds.success(ctx, f"{member.mention} won't show on **whoknows** or hold **crowns** here")

    @hide.command(
        name="remove",
        description="Stop hiding a member from whoknows commands",
        syntax="/lastfm hide remove (member)",
        example="/lastfm hide remove @user",
        permission="manage_guild",
        bot="none",
    )
    @commands.guild_only()
    @app_commands.describe(member="Who to show again")
    async def hide_remove(self, ctx: commands.Context, member: discord.Member):
        ids = await self.extras.hidden(ctx.guild.id)
        if member.id not in ids:
            return await embeds.warn(ctx, f"{member.mention} isn't hidden")
        await self.extras.set_hidden(ctx.guild.id, ids - {member.id})
        return await embeds.success(ctx, f"{member.mention} shows on **whoknows** again")

    @hide.command(
        name="menu",
        description="Manage hidden members",
        syntax="/lastfm hide menu",
        example="/lastfm hide menu",
        permission="none",
        bot="none",
    )
    @commands.guild_only()
    async def hide_menu(self, ctx: commands.Context):
        ids = await self.extras.hidden(ctx.guild.id)
        can_edit = ctx.author.guild_permissions.manage_guild
        view = HiddenView(self, ctx.guild, ids, can_edit, await self._color(ctx))
        return await ctx.send(view=view, allowed_mentions=ALLOWED_MENTIONS, ephemeral=True)

    # ---- part 4: the rest ----------------------------------------------------------------

    async def _np(self, ctx, member, *, update: bool = False):
        """(member, account, song now or last) for commands about the current song."""
        target, acc = await self._who(ctx, member, update=update)
        t = await self._now(acc.username)
        if not t:
            raise NotFound(f"**{md(acc.username)}** hasn't scrobbled anything yet")
        return target, acc, t

    @lastfm.command(
        name="collage",
        description="View a collage of your most listened to albums",
        syntax="/lastfm collage (member) (size) (period)",
        example="/lastfm collage @user 4 1month",
        permission="none",
        bot="attach_files",
    )
    @app_commands.describe(
        member="Whose albums (defaults to you)", size="Grid size (defaults to 3x3)", period="How far back"
    )
    @app_commands.choices(
        size=[app_commands.Choice(name=f"{n}x{n}", value=n) for n in (3, 4, 5)],
        period=PERIOD_CHOICES,
    )
    @commands.cooldown(1, 10, commands.BucketType.user)
    async def collage(self, ctx: commands.Context, member: discord.Member = None, size: int = 3, period: str = "7day"):
        async def body():
            target, acc = await self._who(ctx, member, update=False)
            n = size if size in (3, 4, 5) else 3
            data = await self.api.top("albums", acc.username, period, limit=n * n)
            albums = [
                (f"{text(a.get('artist'))} - {a.get('name')}", image(a.get("image")))
                for a in as_list(data.get("album"))
            ]
            if not albums:
                return await embeds.warn(ctx, f"No albums in {PERIODS[period]}")
            jpeg = await draw_collage(n, albums)
            e = discord.Embed(color=await self._color(ctx))
            self._author(e, f"{n}x{n} albums · {PERIODS[period]}", target, acc.username)
            e.set_image(url="attachment://collage.jpg")
            return await ctx.send(**card(e), file=discord.File(io.BytesIO(jpeg), filename="collage.jpg"))

        return await self._run(ctx, body)

    @lastfm.command(
        name="taste",
        description="Compare your music taste between you and someone else",
        syntax="/lastfm taste (member) (period)",
        example="/lastfm taste @user",
        permission="none",
        bot="none",
    )
    @app_commands.describe(member="Who to compare with", period="How far back (defaults to all time)")
    @app_commands.choices(period=PERIOD_CHOICES)
    async def taste(self, ctx: commands.Context, member: discord.Member, period: str = "overall"):
        async def body():
            if member.id == ctx.author.id:
                return await embeds.warn(ctx, "Compare with **someone else**")
            _, mine = await self._who(ctx, None, update=False)
            _, theirs = await self._who(ctx, member, update=False)
            a, b = await asyncio.gather(
                self.api.top("artists", mine.username, period, limit=200),
                self.api.top("artists", theirs.username, period, limit=200),
            )

            def plays(data) -> dict[str, tuple[str, int]]:
                return {
                    (x.get("name") or "").lower(): (x.get("name") or "", int(x.get("playcount") or 0))
                    for x in as_list(data.get("artist"))
                }

            pa, pb = plays(a), plays(b)
            ta, tb = sum(v[1] for v in pa.values()) or 1, sum(v[1] for v in pb.values()) or 1
            shared = pa.keys() & pb.keys()
            # each shared artist adds the smaller of the two people's shares of their own listening
            score = round(min(100, sum(min(pa[k][1] / ta, pb[k][1] / tb) for k in shared) * 100))
            top = sorted(shared, key=lambda k: min(pa[k][1] / ta, pb[k][1] / tb), reverse=True)[:15]
            lines = [f"**{md(pa[k][0])}** · {pa[k][1]:,} vs {pb[k][1]:,}" for k in top]
            e = discord.Embed(
                title=f"{md(ctx.author.name)} and {md(member.name)}",
                description=(
                    f"**{score}%** taste match · {plural(len(shared), 'shared artist')}\n\n" + "\n".join(lines)
                )
                if lines
                else f"No shared artists in {PERIODS[period]}",
                color=await self._color(ctx),
            )
            e.set_footer(text=f"Top 200 artists · {PERIODS[period]}")
            return await ctx.send(**card(e))

        return await self._run(ctx, body)

    @lastfm.command(
        name="streak",
        description="View your current listening streak",
        syntax="/lastfm streak (member)",
        example="/lastfm streak @user",
        permission="none",
        bot="none",
    )
    @app_commands.describe(member="Whose streak (defaults to you)")
    async def streak(self, ctx: commands.Context, member: discord.Member = None):
        async def body():
            target, acc = await self._who(ctx, member, update=False)
            # plays in a row of the current artist, album and track (.fmbot), newest first
            first, counts, alive = None, {"artist": 0, "album": 0, "track": 0}, {"artist", "album", "track"}
            for page in range(1, 6):
                data = await self.api.recent(acc.username, limit=200, page=page)
                for t in as_list(data.get("track")):
                    now = {
                        "artist": key(text(t.get("artist"))),
                        "album": key(text(t.get("artist")), text(t.get("album"))),
                    }
                    now["track"] = key(text(t.get("artist")), t.get("name") or "")
                    if first is None:
                        first = (t, now)
                    for k in list(alive):
                        if now[k] == first[1][k] and (k != "album" or text(t.get("album"))):
                            counts[k] += 1
                        else:
                            alive.discard(k)
                    if not alive:
                        break
                if not alive or page >= int((data.get("@attr") or {}).get("totalPages") or 1):
                    break
            if first is None:
                return await embeds.warn(ctx, f"**{md(acc.username)}** hasn't scrobbled anything yet")
            t = first[0]
            lines = []
            if counts["artist"] > 1:
                lines.append(f"Artist: **{md(text(t.get('artist')))}** · {plural(counts['artist'], 'play')} in a row")
            if counts["album"] > 1:
                lines.append(f"Album: **{md(text(t.get('album')))}** · {plural(counts['album'], 'play')} in a row")
            if counts["track"] > 1:
                lines.append(f"Track: **{md(t.get('name') or '')}** · {plural(counts['track'], 'play')} in a row")
            e = discord.Embed(
                description="\n".join(lines) or "No streak right now: the last two plays are different artists",
                color=await self._color(ctx),
            )
            self._author(e, "Streak", target, acc.username)
            if cover := image(t.get("image")):
                e.set_thumbnail(url=cover)
            return await ctx.send(**card(e))

        return await self._run(ctx, body)

    @lastfm.command(
        name="score",
        description="View your Last.fm score and statistics",
        syntax="/lastfm score (member)",
        example="/lastfm score @user",
        permission="none",
        bot="none",
    )
    @app_commands.describe(member="Whose score (defaults to you)")
    async def score(self, ctx: commands.Context, member: discord.Member = None):
        async def body():
            target, acc = await self._who(ctx, member)
            info = await self.api.user(acc.username)
            # days in a row with plays, from the saved recent plays
            days = await self.bot.pg.fetch(
                "SELECT DISTINCT (played_at AT TIME ZONE 'UTC')::date AS d FROM lastfm_plays WHERE user_id = $1 ORDER BY d DESC",
                target.id,
            )
            streak, day = 0, datetime.now(UTC).date()
            for r in days:
                if r["d"] == day or (streak == 0 and r["d"] == day - timedelta(days=1)):
                    streak, day = streak + 1, r["d"] - timedelta(days=1)
                else:
                    break
            stats = {
                "Scrobbles": int(info.get("playcount") or 0),
                "Artists": int(info.get("artist_count") or 0),
                "Albums": int(info.get("album_count") or 0),
                "Tracks": int(info.get("track_count") or 0),
                "Day streak": streak,
            }
            weights = {"Scrobbles": 1, "Artists": 5, "Albums": 3, "Tracks": 2, "Day streak": 25}
            total = sum(stats[k] * weights[k] for k in stats)
            e = discord.Embed(description=f"**{total:,}** points", color=await self._color(ctx))
            self._author(e, "Score", target, acc.username)
            for k, v in stats.items():
                e.add_field(name=k, value=f"{v:,}")
            if pic := image(info.get("image")):
                e.set_thumbnail(url=pic)
            e.set_footer(text="Scrobbles ×1 · artists ×5 · albums ×3 · tracks ×2 · days in a row ×25")
            return await ctx.send(**card(e))

        return await self._run(ctx, body)

    @lastfm.command(
        name="overview",
        description="See your statistics for an artist",
        syntax="/lastfm overview (artist) (member)",
        example="/lastfm overview Drake",
        permission="none",
        bot="none",
    )
    @app_commands.describe(
        artist="The artist (defaults to the one you're playing)", member="Whose stats (defaults to you)"
    )
    async def overview(self, ctx: commands.Context, artist: str = None, member: discord.Member = None):
        async def body():
            target, acc = await self._who(ctx, member)
            name = artist or text((await self._now(acc.username) or {}).get("artist"))
            if not name:
                raise NotFound("Give an artist: there's nothing playing")
            info = await self.api.artist(name, acc.username)
            name = info.get("name") or name
            k = key(name)
            plays = await self.library.plays("lastfm_artists", target.id, k)
            if plays is None:
                plays = int((info.get("stats") or {}).get("userplaycount") or 0)
            rank = await self.bot.pg.fetchval(
                "SELECT count(*) + 1 FROM lastfm_artists WHERE user_id = $1 AND plays > $2", target.id, plays
            )
            albums = await self.library.top_for_artist("lastfm_albums", target.id, name, 5)
            tracks = await self.library.top_for_artist("lastfm_tracks", target.id, name, 5)
            stats = info.get("stats") or {}
            e = discord.Embed(title=md(name), url=info.get("url"), color=await self._color(ctx))
            self._author(e, "Artist overview", target, acc.username)
            e.description = (
                f"**{plural(plays, 'play')}** · #{rank:,} in your library\n"
                f"-# {int(stats.get('listeners') or 0):,} listeners · {int(stats.get('playcount') or 0):,} plays on Last.fm"
            )
            if albums:
                e.add_field(
                    name="Top albums", value="\n".join(f"**{md(r['name'])}** · {r['plays']:,}" for r in albums)[:1024]
                )
            if tracks:
                e.add_field(
                    name="Top tracks", value="\n".join(f"**{md(r['name'])}** · {r['plays']:,}" for r in tracks)[:1024]
                )
            tags = [md(tg.get("name") or "") for tg in as_list((info.get("tags") or {}).get("tag"))[:5]]
            if tags:
                e.set_footer(text=" · ".join(tags))
            if pic := image(info.get("image")):
                e.set_thumbnail(url=pic)
            return await ctx.send(**card(e))

        return await self._run(ctx, body)

    @lastfm.command(
        name="lyrics",
        description="Get lyrics for the current song playing",
        syntax="/lastfm lyrics (member)",
        example="/lastfm lyrics @user",
        permission="none",
        bot="none",
    )
    @app_commands.describe(member="Whose song (defaults to you)")
    async def lyrics(self, ctx: commands.Context, member: discord.Member = None):
        async def body():
            target, acc, t = await self._np(ctx, member)
            artist, name = text(t.get("artist")), t.get("name") or ""
            found = await lookup_lyrics(artist=artist, track=name)
            if not found:
                return await embeds.warn(ctx, f"No lyrics found for **{md(name)}** by **{md(artist)}**")
            color = await self._color(ctx)
            chunks, cur = [], ""
            for para in found["lyrics"].split("\n\n"):
                if len(cur) + len(para) > 1800 and cur:
                    chunks.append(cur)
                    cur = ""
                cur += para + "\n\n"
            chunks.append(cur)
            pages = []
            for i, c in enumerate(chunks, 1):
                e = discord.Embed(
                    title=f"{md(found['title'])} by {md(found['artist'])}",
                    url=found["url"] or None,
                    description=c[:4000],
                    color=color,
                )
                e.set_footer(text="Lyrics from lrclib.net" + (f" · Page {i}/{len(chunks)}" if len(chunks) > 1 else ""))
                if i == 1 and (cover := image(t.get("image"))):
                    e.set_thumbnail(url=cover)
                pages.append(e)
            return await embeds.index(ctx, pages)

        return await self._run(ctx, body)

    @lastfm.command(
        name="link",
        description="Get a Spotify, iTunes, YouTube or SoundCloud link",
        syntax="/lastfm link (service) (member)",
        example="/lastfm link spotify",
        permission="none",
        bot="none",
    )
    @app_commands.describe(
        service="Where to open the song (defaults to Spotify)", member="Whose song (defaults to you)"
    )
    @app_commands.choices(
        service=[
            app_commands.Choice(name="Spotify", value="spotify"),
            app_commands.Choice(name="iTunes / Apple Music", value="itunes"),
            app_commands.Choice(name="YouTube", value="youtube"),
            app_commands.Choice(name="SoundCloud", value="soundcloud"),
        ]
    )
    async def link_(self, ctx: commands.Context, service: str = "spotify", member: discord.Member = None):
        async def body():
            target, acc, t = await self._np(ctx, member)
            artist, name = text(t.get("artist")), t.get("name") or ""
            q = quote(f"{artist} {name}")
            url = {
                "spotify": f"https://open.spotify.com/search/{q}",
                "youtube": f"https://www.youtube.com/results?search_query={q}",
                "soundcloud": f"https://soundcloud.com/search?q={q}",
            }.get(service, "")
            if service == "spotify":
                match = await spotify_match(name, artist)
                url = ((match or {}).get("external_urls") or {}).get("spotify") or url
            if service == "itunes":
                try:
                    async with self.api._http().get(
                        "https://itunes.apple.com/search",
                        params={"term": f"{artist} {name}", "entity": "song", "limit": 1},
                    ) as resp:
                        hits = (await resp.json(content_type=None)).get("results") or []
                    url = hits[0].get("trackViewUrl") if hits else ""
                except Exception:
                    url = ""
                url = url or f"https://music.apple.com/search?term={q}"
            label = {"spotify": "Spotify", "itunes": "Apple Music", "youtube": "YouTube", "soundcloud": "SoundCloud"}[
                service
            ]
            e = discord.Embed(description=f"**{md(name)}** by **{md(artist)}**", color=await self._color(ctx))
            self._author(
                e,
                "Now playing" if (t.get("@attr") or {}).get("nowplaying") == "true" else "Last played",
                target,
                acc.username,
            )
            if cover := image(t.get("image")):
                e.set_thumbnail(url=cover)
            view = discord.ui.LayoutView()
            link = discord.ui.Button(label=f"Open on {label}", url=url)
            view.add_item(container(e, link, accent=e.colour.value if e.colour else None))
            return await ctx.send(view=view, allowed_mentions=ALLOWED_MENTIONS)

        return await self._run(ctx, body)

    @lastfm.command(
        name="recommendation",
        description="Recommend a random artist from your library",
        syntax="/lastfm recommendation (member)",
        example="/lastfm recommendation @user",
        permission="none",
        bot="none",
    )
    @app_commands.describe(member="Get one from their library that you haven't listened to")
    async def recommendation(self, ctx: commands.Context, member: discord.Member = None):
        async def body():
            target, acc = await self._who(ctx, member)
            if member and member.id != ctx.author.id:
                await self._who(ctx, None)
                rows = await self.bot.pg.fetch(
                    """SELECT name, plays FROM lastfm_artists t WHERE user_id = $1 AND plays >= 10
                       AND NOT EXISTS (SELECT 1 FROM lastfm_artists m WHERE m.user_id = $2 AND m.key = t.key)
                       ORDER BY plays DESC LIMIT 300""",
                    target.id,
                    ctx.author.id,
                )
            else:
                rows = await self.bot.pg.fetch(
                    "SELECT name, plays FROM lastfm_artists WHERE user_id = $1 ORDER BY plays DESC LIMIT 300", target.id
                )
            if not rows:
                return await embeds.warn(ctx, "Nothing to recommend yet")
            pick = random.choice(rows)
            info = await self.api.artist(pick["name"])
            e = discord.Embed(title=md(pick["name"]), url=info.get("url"), color=await self._color(ctx))
            whose = "their" if member and member.id != ctx.author.id else "your"
            e.description = f"**{plural(pick['plays'], 'play')}** in {whose} library"
            tags = [md(tg.get("name") or "") for tg in as_list((info.get("tags") or {}).get("tag"))[:4]]
            if tags:
                e.description += f"\n-# {' · '.join(tags)}"
            self._author(e, "Recommendation", target, acc.username)
            if pic := image(info.get("image")):
                e.set_thumbnail(url=pic)
            return await ctx.send(**card(e))

        return await self._run(ctx, body)

    @lastfm.command(
        name="favorites",
        description="View yours or a member's liked tracks",
        syntax="/lastfm favorites (member)",
        example="/lastfm favorites @user",
        permission="none",
        bot="none",
    )
    @app_commands.describe(member="Whose liked tracks (defaults to you)")
    async def favorites(self, ctx: commands.Context, member: discord.Member = None):
        async def body():
            target, acc = await self._who(ctx, member, update=False)
            data = await self.api.loved(acc.username)
            lines = [
                f"**{link(t.get('name') or '', t.get('url') or '')}** by {md(text(t.get('artist')))}"
                for t in as_list(data.get("track"))
            ]
            if not lines:
                return await embeds.warn(ctx, f"**{md(acc.username)}** hasn't loved any tracks on Last.fm")
            total = int((data.get("@attr") or {}).get("total") or len(lines))
            return await self._pages(ctx, "Loved tracks", target, acc.username, lines, plural(total, "loved track"))

        return await self._run(ctx, body)

    @lastfm.command(
        name="recentfor",
        description="View your recent tracks for an artist",
        syntax="/lastfm recentfor (artist)",
        example="/lastfm recentfor Drake",
        permission="none",
        bot="none",
    )
    @app_commands.describe(artist="The artist (defaults to the one you're playing)")
    async def recentfor(self, ctx: commands.Context, *, artist: str = None):
        async def body():
            target, acc = await self._who(ctx, None)
            name = artist or text((await self._now(acc.username) or {}).get("artist"))
            if not name:
                raise NotFound("Give an artist: there's nothing playing")
            name = (await self.api.artist(name)).get("name") or name
            rows = await self.bot.pg.fetch(
                """SELECT track, album, played_at FROM lastfm_plays WHERE user_id = $1 AND lower(artist) = lower($2)
                   ORDER BY played_at DESC LIMIT 100""",
                target.id,
                name,
            )
            if not rows:
                return await embeds.warn(ctx, f"No recent plays of **{md(name)}**")
            lines = [f"**{md(r['track'])}** · <t:{int(r['played_at'].timestamp())}:R>" for r in rows]
            return await self._pages(
                ctx, f"Recent {name}", target, acc.username, lines, plural(len(rows), "recent play")
            )

        return await self._run(ctx, body)

    @lastfm.command(
        name="playing",
        description="See what song everyone is listening to",
        syntax="/lastfm playing",
        example="/lastfm playing",
        permission="none",
        bot="none",
    )
    @commands.cooldown(1, 20, commands.BucketType.guild)
    async def playing(self, ctx: commands.Context):
        async def body():
            if not ctx.guild:
                return await embeds.warn(ctx, "Use this in a **server**")
            rows = await self.bot.pg.fetch(
                "SELECT user_id, username FROM lastfm_users WHERE user_id = ANY($1::bigint[]) ORDER BY used_at DESC LIMIT 40",
                list(await self._members(ctx)),
            )

            async def now_of(r):
                try:
                    t = await self._now(r["username"])
                except LastfmError:
                    return None
                return (r, t) if t and (t.get("@attr") or {}).get("nowplaying") == "true" else None

            found = [x for x in await asyncio.gather(*(now_of(r) for r in rows)) if x]
            if not found:
                return await embeds.warn(ctx, "Nobody here is playing anything on **Last.fm** right now")
            lines = []
            for r, t in found:
                m = ctx.guild.get_member(r["user_id"])
                who = md(m.name if m else r["username"])
                lines.append(
                    f"**{who}** · {link(t.get('name') or '', t.get('url') or '')} by {md(text(t.get('artist')))}"
                )
            color = await self._color(ctx)
            pages = [
                discord.Embed(
                    title=f"Playing now in {md(ctx.guild.name)}", description="\n".join(lines[i : i + 15]), color=color
                )
                for i in range(0, len(lines), 15)
            ]
            return await embeds.index(ctx, pages)

        return await self._run(ctx, body)

    @lastfm.command(
        name="milestone",
        description="See what track your given scrobble number was",
        syntax="/lastfm milestone (number)",
        example="/lastfm milestone 10000",
        permission="none",
        bot="none",
    )
    @app_commands.describe(number="Which scrobble (1 is your first)")
    async def milestone(self, ctx: commands.Context, number: app_commands.Range[int, 1]):
        async def body():
            target, acc = await self._who(ctx, None)
            total = int((await self.api.user(acc.username)).get("playcount") or 0)
            if number > total:
                return await embeds.warn(ctx, f"You have **{plural(total, 'scrobble')}** so far")
            # one scrobble per page, newest first: scrobble N is page (total - N + 1)
            data = await self.api.recent(acc.username, limit=1, page=total - number + 1)
            tracks = [t for t in as_list(data.get("track")) if (t.get("date") or {}).get("uts")]
            if not tracks:
                return await embeds.warn(ctx, "**Last.fm** couldn't find that scrobble")
            t = tracks[-1]
            e = discord.Embed(
                description=f"**{link(t.get('name') or '', t.get('url') or '')}** by **{md(text(t.get('artist')))}**\n"
                f"Scrobbled <t:{t['date']['uts']}:F>",
                color=await self._color(ctx),
            )
            self._author(e, f"Scrobble #{number:,}", target, acc.username)
            if cover := image(t.get("image")):
                e.set_thumbnail(url=cover)
            return await ctx.send(**card(e))

        return await self._run(ctx, body)


class ArtworkVoteView(discord.ui.LayoutView):
    """/lastfm vote: one submitted cover per page, Vote puts your vote on it."""

    def __init__(self, cog: LastFM, uid: int, album_key: str, album: str, artist: str, arts, color: int):
        super().__init__(timeout=180)
        self.cog, self.uid, self.album_key, self.album, self.artist = cog, uid, album_key, album, artist
        self.arts, self.color, self.i = list(arts), color, 0
        self.message = None
        self.buttons = []
        for label, style, callback in (
            ("‹", discord.ButtonStyle.secondary, self.prev),
            ("Vote", discord.ButtonStyle.primary, self.vote),
            ("›", discord.ButtonStyle.secondary, self.next),
        ):
            button = discord.ui.Button(label=label, style=style)
            button.callback = callback
            self.buttons.append(button)
        self.draw()

    def page(self) -> discord.Embed:
        art = self.arts[self.i]
        e = discord.Embed(title=f"{md(self.album)} by {md(self.artist)}", color=self.color)
        e.set_image(url=art["url"])
        e.set_footer(text=f"Artwork {self.i + 1}/{len(self.arts)} · {plural(art['votes'], 'vote')}")
        return e

    def draw(self):
        self.clear_items()
        self.add_item(container(self.page(), *self.buttons, accent=self.color))

    async def prev(self, interaction: discord.Interaction):
        self.i = (self.i - 1) % len(self.arts)
        self.draw()
        await interaction.response.edit_message(embed=None, view=self)

    async def vote(self, interaction: discord.Interaction):
        await self.cog.extras.vote(self.album_key, interaction.user.id, self.arts[self.i]["id"])
        self.arts = list(await self.cog.extras.artworks(self.artist, self.album))
        self.draw()
        await interaction.response.edit_message(embed=None, view=self)

    async def next(self, interaction: discord.Interaction):
        self.i = (self.i + 1) % len(self.arts)
        self.draw()
        await interaction.response.edit_message(embed=None, view=self)


class HiddenView(discord.ui.LayoutView):
    """/lastfm hide menu: the picker starts with the hidden members; changing it is the edit."""

    def __init__(self, cog: LastFM, guild: discord.Guild, ids: set[int], can_edit: bool, color: int):
        super().__init__(timeout=300)
        self.cog, self.guild, self.ids, self.color = cog, guild, set(ids), color
        self.picker = None
        if can_edit:
            picker = discord.ui.UserSelect(
                placeholder="Members hidden from whoknows",
                min_values=0,
                max_values=25,
                default_values=[discord.Object(id=i) for i in list(self.ids)[:25]],
            )
            picker.callback = self.picked
            self.picker = picker
        self.draw()

    def embed(self) -> discord.Embed:
        names = [f"<@{i}>" for i in sorted(self.ids)]
        text_ = "\n".join(names) if names else "Nobody is hidden from **whoknows** here"
        return discord.Embed(title="Hidden from whoknows", description=text_, color=self.color)

    def draw(self):
        self.clear_items()
        self.add_item(container(self.embed(), *([self.picker] if self.picker else []), accent=self.color))

    async def picked(self, interaction: discord.Interaction):
        if not interaction.user.guild_permissions.manage_guild:
            return await interaction.response.send_message("You need **Manage Server**", ephemeral=True)
        self.ids = {u.id for u in self.picker.values}
        await self.cog.extras.set_hidden(self.guild.id, self.ids)
        self.draw()
        await interaction.response.edit_message(embed=None, view=self)


async def setup(bot: commands.Bot):
    await bot.add_cog(LastFM(bot))
