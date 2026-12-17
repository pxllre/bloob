import html
import logging
import re

import aiohttp
import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from embeds.components import ALLOWED_MENTIONS, embed_items, layout_view

log = logging.getLogger(__name__)

# Language names for display
LANGUAGE_NAMES = {
    "en": "English",
    "es": "Spanish",
    "fr": "French",
    "de": "German",
    "it": "Italian",
    "pt": "Portuguese",
    "ru": "Russian",
    "ja": "Japanese",
    "ko": "Korean",
    "zh": "Chinese",
    "zh-cn": "Chinese (Simplified)",
    "zh-tw": "Chinese (Traditional)",
    "ar": "Arabic",
    "hi": "Hindi",
    "nl": "Dutch",
    "sv": "Swedish",
    "no": "Norwegian",
    "da": "Danish",
    "fi": "Finnish",
    "pl": "Polish",
    "tr": "Turkish",
    "el": "Greek",
    "he": "Hebrew",
    "th": "Thai",
    "vi": "Vietnamese",
    "id": "Indonesian",
    "ms": "Malay",
    "tl": "Filipino",
    "cs": "Czech",
    "hu": "Hungarian",
    "ro": "Romanian",
    "bg": "Bulgarian",
    "hr": "Croatian",
    "sr": "Serbian",
    "sk": "Slovak",
    "sl": "Slovenian",
    "et": "Estonian",
    "lv": "Latvian",
    "lt": "Lithuanian",
    "uk": "Ukrainian",
    "bn": "Bengali",
    "ta": "Tamil",
    "te": "Telugu",
    "mr": "Marathi",
    "gu": "Gujarati",
    "kn": "Kannada",
    "ml": "Malayalam",
    "pa": "Punjabi",
    "ur": "Urdu",
    "fa": "Persian",
    "sw": "Swahili",
    "af": "Afrikaans",
    "la": "Latin",
    "eo": "Esperanto",
}


def get_language_name(code: str) -> str:
    """Get display name for language code."""
    if not code:
        return "Unknown"
    code_clean = code.strip().lower()
    if code_clean in LANGUAGE_NAMES:
        return LANGUAGE_NAMES[code_clean]
    return code.upper()


