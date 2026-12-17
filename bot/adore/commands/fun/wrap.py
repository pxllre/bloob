import io
from datetime import UTC, date, datetime

import discord
import embeds.embed as embeds
from discord.ext import commands
from services.status_site import StatusSite
from services.wrap_slides import build
from utils.constants import emote
from utils.setup import hybrid

# Everything one /wrap shows: the server's year ($3 is January 1st) and the member's. Tables without
# dates (channels, levels, roleplay) are all-time.
QUERY = """
WITH
msg AS (SELECT user_id, SUM(message_count)::bigint n FROM daily_user_message_activity WHERE guild_id = $1 AND activity_date >= $3::date GROUP BY user_id),
msg_r AS (SELECT user_id, n, RANK() OVER (ORDER BY n DESC) rk FROM msg),
vc AS (SELECT user_id, SUM(total_seconds)::bigint s FROM daily_user_voice_activity WHERE guild_id = $1 AND activity_date >= $3::date GROUP BY user_id),
vc_r AS (SELECT user_id, s, RANK() OVER (ORDER BY s DESC) rk FROM vc),
rx AS (SELECT user_id, SUM(reaction_count)::bigint n FROM daily_user_reaction_activity WHERE guild_id = $1 AND activity_date >= $3::date GROUP BY user_id),
rx_r AS (SELECT user_id, n, RANK() OVER (ORDER BY n DESC) rk FROM rx),
xp AS (SELECT user_id, xp, RANK() OVER (ORDER BY xp DESC) rk FROM user_level_data WHERE guild_id = $1),
ch AS (SELECT channel_id, SUM(message_count)::bigint n FROM user_message_activity WHERE guild_id = $1 GROUP BY channel_id)
SELECT json_build_object(
 'server', json_build_object(
   'days_msg', (SELECT json_agg(json_build_object('d', activity_date, 'n', message_count) ORDER BY activity_date) FROM daily_message_activity WHERE guild_id = $1 AND activity_date >= $3::date),
   'messages', (SELECT SUM(n) FROM msg),
   'chatters', (SELECT COUNT(*) FROM msg),
   'voice_seconds', (SELECT SUM(s) FROM vc),
   'voice_people', (SELECT COUNT(*) FROM vc),
   'reactions', (SELECT SUM(n) FROM rx),
   'joins', (SELECT COUNT(*) FROM guild_member_joins WHERE guild_id = $1 AND joined_at >= $3::date),
   'boosts', (SELECT COUNT(*) FROM guild_boost_events WHERE guild_id = $1 AND event_type = 'gained' AND event_at >= $3::date),
   'confessions', (SELECT COUNT(*) FROM guild_confessions WHERE guild_id = $1 AND created_at >= $3::date),
   'top_chat', (SELECT json_agg(json_build_object('id', user_id::text, 'n', n) ORDER BY n DESC) FROM (SELECT * FROM msg ORDER BY n DESC LIMIT 5) t),
   'top_vc', (SELECT json_agg(json_build_object('id', user_id::text, 's', s) ORDER BY s DESC) FROM (SELECT * FROM vc ORDER BY s DESC LIMIT 3) t),
   'top_channels', (SELECT json_agg(json_build_object('id', channel_id::text, 'n', n) ORDER BY n DESC) FROM (SELECT * FROM ch ORDER BY n DESC LIMIT 5) t),
   'channel_total', (SELECT SUM(n) FROM ch),
   'top_emojis', (SELECT json_agg(json_build_object('e', emoji, 'n', use_count) ORDER BY use_count DESC) FROM (SELECT * FROM guild_reaction_usage WHERE guild_id = $1 ORDER BY use_count DESC LIMIT 6) t),
   'emoji_total', (SELECT SUM(use_count) FROM guild_reaction_usage WHERE guild_id = $1),
   'cases', (SELECT json_object_agg(action, n) FROM (SELECT action, COUNT(*) n FROM guild_cases WHERE guild_id = $1 AND created_at >= $3::date GROUP BY action) t)
 ),
 'me', json_build_object(
   'msg', (SELECT json_build_object('n', n, 'rk', rk) FROM msg_r WHERE user_id = $2),
   'msg_days', (SELECT json_agg(json_build_object('d', activity_date, 'n', message_count) ORDER BY activity_date) FROM daily_user_message_activity WHERE guild_id = $1 AND user_id = $2 AND activity_date >= $3::date),
   'vc', (SELECT json_build_object('s', s, 'rk', rk) FROM vc_r WHERE user_id = $2),
   'vc_days', (SELECT json_agg(json_build_object('d', activity_date, 's', total_seconds) ORDER BY activity_date) FROM daily_user_voice_activity WHERE guild_id = $1 AND user_id = $2 AND activity_date >= $3::date),
   'rx', (SELECT json_build_object('n', n, 'rk', rk) FROM rx_r WHERE user_id = $2),
   'xp', (SELECT json_build_object('xp', xp, 'rk', rk) FROM xp WHERE user_id = $2),
   'members_with_xp', (SELECT COUNT(*) FROM xp),
   'channels', (SELECT json_agg(json_build_object('id', channel_id::text, 'n', message_count) ORDER BY message_count DESC) FROM (SELECT * FROM user_message_activity WHERE guild_id = $1 AND user_id = $2 ORDER BY message_count DESC LIMIT 5) t),
   'channel_total', (SELECT SUM(message_count) FROM user_message_activity WHERE guild_id = $1 AND user_id = $2),
   'cases_got', (SELECT json_object_agg(action, n) FROM (SELECT action, COUNT(*) n FROM guild_cases WHERE guild_id = $1 AND target_id = $2 AND created_at >= $3::date GROUP BY action) t),
   'cases_gave', (SELECT json_object_agg(action, n) FROM (SELECT action, COUNT(*) n FROM guild_cases WHERE guild_id = $1 AND moderator_id = $2 AND created_at >= $3::date GROUP BY action) t),
   'names', (SELECT json_agg(old_name ORDER BY changed_at) FROM (SELECT * FROM user_name_history WHERE user_id = $2 ORDER BY changed_at DESC LIMIT 3) t),
   'gw_entered', (SELECT COUNT(*) FROM giveaway_entrants e JOIN guild_giveaways g ON g.message_id = e.message_id WHERE g.guild_id = $1 AND e.user_id = $2 AND g.created_at >= $3::date),
   'gw_won', (SELECT COUNT(*) FROM guild_giveaways WHERE guild_id = $1 AND $2 = ANY(winner_ids) AND created_at >= $3::date),
   'gw_hosted', (SELECT COUNT(*) FROM guild_giveaways WHERE guild_id = $1 AND host_id = $2 AND created_at >= $3::date),
   'rp_top', (SELECT json_build_object('action', action_name, 'n', SUM(count)) FROM user_roleplay_stats WHERE user_id = $2 GROUP BY action_name ORDER BY SUM(count) DESC LIMIT 1),
   'rp_target', (SELECT json_build_object('id', target_user_id::text, 'n', SUM(count)) FROM user_roleplay_stats WHERE user_id = $2 AND target_user_id IS NOT NULL GROUP BY target_user_id ORDER BY SUM(count) DESC LIMIT 1)
 )
)
"""


