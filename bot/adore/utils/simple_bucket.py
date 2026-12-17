import discord
from discord.ext import commands


class SimpleBucket:
    """Rate-limiting bucket matching Brew's anti-spam bucket implementation.

    Tracks per-user command invocation rates and action rate limits.
    """

    def __init__(self, *, rate: int = 1, per: float = 5.0):
        self.cooldown = commands.CooldownMapping.from_cooldown(rate, per, lambda member: getattr(member, "id", member))
        self.action_cooldown = commands.CooldownMapping.from_cooldown(
            1, 5.0, lambda member: getattr(member, "id", member)
        )

    def _update_bucket(
        self, cooldown: commands.CooldownMapping, member: discord.Member | discord.User, *, tokens: int = 1
    ) -> bool:
        bucket = cooldown.get_bucket(member)
        retry_after = bucket.update_rate_limit(tokens=tokens)
        return retry_after is None

    def update(self, member: discord.Member | discord.User, *, tokens: int = 1) -> bool:
        """Returns True if within rate limit, False if rate limit has been reached."""
        return self._update_bucket(self.cooldown, member, tokens=tokens)

    def allow_action(self, member: discord.Member | discord.User) -> bool:
        """Returns True if reaction/warning action should be sent, False if throttled."""
        return self._update_bucket(self.action_cooldown, member, tokens=1)