class Translate(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.translate_context_menu = app_commands.ContextMenu(
            name="Translate",
            callback=self.translate_context_callback,
        )
        self.translate_context_menu.allowed_installs = app_commands.AppInstallationType(guild=True, user=True)
        self.translate_context_menu.allowed_contexts = app_commands.AppCommandContext(
            guild=True, dm_channel=True, private_channel=True
        )
        self.bot.tree.add_command(self.translate_context_menu)

    async def cog_unload(self):
        self.bot.tree.remove_command(self.translate_context_menu.name, type=self.translate_context_menu.type)

    async def translate_text(self, text: str, target: str = "en", source: str = "auto") -> dict:
        """Translate text using multiple redundant translation providers."""
        text = text.strip()
        if not text:
            return {"success": False, "error": "No text provided"}

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "Accept": "application/json,text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }

        timeout = aiohttp.ClientTimeout(total=10)

        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                # 1. Primary: Google Translate single API (GTX)
                try:
                    url = "https://translate.googleapis.com/translate_a/single"
                    params = {
                        "client": "gtx",
                        "sl": source,
                        "tl": target,
                        "dt": "t",
                        "q": text,
                    }
                    async with session.get(url, params=params, headers=headers) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            if isinstance(data, list) and len(data) > 0 and isinstance(data[0], list):
                                translated_parts = [
                                    part[0] for part in data[0] if isinstance(part, list) and len(part) > 0 and part[0]
                                ]
                                translated = "".join(translated_parts).strip()
                                if translated:
                                    detected = data[2] if len(data) > 2 and isinstance(data[2], str) else source
                                    return {
                                        "success": True,
                                        "translated": translated,
                                        "source_lang": detected,
                                        "target_lang": target,
                                    }
                except Exception:
                    log.exception("translate_text failed")

                # 2. Secondary: Google Translate Client API (dict-chrome-ex)
                try:
                    url = "https://clients5.google.com/translate_a/t"
                    params = {
                        "client": "dict-chrome-ex",
                        "sl": source,
                        "tl": target,
                        "q": text,
                        "tbb": "1",
                        "ie": "UTF-8",
                        "oe": "UTF-8",
                    }
                    async with session.get(url, params=params, headers=headers) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            translated = None
                            if isinstance(data, list) and len(data) > 0:
                                first = data[0]
                                if isinstance(first, str):
                                    translated = first.strip()
                                elif isinstance(first, list) and len(first) > 0 and isinstance(first[0], str):
                                    translated = first[0].strip()
                            elif isinstance(data, str):
                                translated = data.strip()

                            if translated:
                                return {
                                    "success": True,
                                    "translated": translated,
                                    "source_lang": source,
                                    "target_lang": target,
                                }
                except Exception:
                    log.exception("translate_text failed")

                # 3. Tertiary: Google Translate Mobile Web
                try:
                    url = "https://translate.google.com/m"
                    params = {
                        "sl": source,
                        "tl": target,
                        "hl": target,
                        "q": text,
                    }
                    async with session.get(url, params=params, headers=headers) as resp:
                        if resp.status == 200:
                            html_text = await resp.text()
                            match = re.search(
                                r'<div[^>]*class=["\'](?:result-container|t0)["\'][^>]*>(.*?)</div>',
                                html_text,
                                re.DOTALL | re.IGNORECASE,
                            )
                            if match:
                                clean_text = html.unescape(match.group(1)).strip()
                                clean_text = re.sub(r"<[^<]+?>", "", clean_text)
                                if clean_text:
                                    return {
                                        "success": True,
                                        "translated": clean_text,
                                        "source_lang": source,
                                        "target_lang": target,
                                    }
                except Exception:
                    log.exception("translate_text failed")

                # 4. Quaternary: MyMemory Translation API
                try:
                    url = "https://api.mymemory.translated.net/get"
                    langpair = f"{source}|{target}" if source != "auto" else f"autodetect|{target}"
                    params = {
                        "q": text,
                        "langpair": langpair,
                    }
                    async with session.get(url, params=params, headers=headers) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            if isinstance(data, dict):
                                res_data = data.get("responseData")
                                if isinstance(res_data, dict):
                                    trans_text = res_data.get("translatedText")
                                    if trans_text and not trans_text.startswith("MYMEMORY WARNING"):
                                        return {
                                            "success": True,
                                            "translated": html.unescape(trans_text).strip(),
                                            "source_lang": source,
                                            "target_lang": target,
                                        }
                except Exception:
                    log.exception("translate_text failed")

        except Exception as e:
            return {"success": False, "error": str(e)}

        return {"success": False, "error": "Translation service unavailable"}

    async def translate_context_callback(self, interaction: discord.Interaction, message: discord.Message):
        """Translate a message to English via right-click Apps > Translate."""
        final_text = (message.content or "").strip()
        if not final_text:
            return await embeds.interaction_respond(
                interaction,
                "This message has **no text** to translate",
                level="warn",
            )

        if len(final_text) > 2000:
            return await embeds.interaction_respond(
                interaction,
                "Text is too long to translate (**max 2000 characters**)",
                level="warn",
            )

        await interaction.response.defer()

        result = await self.translate_text(final_text, "en")
        if not result["success"]:
            return await embeds.interaction_respond(
                interaction,
                f"Translation failed: **{result['error']}**",
                level="deny",
            )

        source_name = get_language_name(result["source_lang"])
        target_name = get_language_name(result["target_lang"])

        embed_color = await embeds.getcolor_for_guild(self.bot, interaction.guild_id)
        embed = discord.Embed(color=embed_color)
        embed.set_author(
            name=interaction.user.name,
            icon_url=interaction.user.display_avatar.url,
        )
        embed.title = f"Translated from {source_name} to {target_name}"

        clean_translated = result["translated"].replace("```", "'''")
        embed.description = f"```{clean_translated}```"
        embed.set_footer(
            text="Google Translate",
            icon_url="https://cdn.discordapp.com/emojis/1385950785975746684.png",
        )

        await interaction.followup.send(
            view=layout_view(*embed_items(embed), accent=embed_color), allowed_mentions=ALLOWED_MENTIONS
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(Translate(bot))