class Wrap(commands.Cog):
    """Your year in this server, as story slides."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.site = StatusSite()

    async def cog_unload(self):
        await self.site.close()

    async def _person(self, guild: discord.Guild, user_id: int) -> dict | None:
        user = guild.get_member(user_id) or self.bot.get_user(user_id)
        if user is None:
            try:
                user = await self.bot.fetch_user(user_id)
            except discord.HTTPException:
                return None
        return {"name": user.name, "avatar": user.display_avatar.with_format("png").with_size(128).url}

    @hybrid.command(
        name="wrap",
        description="Your year in this server as story slides",
        syntax="/wrap",
        example="/wrap",
        permission="none",
        bot="attach_files",
    )
    @commands.guild_only()
    async def wrap(self, ctx: commands.Context):
        if not self.site.enabled:
            return await embeds.warn(ctx, "Wrapped **isn't available** right now")
        if ctx.interaction:
            await ctx.defer()

        guild, member = ctx.guild, ctx.author
        today = datetime.now(UTC).date()
        stats = await self.bot.pg.fetchval(QUERY, guild.id, member.id, date(today.year, 1, 1), guild_id=guild.id)
        days = [x["d"] for x in stats["server"]["days_msg"] or []]
        if not days or not (stats["me"]["msg"] or stats["me"]["vc"]):
            return await embeds.warn(ctx, "bloob **hasn't counted** any messages or voice time from you here yet")

        ids = {x["id"] for key in ("top_chat", "top_vc") for x in stats["server"][key] or []}
        if stats["me"]["rp_target"]:
            ids.add(stats["me"]["rp_target"]["id"])
        users = {uid: p for uid in ids if (p := await self._person(guild, int(uid)))}
        info = {
            "guild": {
                "name": guild.name,
                "icon": guild.icon.with_format("png").with_size(256).url if guild.icon else None,
            },
            "me": {
                "id": str(member.id),
                "name": member.name,
                "username": member.name,
                "avatar": member.display_avatar.with_format("png").with_size(256).url,
                "joined": member.joined_at,
            },
            "users": users,
            "channels": {str(c.id): c.name for c in guild.channels},
            "commands": await self.bot.redis.get_command_stats(guild_id=str(guild.id), limit=4)
            if self.bot.redis
            else [],
            "start": date.fromisoformat(days[0]),
            "end": date.fromisoformat(days[-1]),
        }

        pictures = await self.site.wrap_slides(build(stats, info))
        if not pictures:
            return await embeds.warn(ctx, "Couldn't **draw** your Wrapped, try again in a minute")

        files = [discord.File(io.BytesIO(png), filename=f"wrap-{i:02d}.png") for i, png in enumerate(pictures, 1)]
        container = discord.ui.Container(
            discord.ui.TextDisplay(f"### {emote.bloob} {member.name}'s {today.year} in {guild.name}"),
            discord.ui.MediaGallery(*(discord.MediaGalleryItem(media=f"attachment://{f.filename}") for f in files)),
        )
        view = discord.ui.LayoutView()
        view.add_item(container)
        await ctx.send(view=view, files=files)


async def setup(bot: commands.Bot):
    await bot.add_cog(Wrap(bot))
