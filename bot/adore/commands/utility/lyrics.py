import logging

import discord
from commands.music.music import answer, reply
from discord import app_commands
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS
from services.lyrics import lookup_lyrics
from services.music_player import spotify_match
from utils.setup import emote, hybrid

log = logging.getLogger("bloob.lyrics")

PAGE_CHARS = 1800  # lyrics per page; the whole message must stay under 4000


def paginate(lyrics: str) -> list[str]:
    """Split on verses (blank lines), then on lines when a verse alone is too long."""
    pages: list[str] = []
    current = ""
    for verse in lyrics.strip().split("\n\n"):
        pieces = [verse] if len(verse) <= PAGE_CHARS else verse.split("\n")
        for piece in pieces:
            joiner = "\n\n" if piece is verse else "\n"
            if current and len(current) + len(joiner) + len(piece) > PAGE_CHARS:
                pages.append(current)
                current = ""
            current = f"{current}{joiner}{piece}" if current else piece[:PAGE_CHARS]
    if current:
        pages.append(current)
    return pages or [lyrics[:PAGE_CHARS]]


class LyricsView(discord.ui.LayoutView):
    """### [Artist - Title](link), the lyrics with the cover on the right, and a footer."""

    def __init__(self, author_id: int, heading: str, pages: list[str], artwork: str, footer: str):
        super().__init__(timeout=180)
        self.author_id = author_id
        self.heading = heading
        self.pages = pages
        self.artwork = artwork
        self.footer = footer
        self.page = 0
        self.message: discord.Message | None = None
        self.build()

    def build(self) -> None:
        self.clear_items()
        body = discord.ui.TextDisplay(f"{self.heading}\n{self.pages[self.page]}")
        footer = f"-# {self.footer} ∙ Page {self.page + 1}/{len(self.pages)}"
        children: list[discord.ui.Item] = [
            discord.ui.Section(body, accessory=discord.ui.Thumbnail(self.artwork)) if self.artwork else body,
            discord.ui.TextDisplay(footer),
        ]
        if len(self.pages) > 1:
            previous = discord.ui.Button(emoji=emote.nav_left, style=discord.ButtonStyle.secondary)
            following = discord.ui.Button(emoji=emote.nav_right, style=discord.ButtonStyle.secondary)
            previous.callback = self._turn(-1)
            following.callback = self._turn(1)
            children.append(discord.ui.ActionRow(previous, following))
        self.add_item(discord.ui.Container(*children))

    def _turn(self, step: int):
        async def callback(interaction: discord.Interaction) -> None:
            self.page = (self.page + step) % len(self.pages)
            self.build()
            await interaction.response.edit_message(view=self)

        return callback

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.author_id:
            return True
        await answer(interaction, "Run `/lyrics` to open your own", warn=True)
        return False

    async def on_timeout(self) -> None:
        if self.message is None or len(self.pages) == 1:
            return
        for item in self.walk_children():
            if hasattr(item, "disabled"):
                item.disabled = True
        try:
            await self.message.edit(view=self)
        except discord.HTTPException:
            pass


class Lyrics(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def _playing(self, member):
        """The track the music player near this member is on, if any."""
        music = self.bot.get_cog("Music")
        player = music.player_for(member) if music and isinstance(member, discord.Member) else None
        return player.current if player else None

    @hybrid.command(
        name="lyrics",
        aliases=["lyric"],
        description="Get the lyrics for a song",
        syntax="{prefix}lyrics [query]",
        example="{prefix}lyrics fire of unknown origin",
        permission="none",
        bot="none",
    )
    @app_commands.describe(query="The song (and artist). Leave empty for the song that's playing")
    @commands.cooldown(1, 10, commands.BucketType.user)
    async def lyrics(self, ctx: commands.Context, *, query: str = None):
        playing = None if query else self._playing(ctx.author)
        if not query and playing is None:
            return await reply(ctx, "Give me a **song** to look up, nothing is playing right now", warn=True)
        await ctx.defer()

        if playing is not None:
            data = await lookup_lyrics(artist=playing.artist, track=playing.title)
        else:
            data = await lookup_lyrics(query=query)
        if not data:
            return await reply(ctx, "**No lyrics found** for that song", warn=True)

        if playing is not None and playing.link:
            link, artwork, album = playing.link, playing.artwork, data["album"]
        else:
            match = await spotify_match(data["title"], data["artist"], data["duration"])
            link = (match or {}).get("external_urls", {}).get("spotify") or data["url"]
            images = ((match or {}).get("album") or {}).get("images") or []
            artwork = images[0]["url"] if images else (playing.artwork if playing else "")
            album = data["album"] or ((match or {}).get("album") or {}).get("name", "")

        title = f"{data['artist']} - {data['title']}".replace("[", "(").replace("]", ")")
        heading = f"### {emote.music} [{title}]({link})" if link else f"### {emote.music} {title}"
        footer = " ∙ ".join(part for part in (album, "LRCLIB") if part)
        view = LyricsView(ctx.author.id, heading, paginate(data["lyrics"]), artwork, footer)
        view.message = await ctx.send(view=view, allowed_mentions=ALLOWED_MENTIONS)


async def setup(bot: commands.Bot):
    await bot.add_cog(Lyrics(bot))
