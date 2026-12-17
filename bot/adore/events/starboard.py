import discord
from discord.ext import commands
from events._board import BoardEvents


class StarboardEvents(BoardEvents):
    """Handles starboard reaction events."""

    board_label = "starboard"
    log_name = "bloob.starboard"
    message_id_key = "starboard_message_id"

    async def get_channel(self, guild_id: str):
        return await self.bot.guildsdb.get_starboard_channel(guild_id)

    async def get_threshold(self, guild_id: str):
        return await self.bot.guildsdb.get_starboard_threshold(guild_id)

    async def get_emoji(self, guild_id: str):
        return await self.bot.guildsdb.get_starboard_emoji(guild_id)

    async def get_board_message(self, guild_id: str, message_id: int):
        return await self.bot.guildsdb.get_starboard_message(guild_id, message_id)

    async def add_board_message(self, guild_id: str, message_id: int, board_message_id: int, count: int):
        return await self.bot.guildsdb.add_starboard_message(guild_id, message_id, board_message_id, count)

    async def remove_board_message(self, guild_id: str, message_id: int):
        return await self.bot.guildsdb.remove_starboard_message(guild_id, message_id)

    async def is_ignored(self, guild: discord.Guild, channel: discord.TextChannel, message: discord.Message) -> bool:
        guild_id = str(guild.id)
        role_ids = [r.id for r in getattr(message.author, "roles", [])]
        return await self.bot.guildsdb.is_starboard_ignored(
            guild_id=guild_id,
            channel_id=channel.id,
            user_id=message.author.id,
            role_ids=role_ids,
        )

    async def handle_starboard_update(self, payload, is_add: bool):
        return await self.handle_board_update(payload, is_add)


async def setup(bot: commands.Bot):
    await bot.add_cog(StarboardEvents(bot))
