import discord
from discord.ext import commands


class OnMemberLeave(commands.Cog):
    """Handles member leave events - saves roles for restore functionality."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        """Save member roles when they leave for potential restore."""
        await self.save_member_roles(member)
        await self.send_leave(member)
        await self.send_leavelog(member)
        await self.close_member_tickets(member)

    async def send_leave(self, member: discord.Member):
        """Send leave messages to configured channels."""
        leaves = await self.bot.guildsdb.get_leaves(str(member.guild.id))

        for l in leaves:
            channel = await self.bot.find.resolve_message_channel(member.guild, int(l["channel_id"]))
            if not channel:
                continue

            try:
                allow_mentions = l.get("allow_mentions", False) or l.get("mention", False)
                sent_msg = await self.bot.embedparser.send(
                    channel, l["message"], member, allow_mention_flag=allow_mentions
                )
                self_destruct = l.get("self_destruct")
                if self_destruct and sent_msg:
                    # Deleted in the background so the leave log and ticket closing don't wait.
                    await sent_msg.delete(delay=self_destruct)
            except discord.Forbidden:
                pass

    async def save_member_roles(self, member: discord.Member):
        """Save member's roles when they leave for potential restore."""
        roles = [r.id for r in member.roles if r != member.guild.default_role and not r.managed]
        if not roles:
            return

        await self.bot.guildsdb.save_left_member(str(member.guild.id), str(member.id), roles)

    async def get_saved_roles(self, guild_id: str, user_id: str) -> list | None:
        """Get saved roles for a user who left. Returns None if not found."""
        return await self.bot.guildsdb.get_left_member(guild_id, user_id)

    async def clear_saved_roles(self, guild_id: str, user_id: str) -> bool:
        """Clear saved roles for a user who left."""
        if hasattr(self.bot.guildsdb, "clear_left_member"):
            return await self.bot.guildsdb.clear_left_member(guild_id, user_id)
        return False

    async def send_leavelog(self, member: discord.Member):
        """Log the leave to every log group with Member Leave on."""
        from services import logs

        if not await logs.destinations(self.bot, member.guild, "member_leave", members=[member]):
            return
        invite = await logs.invite_line(self.bot, member, left=True)
        view = logs.card(
            "member_leave",
            f"{member.name} left",
            f"**Created**: {logs.full_stamp(member.created_at)}\n**Joined**: {logs.full_stamp(member.joined_at)}{invite}",
            user_id=member.id,
        )
        await logs.emit(self.bot, member.guild, "member_leave", view, members=[member])

    async def close_member_tickets(self, member: discord.Member):
        """Close the open tickets a member who left had opened, from options with Close On Leave on."""
        try:
            open_tickets = await self.bot.guildsdb.get_user_open_tickets(str(member.guild.id), str(member.id))
            if not open_tickets:
                return

            from commands.server.ticket._actions import perform_auto_close

            for ticket in open_tickets:
                try:
                    channel = member.guild.get_channel_or_thread(ticket["channel_id"])
                    if not channel:
                        continue

                    option = await self.bot.guildsdb.get_ticket_option(ticket["option_id"])
                    if option and not option.get("close_on_leave", True):
                        continue
                    panel = await self.bot.guildsdb.get_ticket_panel(ticket["panel_id"])
                    config = await self.bot.guildsdb.get_ticket_config(str(member.guild.id))

                    # bleed's Close On Leave: the normal close flow, not an automatic (inactivity) close
                    await perform_auto_close(
                        self.bot,
                        member.guild,
                        channel,
                        ticket,
                        option,
                        panel,
                        config,
                        reason="Ticket creator left the server.",
                        auto=False,
                    )
                except Exception as e:
                    print(f"Error auto-closing ticket {ticket.get('id')} for leaving member {member.id}: {e}")
        except Exception as e:
            print(f"Error checking tickets for leaving member {member.id}: {e}")


async def setup(bot: commands.Bot):
    await bot.add_cog(OnMemberLeave(bot))
