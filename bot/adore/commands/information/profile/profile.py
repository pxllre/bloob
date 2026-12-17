import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from utils import slash
from utils.setup import hybrid


class Avatar(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @hybrid.command(
        name="avatar",
        aliases=["av", "pfp"],
        description="Get the avatar of a member or yourself",
        syntax="{prefix}avatar (user)",
        example="{prefix}avatar bob",
        permission="none",
        bot="none",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @app_commands.describe(user="The user to view the avatar of")
    async def avatar(self, ctx: commands.Context, user: discord.User = None):
        if user:
            # Find the user
            result = await self.bot.find.user(ctx, user)
            if not result.found:
                return await embeds.warn(ctx, result.error)
            users = [result.result]
        else:
            users = [ctx.author]

        embed_color = await embeds.getcolor(ctx)
        container = discord.ui.Container(accent_colour=embed_color)

        if len(users) == 1:
            user = users[0]

            container.add_item(discord.ui.TextDisplay(f"**{user.name}'s Avatar**"))

            gallery = discord.ui.MediaGallery(discord.MediaGalleryItem(media=user.display_avatar.url))
            container.add_item(gallery)

            container.add_item(discord.ui.Separator())

            webp = discord.ui.Button(
                label="WEBP", url=str(user.display_avatar.with_format("webp")), style=discord.ButtonStyle.link
            )
            png = discord.ui.Button(
                label="PNG", url=str(user.display_avatar.with_format("png")), style=discord.ButtonStyle.link
            )
            jpg = discord.ui.Button(
                label="JPG", url=str(user.display_avatar.with_format("jpg")), style=discord.ButtonStyle.link
            )

            container.add_item(discord.ui.ActionRow(webp, png, jpg))
        else:
            container.add_item(discord.ui.TextDisplay(f"**Avatars ({len(users)} users)**"))

            items = [discord.MediaGalleryItem(media=u.display_avatar.url) for u in users[:10]]
            gallery = discord.ui.MediaGallery(*items)
            container.add_item(gallery)

        view = discord.ui.LayoutView()
        view.add_item(container)
        await ctx.send(view=view)

    @hybrid.command(
        name="serveravatar",
        aliases=["sav", "spfp"],
        description="Get the server avatar of a member or yourself",
        syntax="{prefix}serveravatar (user)",
        example="{prefix}serveravatar bob",
        permission="none",
        bot="none",
    )
    @app_commands.describe(user="The user to view the server avatar of")
    async def serveravatar(self, ctx: commands.Context, user: discord.Member = None):
        if user:
            # Find the user
            result = await self.bot.find.member(ctx.guild, user)
            if not result.found:
                return await embeds.warn(ctx, result.error)
            user = result.result
        else:
            user = ctx.author

        if not user.guild_avatar:
            return await embeds.warn(ctx, f"**{user.name}** doesn't have a server avatar")

        embed_color = await embeds.getcolor(ctx)
        container = discord.ui.Container(accent_colour=embed_color)

        container.add_item(discord.ui.TextDisplay(f"**{user.name}'s Server Avatar**"))

        gallery = discord.ui.MediaGallery(discord.MediaGalleryItem(media=user.guild_avatar.url))
        container.add_item(gallery)

        container.add_item(discord.ui.Separator())

        webp = discord.ui.Button(
            label="WEBP", url=str(user.guild_avatar.with_format("webp")), style=discord.ButtonStyle.link
        )
        png = discord.ui.Button(
            label="PNG", url=str(user.guild_avatar.with_format("png")), style=discord.ButtonStyle.link
        )
        jpg = discord.ui.Button(
            label="JPG", url=str(user.guild_avatar.with_format("jpg")), style=discord.ButtonStyle.link
        )

        container.add_item(discord.ui.ActionRow(webp, png, jpg))

        view = discord.ui.LayoutView()
        view.add_item(container)
        await ctx.send(view=view)

    @hybrid.command(
        name="banner",
        description="Get the banner of a member or yourself",
        syntax="{prefix}banner (user)",
        example="{prefix}banner bob",
        permission="none",
        bot="none",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @app_commands.describe(user="The user to view the banner of")
    async def banner(self, ctx: commands.Context, user: discord.User = None):
        if user:
            # Find the user
            result = await self.bot.find.user(ctx, user)
            if not result.found:
                return await embeds.warn(ctx, result.error)
            users = [result.result]
        else:
            users = [ctx.author]

        validusers = []
        for user in users:
            # Banner data is only populated on a freshly fetched User object,
            # never on cached User/Member objects (e.g. in DMs or group chats),
            # so always fetch to reliably get the banner.
            user = await self.bot.fetch_user(user.id)
            if user.banner:
                validusers.append(user)

        if not validusers:
            if len(users) == 1:
                return await embeds.warn(ctx, f"**{users[0].name}** doesn't have a banner")
            return await embeds.warn(ctx, "None of the users have a banner")

        embed_color = await embeds.getcolor(ctx)
        container = discord.ui.Container(accent_colour=embed_color)

        if len(validusers) == 1:
            user = validusers[0]

            container.add_item(discord.ui.TextDisplay(f"**{user.name}'s Banner**"))

            gallery = discord.ui.MediaGallery(discord.MediaGalleryItem(media=user.banner.url))
            container.add_item(gallery)

            container.add_item(discord.ui.Separator())

            webp = discord.ui.Button(
                label="WEBP", url=str(user.banner.with_format("webp")), style=discord.ButtonStyle.link
            )
            png = discord.ui.Button(
                label="PNG", url=str(user.banner.with_format("png")), style=discord.ButtonStyle.link
            )
            jpg = discord.ui.Button(
                label="JPG", url=str(user.banner.with_format("jpg")), style=discord.ButtonStyle.link
            )

            container.add_item(discord.ui.ActionRow(webp, png, jpg))
        else:
            container.add_item(discord.ui.TextDisplay(f"**Banners ({len(validusers)} users)**"))

            items = [discord.MediaGalleryItem(media=u.banner.url) for u in validusers[:10]]
            gallery = discord.ui.MediaGallery(*items)
            container.add_item(gallery)

        view = discord.ui.LayoutView()
        view.add_item(container)
        await ctx.send(view=view)

    @hybrid.command(
        name="serverbanner",
        aliases=["sbanner"],
        description="View a user's server banner",
        syntax="{prefix}serverbanner (user)",
        example="{prefix}serverbanner bob",
        permission="none",
        bot="none",
    )
    @app_commands.describe(user="The user to view the server banner of")
    async def serverbanner(self, ctx: commands.Context, user: discord.Member = None):
        if user:
            # Find the user
            result = await self.bot.find.member(ctx.guild, user)
            if not result.found:
                return await embeds.warn(ctx, result.error)
            user = result.result
        else:
            user = ctx.author

        if not hasattr(user, "guild_banner") or not user.guild_banner:
            return await embeds.warn(ctx, f"**{user.name}** doesn't have a server banner")

        embed_color = await embeds.getcolor(ctx)
        container = discord.ui.Container(accent_colour=embed_color)

        container.add_item(discord.ui.TextDisplay(f"**{user.name}'s Server Banner**"))

        gallery = discord.ui.MediaGallery(discord.MediaGalleryItem(media=user.guild_banner.url))
        container.add_item(gallery)

        container.add_item(discord.ui.Separator())

        webp = discord.ui.Button(
            label="WEBP", url=str(user.guild_banner.with_format("webp")), style=discord.ButtonStyle.link
        )
        png = discord.ui.Button(
            label="PNG", url=str(user.guild_banner.with_format("png")), style=discord.ButtonStyle.link
        )
        jpg = discord.ui.Button(
            label="JPG", url=str(user.guild_banner.with_format("jpg")), style=discord.ButtonStyle.link
        )

        container.add_item(discord.ui.ActionRow(webp, png, jpg))

        view = discord.ui.LayoutView()
        view.add_item(container)
        await ctx.send(view=view)


async def setup(bot: commands.Bot):
    cog = Avatar(bot)
    slash.mount(bot, cog, "user", {"avatar": "avatar", "banner": "banner"})
    slash.mount(bot, cog, "user server", {"serveravatar": "avatar", "serverbanner": "banner"}, guild_only=True)
    await bot.add_cog(cog)
