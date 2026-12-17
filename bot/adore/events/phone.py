"""Phone call reaction relay + persistent report buttons."""

from __future__ import annotations

import logging

import discord
import embeds.embed as embeds
from discord.ext import commands
from services.phone import MISSED_DISABLE_ID, phone_card
from services.phone_templates import disabled_call_message, phone_profile_container, respond_template
from utils.setup import color

log = logging.getLogger("bloob.phone")


class PhoneWarnModal(discord.ui.Modal, title="Phone Warn"):
    reason = discord.ui.TextInput(
        label="Warn reason",
        placeholder="Why is this user being warned?",
        style=discord.TextStyle.paragraph,
        max_length=500,
        required=True,
    )

    def __init__(self, bot: commands.Bot, reported_id: int):
        super().__init__()
        self.bot = bot
        self.reported_id = reported_id

    async def on_submit(self, interaction: discord.Interaction):
        reason = self.reason.value.strip()
        if not reason:
            return await interaction.response.send_message(
                view=embeds.interaction_card("A warn reason is **required**.", level="warn"),
                ephemeral=True,
            )

        db = getattr(self.bot, "phonedb", None)
        phone = getattr(self.bot, "phone", None)
        if not db:
            return await interaction.response.send_message(
                view=embeds.interaction_card("Phone system is **unavailable**.", level="warn"),
                ephemeral=True,
            )

        await db.add_warn(self.reported_id, reason, interaction.user.id)
        count = await db.warn_count(self.reported_id)

        dm = None
        if phone:
            dm = await phone.open_dm(self.reported_id)
        if dm is None:
            user = self.bot.get_user(self.reported_id)
            if user is None:
                try:
                    user = await self.bot.fetch_user(self.reported_id)
                except discord.HTTPException:
                    user = None
            if user is not None:
                try:
                    dm = await user.create_dm()
                except discord.HTTPException:
                    dm = None

        dm_ok = False
        if dm is not None:
            try:
                await dm.send(f"You have been **warned** in bloob phone system with the reason being **{reason}**")
                dm_ok = True
            except discord.HTTPException:
                pass

        profile = await db.get_by_user(self.reported_id)
        phone_id = profile["phone_id"] if profile else "?"
        suffix = "" if dm_ok else " · could not DM user"
        await embeds.interaction_respond(
            interaction,
            f"Warned phone `{phone_id}` · **{count}** total warn{'s' if count != 1 else ''}{suffix}",
            level="success",
            ephemeral=True,
        )


class PhoneRelay(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def _fetch_user(self, user_id: int) -> discord.abc.User | None:
        user = self.bot.get_user(user_id)
        if user is not None:
            return user
        try:
            return await self.bot.fetch_user(user_id)
        except discord.HTTPException:
            return None

    async def _send_profile(
        self,
        interaction: discord.Interaction,
        target_id: int,
        *,
        label: str,
    ) -> None:
        user = await self._fetch_user(target_id)
        if user is None:
            return await interaction.response.send_message(
                view=embeds.interaction_card("Could not resolve that **user**.", level="warn"),
                ephemeral=True,
            )

        profile = None
        warns = 0
        if getattr(self.bot, "phonedb", None):
            profile = await self.bot.phonedb.ensure_user(target_id)
            warns = await self.bot.phonedb.warn_count(target_id)

        phone_id = profile.get("phone_id") if profile else "?"
        display = self.bot.phonedb.display_name(profile) if profile else "n/a"
        banned = "yes" if profile and profile.get("banned") else "no"
        receiving = "yes" if profile and profile.get("enabled", True) else "no"
        calls = profile.get("total_calls", 0) if profile else 0
        hangups = profile.get("total_hangups", 0) if profile else 0

        template = phone_profile_container(
            name=str(user),
            user_id=target_id,
            phone_id=phone_id,
            display=display,
            receiving=receiving,
            banned=banned,
            calls=calls,
            hangups=hangups,
            warns=warns,
            label=label,
        )
        try:
            await respond_template(self.bot, interaction, template, user=user, ephemeral=True)
        except discord.HTTPException as exc:
            log.warning("Phone report profile failed: %s", exc)

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction):
        # Anyone using the bot counts as active for random user calls
        phone = getattr(self.bot, "phone", None)
        if phone is not None and not interaction.user.bot:
            phone.mark_active(interaction.user.id)

        if interaction.type != discord.InteractionType.component:
            return
        custom_id = (interaction.data or {}).get("custom_id") or ""
        if custom_id == MISSED_DISABLE_ID:
            await self.bot.phonedb.set_enabled(interaction.user.id, False)
            return await interaction.response.edit_message(
                view=phone_card(disabled_call_message(interaction.user, False), accent=color.warn)
            )
        if not custom_id.startswith("phone:"):
            return

        perms = getattr(self.bot, "perms", None)
        if not perms or not perms.isdeveloper(interaction.user.id):
            await interaction.response.send_message(
                view=embeds.interaction_card("Only **developers** can use report actions.", level="warn"),
                ephemeral=True,
            )
            return

        parts = custom_id.split(":")
        if len(parts) < 3:
            return
        action = parts[1]

        if action == "warn":
            try:
                reported_id = int(parts[2])
            except ValueError:
                return
            if not reported_id:
                return await interaction.response.send_message(
                    view=embeds.interaction_card("No reported user on this report.", level="warn"),
                    ephemeral=True,
                )
            return await interaction.response.send_modal(PhoneWarnModal(self.bot, reported_id))

        if action not in {"reporter", "respond"}:
            return
        if len(parts) != 4:
            return
        try:
            reporter_id = int(parts[2])
            reported_id = int(parts[3])
        except ValueError:
            return

        if action == "reporter":
            if not reporter_id:
                return await interaction.response.send_message(
                    view=embeds.interaction_card("No reporter on this **auto** report.", level="warn"),
                    ephemeral=True,
                )
            return await self._send_profile(interaction, reporter_id, label="Reporter")

        return await self._send_profile(interaction, reported_id, label="Reported User")

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent):
        if payload.user_id == self.bot.user.id:
            return
        phone = getattr(self.bot, "phone", None)
        if not phone:
            return
        try:
            await phone.relay_reaction(
                user_id=payload.user_id,
                message_id=payload.message_id,
                channel_id=payload.channel_id,
                emoji=payload.emoji,
                add=True,
            )
        except Exception as exc:
            log.error("Phone reaction add failed: %s", exc)

    @commands.Cog.listener()
    async def on_raw_reaction_remove(self, payload: discord.RawReactionActionEvent):
        if payload.user_id == self.bot.user.id:
            return
        phone = getattr(self.bot, "phone", None)
        if not phone:
            return
        try:
            await phone.relay_reaction(
                user_id=payload.user_id,
                message_id=payload.message_id,
                channel_id=payload.channel_id,
                emoji=payload.emoji,
                add=False,
            )
        except Exception as exc:
            log.error("Phone reaction remove failed: %s", exc)


async def setup(bot: commands.Bot):
    await bot.add_cog(PhoneRelay(bot))
