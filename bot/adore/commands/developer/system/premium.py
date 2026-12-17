import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from utils.constants import DEV_GUILD_ID, PREMIUM_ROLE_ID
from utils.setup import hybrid


class Premium(commands.Cog):
    """Manage user premium."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_check(self, ctx: commands.Context) -> bool:
        return await self.bot.is_owner(ctx.author)

    @hybrid.group(
        name="premium",
        description="Manage user premium",
        syntax="/premium (subcommand)",
        example="/premium add @user friend 30d",
        permission="Developer",
        invoke_without_command=True,
    )
    @app_commands.guilds(DEV_GUILD_ID)
    @app_commands.default_permissions(administrator=True)
    @commands.is_owner()
    async def premium(self, ctx: commands.Context):
        return await ctx.invoke(self.bot.get_command("help"), command="premium")

    def _premium_role(self, guild: discord.Guild) -> discord.Role | None:
        from utils.constants import PREMIUM_ROLE_IDS

        role_id = getattr(self.bot.config, "premium_role_id", None) or PREMIUM_ROLE_ID
        role = guild.get_role(role_id)
        if not role:
            for rid in PREMIUM_ROLE_IDS:
                role = guild.get_role(rid)
                if role:
                    break
        return role

    async def _assign_premium_role(self, user: discord.abc.User) -> None:
        guild_id = self.bot.config.bloob_guild_id
        if not guild_id:
            return
        guild = self.bot.get_guild(guild_id)
        if not guild:
            return
        role = self._premium_role(guild)
        if not role:
            return
        member = guild.get_member(user.id)
        if not member:
            try:
                member = await guild.fetch_member(user.id)
            except (discord.NotFound, discord.HTTPException):
                return
        if role not in member.roles:
            try:
                await member.add_roles(role, reason="Premium granted")
            except discord.HTTPException:
                pass

    async def _remove_premium_role(self, user: discord.abc.User) -> None:
        guild_id = self.bot.config.bloob_guild_id
        if not guild_id:
            return
        guild = self.bot.get_guild(guild_id)
        if not guild:
            return
        role = self._premium_role(guild)
        if not role:
            return
        member = guild.get_member(user.id)
        if not member or role not in member.roles:
            return
        try:
            await member.remove_roles(role, reason="Premium revoked")
        except discord.HTTPException:
            pass

    @premium.command(
        name="add",
        description="Grant premium to a user",
        syntax="/premium add (user) [reason] [duration]",
        example="/premium add @user friend 30d",
        permission="Developer",
    )
    @app_commands.describe(
        user="The user to grant premium to",
        reason="Reason for granting premium",
        duration="Duration (e.g. lifetime, monthly, weekly, 30d)",
    )
    @commands.is_owner()
    async def premium_add(
        self,
        ctx: commands.Context,
        user: discord.User,
        reason: str | None = None,
        duration: str | None = None,
    ):
        # Also allow `--duration` embedded in reason when invoked via prefix
        if duration is None and reason:
            parts = reason.split()
            kept = []
            for part in parts:
                if part.startswith("--"):
                    duration = part
                else:
                    kept.append(part)
            reason = " ".join(kept).strip() or None

        try:
            expires_at, duration_label = self.bot.system.parse_premium_duration(duration)
        except ValueError as e:
            return await embeds.warn(ctx, str(e))

        source = reason or duration_label
        await self.bot.system.addpremium(str(user.id), expires_at=expires_at, source=source)
        await self._assign_premium_role(user)

        if expires_at:
            expiry_txt = f"<t:{int(expires_at.timestamp())}:R> ({duration_label})"
        else:
            expiry_txt = "**lifetime**"

        profile = f"[`{user}`](https://discord.com/users/{user.id})"
        description = f"Granted **premium** to {profile} until {expiry_txt}"
        if reason:
            description += f" with reason __{reason}__"
        return await embeds.success(ctx, description)

    @premium.command(
        name="remove",
        description="Remove premium from a user",
        syntax="/premium remove (user) [reason]",
        example="/premium remove @user expired",
        permission="Developer",
    )
    @app_commands.describe(
        user="The user to remove premium from",
        reason="Reason for removing premium",
    )
    @commands.is_owner()
    async def premium_remove(
        self,
        ctx: commands.Context,
        user: discord.User,
        *,
        reason: str | None = None,
    ):
        if not await self.bot.system.ispremium(str(user.id)):
            return await embeds.warn(ctx, f"`{user}` (`{user.id}`) **doesn't** have premium")

        await self.bot.system.removepremium(str(user.id))
        await self._remove_premium_role(user)

        profile = f"[`{user}`](https://discord.com/users/{user.id})"
        description = f"Removed **premium** from {profile}"
        if reason:
            description += f" with reason __{reason}__"
        return await embeds.success(ctx, description)


async def setup(bot: commands.Bot):
    await bot.add_cog(Premium(bot), guild=discord.Object(id=DEV_GUILD_ID))
