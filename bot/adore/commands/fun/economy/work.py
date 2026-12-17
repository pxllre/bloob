import asyncio
import logging
import random
from datetime import datetime, timedelta
from typing import Any

import discord
import embeds.embed as embeds
from discord import app_commands
from discord.ext import commands
from embeds.views import PagedCard
from utils.setup import emote, hybrid

log = logging.getLogger(__name__)

JOBS: dict[str, dict[str, Any]] = {
    "discord_mod": {
        "id": "discord_mod",
        "name": "Discord Mod",
        "aliases": ["discord mod", "discordmod", "mod"],
        "shifts_per_day": 0,
        "cooldown_min": 40,
        "shifts_to_unlock": 0,
        "salary": 85000,
        "work_item": "Ban Hammer",
        "work_item_id": "ban_hammer",
        "emoji": "🔨",
        "keywords": ["BAN", "MUTE", "KICK", "WARN", "RULES", "SLOWMODE"],
        "items": [("Ban Hammer", "Red", "🔴"), ("Mute Mic", "Blue", "🔵"), ("Server Rules", "Green", "🟢")],
    },
    "babysitter": {
        "id": "babysitter",
        "name": "Babysitter",
        "aliases": ["babysitter", "baby sitter"],
        "shifts_per_day": 0,
        "cooldown_min": 40,
        "shifts_to_unlock": 0,
        "salary": 90000,
        "work_item": "Baby",
        "work_item_id": "baby",
        "emoji": "🍼",
        "keywords": ["DIAPER", "BOTTLE", "NAPTIME", "CRIB", "RATTLE", "PACIFIER"],
        "items": [("Milk Bottle", "White", "⚪"), ("Teddy Bear", "Brown", "🟤"), ("Baby Crib", "Yellow", "🟡")],
    },
    "fast_food_cook": {
        "id": "fast_food_cook",
        "name": "Fast Food Cook",
        "aliases": ["fast food cook", "cook", "fastfoodcook", "fast food"],
        "shifts_per_day": 1,
        "cooldown_min": 43,
        "shifts_to_unlock": 0,
        "salary": 100000,
        "work_item": "Crunchy Taco",
        "work_item_id": "crunchy_taco",
        "emoji": "🍔",
        "keywords": ["BURGER", "FRIES", "FRYER", "NUGGETS", "PATTY", "SPATULA"],
        "items": [("Fryer Oil", "Yellow", "🟡"), ("Burger Patty", "Brown", "🟤"), ("Soda Cup", "Red", "🔴")],
    },
    "house_wife": {
        "id": "house_wife",
        "name": "House Wife",
        "aliases": ["house wife", "housewife", "homemaker"],
        "shifts_per_day": 1,
        "cooldown_min": 43,
        "shifts_to_unlock": 0,
        "salary": 110000,
        "work_item": "Used Diaper",
        "work_item_id": "used_diaper",
        "emoji": "🧹",
        "keywords": ["VACUUM", "LAUNDRY", "DISHES", "COOKING", "DUSTING", "MOP"],
        "items": [("Bleach Bottle", "Blue", "🔵"), ("Dust Cloth", "Yellow", "🟡"), ("Laundry Basket", "Green", "🟢")],
    },
    "twitch_streamer": {
        "id": "twitch_streamer",
        "name": "Twitch Streamer",
        "aliases": ["twitch streamer", "twitch", "streamer"],
        "shifts_per_day": 2,
        "cooldown_min": 46,
        "shifts_to_unlock": 20,
        "salary": 115000,
        "work_item": "Tip Jar",
        "work_item_id": "tip_jar",
        "emoji": "💜",
        "keywords": ["SUBSCRIBE", "DONATION", "BITCOIN", "EMOTES", "RAID", "CHAT"],
        "items": [("Webcam", "Black", "⚫"), ("Stream Deck", "Blue", "🔵"), ("Purple LED", "Purple", "🟣")],
    },
    "youtuber": {
        "id": "youtuber",
        "name": "YouTuber",
        "aliases": ["youtuber", "youtube"],
        "shifts_per_day": 2,
        "cooldown_min": 46,
        "shifts_to_unlock": 20,
        "salary": 125000,
        "work_item": "Like Button",
        "work_item_id": "like_button",
        "emoji": "▶️",
        "keywords": ["THUMBNAIL", "CLICKBAIT", "EDITING", "VLOG", "RENDER", "VIEWS"],
        "items": [("Camera Lens", "Black", "⚫"), ("Ring Light", "White", "⚪"), ("Like Button", "Red", "🔴")],
    },
    "hunter": {
        "id": "hunter",
        "name": "Professional Hunter",
        "aliases": ["professional hunter", "hunter"],
        "shifts_per_day": 3,
        "cooldown_min": 49,
        "shifts_to_unlock": 30,
        "salary": 130000,
        "work_item": "Ammo",
        "work_item_id": "ammo",
        "emoji": "🏹",
        "keywords": ["TRACKS", "RIFLE", "CAMOUFLAGE", "TRAP", "BOW", "PREY"],
        "items": [("Hunting Bow", "Brown", "🟤"), ("Camo Vest", "Green", "🟢"), ("Scope Lens", "Blue", "🔵")],
    },
    "fisherman": {
        "id": "fisherman",
        "name": "Professional Fisherman",
        "aliases": ["professional fisherman", "fisherman"],
        "shifts_per_day": 3,
        "cooldown_min": 49,
        "shifts_to_unlock": 30,
        "salary": 140000,
        "work_item": "Life Saver",
        "work_item_id": "life_saver",
        "emoji": "🎣",
        "keywords": ["TACKLE", "BAIT", "BOBBER", "LURE", "REEL", "NET"],
        "items": [("Fishing Rod", "Red", "🔴"), ("Tackle Box", "Blue", "🔵"), ("Rubber Boots", "Yellow", "🟡")],
    },
    "grave_digger": {
        "id": "grave_digger",
        "name": "Grave Digger",
        "aliases": ["grave digger", "gravedigger"],
        "shifts_per_day": 3,
        "cooldown_min": 49,
        "shifts_to_unlock": 30,
        "salary": 150000,
        "work_item": "Stolen Amulet",
        "work_item_id": "stolen_amulet",
        "emoji": "🪦",
        "keywords": ["SHOVEL", "COFFIN", "TOMBSTONE", "GRAVE", "BONES", "LANTERN"],
        "items": [("Iron Shovel", "Grey", "⚪"), ("Dim Lantern", "Yellow", "🟡"), ("Cemetery Dirt", "Brown", "🟤")],
    },
    "bartender": {
        "id": "bartender",
        "name": "Bartender",
        "aliases": ["bartender", "bar"],
        "shifts_per_day": 3,
        "cooldown_min": 49,
        "shifts_to_unlock": 40,
        "salary": 175000,
        "work_item": "Bottle of Whiskey",
        "work_item_id": "bottle_of_whiskey",
        "emoji": "🍸",
        "keywords": ["COCKTAIL", "SHAKER", "ICE", "TIP", "VODKA", "MARTINI"],
        "items": [("Wine Glass", "Red", "🔴"), ("Beer Mug", "Yellow", "🟡"), ("Cocktail Shaker", "Silver", "⚪")],
    },
    "robber": {
        "id": "robber",
        "name": "Robber",
        "aliases": ["robber", "thief"],
        "shifts_per_day": 3,
        "cooldown_min": 49,
        "shifts_to_unlock": 50,
        "salary": 180000,
        "work_item": "Robbers Mask",
        "work_item_id": "robber_mask",
        "emoji": "🎭",
        "keywords": ["CROWBAR", "DISGUISE", "VAULT", "LOOT", "GETAWAY", "STEALTH"],
        "items": [("Black Mask", "Black", "⚫"), ("Duffel Bag", "Green", "🟢"), ("Lockpick Set", "Silver", "⚪")],
    },
    "police_officer": {
        "id": "police_officer",
        "name": "Police Officer",
        "aliases": ["police officer", "police", "cop"],
        "shifts_per_day": 3,
        "cooldown_min": 49,
        "shifts_to_unlock": 60,
        "salary": 190000,
        "work_item": "Police Badge",
        "work_item_id": "police_badge",
        "emoji": "👮",
        "keywords": ["HANDCUFFS", "BADGE", "SIREN", "CRUISER", "PATROL", "ARREST"],
        "items": [("Patrol Siren", "Blue", "🔵"), ("Gold Badge", "Yellow", "🟡"), ("Nightstick", "Black", "⚫")],
    },
    "teacher": {
        "id": "teacher",
        "name": "Teacher",
        "aliases": ["teacher", "educator"],
        "shifts_per_day": 3,
        "cooldown_min": 49,
        "shifts_to_unlock": 80,
        "salary": 200000,
        "work_item": "A plus",
        "work_item_id": "a_plus",
        "emoji": "📚",
        "keywords": ["HOMEWORK", "CHALKBOARD", "DETENTION", "LESSON", "EXAM", "PENCIL"],
        "items": [("Grading Pen", "Red", "🔴"), ("Textbook", "Blue", "🔵"), ("School Desk", "Brown", "🟤")],
    },
    "musician": {
        "id": "musician",
        "name": "Musician",
        "aliases": ["musician", "artist"],
        "shifts_per_day": 3,
        "cooldown_min": 49,
        "shifts_to_unlock": 85,
        "salary": 205000,
        "work_item": "Musical Note",
        "work_item_id": "musical_note",
        "emoji": "🎵",
        "keywords": ["GUITAR", "DRUMS", "CHORD", "MICROPHONE", "CONCERT", "ENCORE"],
        "items": [("Electric Guitar", "Red", "🔴"), ("Drum Cymbals", "Yellow", "🟡"), ("Amp Box", "Black", "⚫")],
    },
    "pro_gamer": {
        "id": "pro_gamer",
        "name": "Pro Gamer",
        "aliases": ["pro gamer", "progamer", "gamer"],
        "shifts_per_day": 4,
        "cooldown_min": 52,
        "shifts_to_unlock": 100,
        "salary": 210000,
        "work_item": "Energy Drink",
        "work_item_id": "energy_drink",
        "emoji": "🎮",
        "keywords": ["HEADSHOT", "CLUTCH", "ESPORTS", "RGB", "MONITOR", "KEYBOARD"],
        "items": [("Gaming Mouse", "Red", "🔴"), ("RGB Pad", "Purple", "🟣"), ("Energy Can", "Green", "🟢")],
    },
    "manager": {
        "id": "manager",
        "name": "Manager",
        "aliases": ["manager", "boss"],
        "shifts_per_day": 4,
        "cooldown_min": 52,
        "shifts_to_unlock": 120,
        "salary": 215000,
        "work_item": "Motivational Poster",
        "work_item_id": "motivational_poster",
        "emoji": "👔",
        "keywords": ["MEETING", "BUDGET", "SYNERGY", "QUOTA", "DEADLINE", "PROMOTION"],
        "items": [("Clipboard", "Brown", "🟤"), ("Coffee Mug", "White", "⚪"), ("Suit Tie", "Blue", "🔵")],
    },
    "developer": {
        "id": "developer",
        "name": "Developer",
        "aliases": ["developer", "dev", "coder", "programmer"],
        "shifts_per_day": 4,
        "cooldown_min": 52,
        "shifts_to_unlock": 150,
        "salary": 220000,
        "work_item": "Binary",
        "work_item_id": "binary",
        "emoji": "💻",
        "keywords": ["PYTHON", "DEPLOY", "DEBUG", "GITHUB", "SYNTAX", "DATABASE"],
        "items": [("Code Terminal", "Green", "🟢"), ("Mechanical Keys", "Blue", "🔵"), ("Server Rack", "Black", "⚫")],
    },
    "day_trader": {
        "id": "day_trader",
        "name": "Day Trader",
        "aliases": ["day trader", "daytrader", "trader"],
        "shifts_per_day": 5,
        "cooldown_min": 55,
        "shifts_to_unlock": 175,
        "salary": 225000,
        "work_item": "Stonk Machine",
        "work_item_id": "stonk_machine",
        "emoji": "📈",
        "keywords": ["STONKS", "CANDLESTICK", "BULL", "BEAR", "CRYPTO", "PORTFOLIO"],
        "items": [("Green Candle", "Green", "🟢"), ("Red Candle", "Red", "🔴"), ("Wall Street Bell", "Yellow", "🟡")],
    },
    "santa_claus": {
        "id": "santa_claus",
        "name": "Santa Claus",
        "aliases": ["santa claus", "santa"],
        "shifts_per_day": 5,
        "cooldown_min": 55,
        "shifts_to_unlock": 185,
        "salary": 230000,
        "work_item": "Stocking",
        "work_item_id": "stocking",
        "emoji": "🎅",
        "keywords": ["SLEIGH", "REINDEER", "PRESENTS", "CHIMNEY", "ELVES", "NORTHPOLE"],
        "items": [("Santa Hat", "Red", "🔴"), ("Gift Ribbon", "Green", "🟢"), ("Snowball", "White", "⚪")],
    },
    "politician": {
        "id": "politician",
        "name": "Politician",
        "aliases": ["politician", "senator", "mayor"],
        "shifts_per_day": 5,
        "cooldown_min": 55,
        "shifts_to_unlock": 200,
        "salary": 240000,
        "work_item": "Stack of Cash",
        "work_item_id": "stack_of_cash",
        "emoji": "🏛️",
        "keywords": ["CAMPAIGN", "BRIBE", "SPEECH", "VOTES", "CONGRESS", "SCANDAL"],
        "items": [("Podium Mic", "Black", "⚫"), ("Flag Lapel", "Blue", "🔵"), ("Campaign Brief", "Red", "🔴")],
    },
    "veterinarian": {
        "id": "veterinarian",
        "name": "Veterinarian",
        "aliases": ["veterinarian", "vet"],
        "shifts_per_day": 5,
        "cooldown_min": 55,
        "shifts_to_unlock": 200,
        "salary": 250000,
        "work_item": "Pet Collar",
        "work_item_id": "pet_collar",
        "emoji": "🐶",
        "keywords": ["VACCINE", "PUPPY", "KITTEN", "SURGERY", "COLLAR", "BANDAGE"],
        "items": [("Pet Collar", "Red", "🔴"), ("Pet Treat", "Brown", "🟤"), ("Medical Scrubs", "Green", "🟢")],
    },
    "pharmacist": {
        "id": "pharmacist",
        "name": "Pharmacist",
        "aliases": ["pharmacist", "chemist"],
        "shifts_per_day": 5,
        "cooldown_min": 55,
        "shifts_to_unlock": 210,
        "salary": 260000,
        "work_item": "Meme Pills",
        "work_item_id": "meme_pills",
        "emoji": "💊",
        "keywords": ["PRESCRIPTION", "CAPSULE", "DOSAGE", "TABLETS", "REFILL", "SYRUP"],
        "items": [("Pill Bottle", "Orange", "🟠"), ("Liquid Dropper", "Blue", "🔵"), ("Medical Coat", "White", "⚪")],
    },
    "shopkeeper": {
        "id": "shopkeeper",
        "name": "Dank Memer Shopkeeper",
        "aliases": ["dank memer shopkeeper", "shopkeeper", "dank shopkeeper"],
        "shifts_per_day": 5,
        "cooldown_min": 55,
        "shifts_to_unlock": 225,
        "salary": 270000,
        "work_item": "Shop Coupon",
        "work_item_id": "shop_coupon",
        "emoji": "🏪",
        "keywords": ["REGISTER", "DISCOUNT", "RECEIPT", "RESTOCK", "SHELVES", "BARCODE"],
        "items": [
            ("Barcode Scanner", "Black", "⚫"),
            ("Coupon Paper", "Green", "🟢"),
            ("Shopping Cart", "Yellow", "🟡"),
        ],
    },
    "lawyer": {
        "id": "lawyer",
        "name": "Lawyer",
        "aliases": ["lawyer", "attorney"],
        "shifts_per_day": 6,
        "cooldown_min": 58,
        "shifts_to_unlock": 250,
        "salary": 280000,
        "work_item": "Law Degree",
        "work_item_id": "law_degree",
        "emoji": "⚖️",
        "keywords": ["OBJECTION", "EVIDENCE", "COURT", "VERDICT", "JURY", "GAVEL"],
        "items": [("Court Gavel", "Brown", "🟤"), ("Legal Brief", "Yellow", "🟡"), ("Briefcase", "Black", "⚫")],
    },
    "doctor": {
        "id": "doctor",
        "name": "Doctor",
        "aliases": ["doctor", "physician", "doc"],
        "shifts_per_day": 6,
        "cooldown_min": 58,
        "shifts_to_unlock": 280,
        "salary": 290000,
        "work_item": "Vaccine",
        "work_item_id": "vaccine",
        "emoji": "🩺",
        "keywords": ["STETHOSCOPE", "VITALS", "DIAGNOSIS", "HOSPITAL", "SURGERY", "PATIENT"],
        "items": [("Stethoscope", "Blue", "🔵"), ("Syringe", "Red", "🔴"), ("Hospital Scrubs", "Green", "🟢")],
    },
    "scientist": {
        "id": "scientist",
        "name": "Scientist",
        "aliases": ["scientist", "researcher"],
        "shifts_per_day": 6,
        "cooldown_min": 58,
        "shifts_to_unlock": 300,
        "salary": 300000,
        "work_item": "Beaker of Sus Fluid",
        "work_item_id": "beaker_of_sus_fluid",
        "emoji": "🧪",
        "keywords": ["MICROSCOPE", "CHEMICAL", "LABCOAT", "BEAKER", "FORMULA", "REACTION"],
        "items": [("Flask Liquid", "Purple", "🟣"), ("Lab Coat", "White", "⚪"), ("Test Tube", "Green", "🟢")],
    },
    "ghost": {
        "id": "ghost",
        "name": "Ghost",
        "aliases": ["ghost", "spook"],
        "shifts_per_day": 6,
        "cooldown_min": 58,
        "shifts_to_unlock": 350,
        "salary": 310000,
        "work_item": "Ectoplasm",
        "work_item_id": "ectoplasm",
        "emoji": "👻",
        "keywords": ["HAUNTING", "ECTOPLASM", "BOO", "PHANTOM", "POLTERGEIST", "SPOOK"],
        "items": [("Ecto Slime", "Green", "🟢"), ("Floating Sheet", "White", "⚪"), ("Ghostly Flame", "Blue", "🔵")],
    },
    "adventurer": {
        "id": "adventurer",
        "name": "Adventurer",
        "aliases": ["adventurer", "explorer"],
        "shifts_per_day": 6,
        "cooldown_min": 58,
        "shifts_to_unlock": 350,
        "salary": 315000,
        "work_item": "Adventure Compass",
        "work_item_id": "adventure_compass",
        "emoji": "🧭",
        "keywords": ["TREASURE", "EXPEDITION", "DUNGEON", "MAP", "COMPASS", "RELIC"],
        "items": [("Gold Compass", "Yellow", "🟡"), ("Leather Map", "Brown", "🟤"), ("Torch Flame", "Orange", "🟠")],
    },
}

WORK_LIST_PAGES = [
    {
        "page": 1,
        "jobs": ["discord_mod", "babysitter", "fast_food_cook", "house_wife"],
    },
    {
        "page": 2,
        "jobs": ["twitch_streamer", "youtuber", "hunter", "fisherman"],
    },
    {
        "page": 3,
        "jobs": ["grave_digger", "bartender", "robber", "police_officer"],
    },
    {
        "page": 4,
        "jobs": ["teacher", "musician", "pro_gamer", "manager"],
    },
    {
        "page": 5,
        "jobs": ["developer", "day_trader", "santa_claus", "politician"],
    },
    {
        "page": 6,
        "jobs": ["veterinarian", "pharmacist", "shopkeeper", "lawyer"],
    },
    {
        "page": 7,
        "jobs": ["doctor", "scientist", "ghost", "adventurer"],
    },
]

SUCCESS_FLAVORS = [
    "Your boss smiled awkwardly and handed you your check before quickly rushing back into their office.",
    "You violently clicked your mouse whenever anyone walked past your desk. Management was thoroughly impressed.",
    "You solved a major company issue by unplugging the router and plugging it back in.",
    "You successfully dodged all productive work and claimed full credit on the final slide deck.",
    "A legendary shift! Even the office coffee machine didn't taste like swamp water today.",
    "You automated your entire 40-minute shift with a 3-line python script and took a nap.",
]

FAIL_FLAVORS = [
    "You accidentally replied-all with a cursed meme. Your boss deducted your pay out of pure despair.",
    "You got caught watching 4K cat videos in the company conference room.",
    "You tripped over an extension cord and wiped out the entire local subnet.",
    "You fell asleep during the standup meeting and snored directly into the CEO's ear.",
    "Sub-par performance! Your boss handed you 1/3 of your pay in pennies and sighed deeply.",
    "You panicked, pressed every single button at once, and set off the fire alarm.",
]


def work_list_items(author: discord.Member, total_shifts: int, page: int) -> list[discord.ui.Item]:
    """One page of the work list: a header with the author's avatar, then a block per job."""
    page_info = WORK_LIST_PAGES[page]
    items: list[discord.ui.Item] = [
        discord.ui.Section(
            discord.ui.TextDisplay(f"## Work List - Page {page_info['page']}/7"),
            discord.ui.TextDisplay(f"-# {author.name}"),
            discord.ui.TextDisplay("Apply for a job with `/work apply <job>`!"),
            accessory=discord.ui.Thumbnail(author.display_avatar.url),
        )
    ]
    for job_id in page_info["jobs"]:
        job = JOBS[job_id]
        is_unlocked = total_shifts >= job["shifts_to_unlock"]
        status_tag = "Unlocked" if is_unlocked else "Locked"
        items.append(discord.ui.Separator())
        items.append(
            discord.ui.TextDisplay(
                f"**{job['name']} — {status_tag}**\n"
                f"> Salary: **{job['salary']:,}** coins/shift\n"
                f"> Cooldown: **{job['cooldown_min']} min** · Req/day: **{job['shifts_per_day']}**\n"
                f"> Unlocks at: **{job['shifts_to_unlock']}** total shifts · Drop: `{job['work_item']}`"
            )
        )

    items.append(discord.ui.TextDisplay(f"-# Your completed shifts: {total_shifts} | Page {page + 1}/7"))
    return items


class WorkShiftLayoutView(discord.ui.LayoutView):
    def __init__(
        self,
        cog: "Work",
        author: discord.Member,
        job: dict[str, Any],
        minigame_type: str,
        timeout: float = 45.0,
    ):
        super().__init__(timeout=timeout)
        self.cog = cog
        self.author = author
        self.job = job
        self.minigame_type = minigame_type
        self.resolved = False
        self.message: discord.Message | None = None

        self.buttons: list[discord.ui.Button] = []
        self.correct_choice = ""
        self.setup_minigame()

    # Expanded emoji pools for harder memory games
    _EMOJI_POOLS = {
        "faces": [
            "😭",
            "😂",
            "🥺",
            "😡",
            "😴",
            "🤡",
            "🥳",
            "🤔",
            "😎",
            "😱",
            "🤯",
            "💀",
            "🤤",
            "🥶",
            "🥵",
            "😈",
            "😇",
            "🤮",
            "🤫",
            "🤠",
            "🤢",
            "🤩",
            "🤪",
            "🥱",
            "😷",
            "🤓",
            "🫠",
            "🫥",
            "🥹",
            "🫡",
        ],
        "animals": [
            "🐶",
            "🐱",
            "🐭",
            "🐹",
            "🐰",
            "🦊",
            "🐻",
            "🐼",
            "🐨",
            "🐯",
            "🦁",
            "🐮",
            "🐷",
            "🐸",
            "🐵",
            "🐔",
            "🐧",
            "🐦",
            "🐤",
            "🦆",
            "🦅",
            "🦉",
            "🦇",
            "🐺",
            "🐗",
            "🐴",
            "🦄",
            "🐝",
            "🐛",
            "🦋",
        ],
        "food": [
            "🍎",
            "🍐",
            "🍊",
            "🍋",
            "🍌",
            "🍉",
            "🍇",
            "🍓",
            "🫐",
            "🍈",
            "🍒",
            "🍑",
            "🍍",
            "🥝",
            "🍅",
            "🥑",
            "🍆",
            "🥔",
            "🥕",
            "🌽",
            "🌶️",
            "🫑",
            "🥒",
            "🥬",
            "🥦",
            "🧄",
            "🧅",
            "🍄",
            "🥜",
            "🌰",
        ],
        "objects": [
            "⌚",
            "📱",
            "💻",
            "⌨️",
            "🖥️",
            "🖨️",
            "🖱️",
            "🖲️",
            "🕹️",
            "🗜️",
            "💽",
            "💾",
            "💿",
            "📀",
            "📼",
            "📷",
            "📸",
            "📹",
            "🎥",
            "📽️",
            "🎞️",
            "📞",
            "☎️",
            "📟",
            "📠",
            "📺",
            "📻",
            "🎙️",
            "🎚️",
            "🎛️",
        ],
        "nature": [
            "🌵",
            "🎄",
            "🌲",
            "🌳",
            "🌴",
            "🪵",
            "🌱",
            "🌿",
            "☘️",
            "🍀",
            "🎍",
            "🪴",
            "🎋",
            "🍃",
            "🍂",
            "🍁",
            "🍄",
            "🌾",
            "💐",
            "🌷",
            "🌹",
            "🥀",
            "🌺",
            "🌸",
            "🌼",
            "🌻",
            "🌞",
            "🌝",
            "🌛",
            "🌜",
        ],
        "activities": [
            "⚽",
            "🏀",
            "🏈",
            "⚾",
            "🥎",
            "🎾",
            "🏐",
            "🏉",
            "🥏",
            "🎱",
            "🪀",
            "🏓",
            "🏸",
            "🏒",
            "🏑",
            "🥍",
            "🏏",
            "🪃",
            "🥅",
            "⛳",
            "🪁",
            "🏹",
            "🎣",
            "🤿",
            "🥊",
            "🥋",
            "🎽",
            "🛹",
            "🛼",
            "🛷",
        ],
        "travel": [
            "🚗",
            "🚕",
            "🚙",
            "🚌",
            "🚎",
            "🏎️",
            "🚓",
            "🚑",
            "🚒",
            "🚐",
            "🚚",
            "🚛",
            "🚜",
            "✈️",
            "🛩️",
            "🚀",
            "🛸",
            "🚁",
            "⛵",
            "🚤",
            "🛶",
            "🚂",
            "🚆",
            "🚇",
            "🚈",
            "🚊",
            "🚲",
            "🛴",
            "🛵",
            "🏍️",
        ],
        "symbols": [
            "⭐",
            "🌟",
            "✨",
            "⚡",
            "🔥",
            "💧",
            "❄️",
            "☀️",
            "🌈",
            "☁️",
            "🍀",
            "🎲",
            "🎯",
            "🧩",
            "🪙",
            "🔔",
            "🔑",
            "🧿",
            "🌀",
            "♠️",
            "♥️",
            "♦️",
            "♣️",
            "🟠",
            "🟣",
            "🔺",
            "🔻",
            "🔷",
            "🔶",
            "🛑",
        ],
    }

    def _get_random_emojis(self, count: int) -> list[str]:
        """Pick `count` unique emojis from all pools combined."""
        all_emojis = []
        for pool in self._EMOJI_POOLS.values():
            all_emojis.extend(pool)
        random.shuffle(all_emojis)
        return all_emojis[:count]

    def setup_minigame(self):
        if self.minigame_type == "emoji_match":
            target = random.choice(self._get_random_emojis(1))
            self.correct_choice = target

            unlock_score = int(self.job.get("shifts_to_unlock", 0))
            if unlock_score >= 200:
                self.emoji_memory_seconds = 2.0
                self.emoji_choice_count = 12
            elif unlock_score >= 80:
                self.emoji_memory_seconds = 2.5
                self.emoji_choice_count = 11
            else:
                self.emoji_memory_seconds = 3.0
                self.emoji_choice_count = 10

            choices = [target]
            pool = self._get_random_emojis(90)
            for cand in pool:
                if cand not in choices:
                    choices.append(cand)
                if len(choices) >= self.emoji_choice_count:
                    break
            random.shuffle(choices)
            self.emoji_choices = choices

            sec = f"{self.emoji_memory_seconds:g}"
            self.prompt_text = (
                f"### {emote.bloob} Work Shift: Emoji Memory\n"
                f"-# Memorize this emoji. It will vanish in **{sec} seconds**.\n\n"
                f"# {target}\n\n"
                f"-# Get ready to choose from **{len(self.emoji_choices)} options**."
            )
            placeholder = discord.ui.Button(label="Memorizing...", style=discord.ButtonStyle.secondary, disabled=True)
            self.buttons = [placeholder]

        elif self.minigame_type == "soccer":
            # 5-way penalty: much harder than 3-way
            directions = ["Far Left", "Left", "Center", "Right", "Far Right"]
            keeper_choice = random.choice(directions)
            self.correct_choice = "not_" + keeper_choice

            self.prompt_text = (
                f"### {emote.bloob} Work Shift: Penalty Kick\n"
                "-# The goalkeeper is reading your eyes. Pick where to shoot.\n\n"
                "🥅 🧤 🥅\n\n"
                "-# Choose from **5 angles** to score."
            )
            for d in directions:
                btn = discord.ui.Button(label=d, style=discord.ButtonStyle.primary)
                btn.callback = self.make_soccer_callback(d, keeper_choice)
                self.buttons.append(btn)

        elif self.minigame_type == "basketball":
            # 5 shot types: much harder than 3
            shots = ["Left Corner", "Left Wing", "Center", "Right Wing", "Right Corner"]
            block_choice = random.choice(shots)
            self.correct_choice = "not_" + block_choice

            self.prompt_text = (
                f"### {emote.bloob} Work Shift: 3-Point Contest\n"
                "-# The defender is switching fast. Choose your spot.\n\n"
                "🏀 🛡️ 🗑️\n\n"
                "-# Pick from **5 positions** before the shot clock expires."
            )
            for s in shots:
                btn = discord.ui.Button(label=s, style=discord.ButtonStyle.primary)
                btn.callback = self.make_bball_callback(s, block_choice)
                self.buttons.append(btn)

        elif self.minigame_type == "word_order":
            kw_pool = list(self.job["keywords"])
            random.shuffle(kw_pool)
            # 5 words instead of 3 = much harder
            chosen = kw_pool[:5]
            pos = random.choice([1, 2, 3, 4, 5])
            self.correct_choice = chosen[pos - 1]

            pos_names = {1: "FIRST", 2: "SECOND", 3: "THIRD", 4: "FOURTH", 5: "FIFTH"}
            arrow = " -> "
            sequence = arrow.join(f"**{w}**" for w in chosen)
            self.prompt_text = (
                f"### {emote.bloob} Work Shift: Keyword Recall\n"
                f"-# Memorize this **5-word** sequence:\n\n"
                f"{sequence}\n\n"
                f"-# Question: Which word was **{pos_names[pos]}**?"
            )
            shuffled = list(chosen)
            random.shuffle(shuffled)
            for w in shuffled:
                btn = discord.ui.Button(label=w, style=discord.ButtonStyle.secondary)
                btn.callback = self.make_callback(w)
                self.buttons.append(btn)

        elif self.minigame_type == "reaction":
            # New reaction-speed minigame
            self.reaction_target = random.choice(["red", "green", "blue", "yellow"])
            self.correct_choice = self.reaction_target
            colors = ["red", "green", "blue", "yellow"]
            color_emojis = {"red": "🔴", "green": "🟢", "blue": "🔵", "yellow": "🟡"}

            self.prompt_text = (
                f"### {emote.bloob} Work Shift: Color Reflex\n"
                "-# A color will flash when the timer ends. Be ready.\n\n"
                "# ?\n\n"
                "-# Wait for it, then tap the matching color."
            )
            placeholder = discord.ui.Button(label="Wait for it...", style=discord.ButtonStyle.secondary, disabled=True)
            self.buttons = [placeholder]
            self.reaction_colors = colors
            self.reaction_emojis = color_emojis

        elif self.minigame_type == "quick_math":
            # New quick math minigame
            ops = [("+", lambda a, b: a + b), ("-", lambda a, b: a - b), ("×", lambda a, b: a * b)]
            op_symbol, op_func = random.choice(ops)
            if op_symbol == "×":
                a, b = random.randint(2, 12), random.randint(2, 12)
            elif op_symbol == "-":
                a = random.randint(10, 50)
                b = random.randint(1, a)
            else:
                a, b = random.randint(10, 50), random.randint(5, 30)
            correct = op_func(a, b)
            self.correct_choice = str(correct)

            # Generate 4 wrong answers close to correct
            wrong = set()
            while len(wrong) < 4:
                delta = random.randint(-10, 10)
                if delta != 0:
                    cand = correct + delta
                    if cand >= 0:
                        wrong.add(cand)
            choices = list(wrong)[:4] + [correct]
            random.shuffle(choices)

            self.prompt_text = (
                f"### {emote.bloob} Work Shift: Quick Math\n"
                f"-# Solve this equation before time runs out.\n\n"
                f"# {a} {op_symbol} {b} = ?\n\n"
                f"-# Pick the correct answer."
            )
            for c in choices:
                btn = discord.ui.Button(label=str(c), style=discord.ButtonStyle.secondary)
                btn.callback = self.make_callback(str(c))
                self.buttons.append(btn)

        else:  # colors
            items = list(self.job["items"])
            target_item, target_color, target_emoji = random.choice(items)
            self.correct_choice = target_color

            item_lines = "\n".join(f"• **{item_name}**: {c_name} {c_emoji}" for item_name, c_name, c_emoji in items)
            self.prompt_text = (
                f"### {emote.bloob} Work Shift: Color Match\n"
                f"-# Match the item with its assigned color:\n\n"
                f"{item_lines}\n\n"
                f"-# Question: What color was **{target_item}**?"
            )
            color_choices = list(set(c_name for _, c_name, _ in items))
            random.shuffle(color_choices)
            for c_name in color_choices:
                btn = discord.ui.Button(label=c_name, style=discord.ButtonStyle.secondary)
                btn.callback = self.make_callback(c_name)
                self.buttons.append(btn)

        self.rebuild(self.prompt_text)

    def set_message(self, msg: discord.Message):
        self.message = msg
        if self.minigame_type == "emoji_match":
            asyncio.create_task(self.start_emoji_timer())
        elif self.minigame_type == "reaction":
            asyncio.create_task(self.start_reaction_timer())

    async def start_emoji_timer(self):
        wait_seconds = getattr(self, "emoji_memory_seconds", 3.0)
        await asyncio.sleep(wait_seconds)
        if self.resolved or not self.message:
            return

        self.prompt_text = (
            f"### {emote.bloob} Work Shift: Emoji Memory\n"
            f"-# Which emoji was shown moments ago?\n\n"
            f"# ?\n\n"
            f"-# Pick the match from **{len(self.emoji_choices)} options** below."
        )
        self.buttons = []
        for c in self.emoji_choices:
            btn = discord.ui.Button(label=c, style=discord.ButtonStyle.secondary)
            btn.callback = self.make_callback(c)
            self.buttons.append(btn)

        self.rebuild(self.prompt_text)
        try:
            await self.message.edit(view=self)
        except Exception as e:
            print(f"[Work] failed to update emoji game after timer: {e}")

    async def start_reaction_timer(self):
        await asyncio.sleep(random.uniform(1.4, 2.6))
        if self.resolved or not self.message:
            return

        random.shuffle(self.reaction_colors)
        target_emoji = self.reaction_emojis.get(self.reaction_target, "")
        self.prompt_text = (
            f"### {emote.bloob} Work Shift: Color Reflex\n"
            f"-# Tap the matching color **now**.\n\n"
            f"# {target_emoji} {self.reaction_target.title()}\n\n"
            f"-# One tap. No hesitation."
        )

        self.buttons = []
        for c in self.reaction_colors:
            btn = discord.ui.Button(
                label=c.title(),
                emoji=self.reaction_emojis.get(c, "🎯"),
                style=discord.ButtonStyle.secondary,
            )
            btn.callback = self.make_callback(c)
            self.buttons.append(btn)

        self.rebuild(self.prompt_text)
        try:
            await self.message.edit(view=self)
        except Exception as e:
            print(f"[Work] failed to reveal reaction prompt: {e}")

    def rebuild(self, text: str, disabled: bool = False):
        self.clear_items()
        container = discord.ui.Container(accent_colour=None)
        container.add_item(discord.ui.TextDisplay(text))
        container.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))

        if disabled:
            for b in self.buttons:
                b.disabled = True

        if len(self.buttons) == 6:
            container.add_item(discord.ui.ActionRow(*self.buttons[:3]))
            container.add_item(discord.ui.ActionRow(*self.buttons[3:]))
        else:
            for i in range(0, len(self.buttons), 5):
                chunk = self.buttons[i : i + 5]
                if chunk:
                    container.add_item(discord.ui.ActionRow(*chunk))

        self.add_item(container)

    def make_callback(self, choice: str):
        async def cb(interaction: discord.Interaction):
            is_win = choice == self.correct_choice
            extra = f"The emoji was {self.correct_choice}!" if self.minigame_type == "emoji_match" else ""
            await self.resolve_minigame(interaction, is_win, extra=extra)

        return cb

    def make_soccer_callback(self, shot: str, keeper_dive: str):
        async def cb(interaction: discord.Interaction):
            is_win = shot != keeper_dive
            await self.resolve_minigame(interaction, is_win, extra=f"Goalkeeper dived {keeper_dive}!")

        return cb

    def make_bball_callback(self, shot: str, block: str):
        async def cb(interaction: discord.Interaction):
            is_win = shot != block
            await self.resolve_minigame(interaction, is_win, extra=f"Defender contested {block}!")

        return cb

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author.id:
            await embeds.interaction_respond(
                interaction, level="deny", description="This isn't your shift to complete!"
            )
            return False
        if self.resolved:
            await embeds.interaction_respond(interaction, level="warn", description="This shift has already ended!")
            return False
        return True

    async def resolve_minigame(self, interaction: discord.Interaction, is_win: bool, extra: str = ""):
        if self.resolved:
            return
        self.resolved = True
        self.cog._active_shifts.discard(self.author.id)

        try:
            # Recheck cooldown before payout to prevent concurrent payouts
            profile = await self.cog.get_user_job(self.author.id)
            last_shift = profile.get("last_shift")
            now = datetime.utcnow()
            if last_shift:
                if last_shift.tzinfo:
                    last_shift = last_shift.replace(tzinfo=None)
                cd_delta = timedelta(minutes=self.job["cooldown_min"])
                if (now - last_shift) < cd_delta:
                    self.rebuild(
                        f"### {emote.bloob} Shift Expired\n-# A shift was already processed on this account.",
                        disabled=True,
                    )
                    await interaction.response.edit_message(view=self)
                    await embeds.interaction_respond(
                        interaction, level="warn", description="A shift was already processed recently on your account."
                    )
                    return

            full_salary = self.job["salary"]
            payout = full_salary if is_win else (full_salary // 3)

            # Add earnings to wallet
            await self.cog.bot.economydb.add_wallet(self.author.id, payout)

            # Record shift stats in DB
            stats = await self.cog.record_shift(self.author.id, is_win, payout)

            # Item drop check (12% chance on win)
            item_drop_text = ""
            if is_win and hasattr(self.cog.bot, "inventorydb") and self.cog.bot.inventorydb:
                if random.random() < 0.12:
                    work_item_id = self.job["work_item_id"]
                    from commands.fun.economy._level import (
                        POWER_ITEM_IDS,
                        count_power_items,
                        get_level,
                        power_slot_limit,
                    )

                    if work_item_id in POWER_ITEM_IDS:
                        level = await get_level(self.cog.bot, self.author.id)
                        limit = power_slot_limit(level)
                        inv = await self.cog.bot.inventorydb.get_inventory(self.author.id)
                        used = count_power_items(inv)
                        if used >= limit:
                            from commands.fun.economy.store import STORE_ITEMS, get_sell_price

                            sell_val = get_sell_price(STORE_ITEMS.get(work_item_id))
                            if sell_val > 0:
                                await self.cog.bot.economydb.add_wallet(self.author.id, sell_val)
                            item_drop_text = (
                                f"\n**Lucky Shift:** Found 1x **{self.job['work_item']}**, "
                                f"but power slots are full ({used}/{limit}) — sold for **{sell_val:,}** coins."
                            )
                        else:
                            await self.cog.bot.inventorydb.add_item(self.author.id, work_item_id, 1)
                            item_drop_text = f"\n**Lucky Shift:** You found 1x **{self.job['work_item']}**."
                    else:
                        await self.cog.bot.inventorydb.add_item(self.author.id, work_item_id, 1)
                        item_drop_text = f"\n**Lucky Shift:** You found 1x **{self.job['work_item']}**."

            # Promotion / Star text
            promotion_text = ""
            if stats.get("promoted"):
                await self.cog.bot.economydb.add_wallet(self.author.id, 25000)
                promotion_text = "\n**Promotion:** You exceeded your daily quota and earned a **+25,000** coin bonus."
            if stats.get("star_earned"):
                await self.cog.bot.economydb.add_wallet(self.author.id, 250000)
                promotion_text += f"\n**Work Star:** You reached **{stats['work_stars']} Work Stars** (+250,000 bonus)."

            if is_win:
                flavor = random.choice(SUCCESS_FLAVORS)
                result_text = (
                    f"### {emote.bloob} Shift Complete\n"
                    f"{flavor}\n\n"
                    f"You earned **{self.cog.format_currency(payout)}** coins as a **{self.job['name']}**.{item_drop_text}{promotion_text}"
                )
                ephemeral_msg = f"Great shift! You earned **{self.cog.format_currency(payout)}** coins."
                status_level = "success"
            else:
                flavor = random.choice(FAIL_FLAVORS)
                if stats.get("fired"):
                    result_text = (
                        f"### {emote.bloob} Fired from {self.job['name']}\n"
                        f"**Pack your bags and hand in your badge.**\n\n"
                        f"You failed 3 shifts in a row today and were let go. "
                        f"You collected **{self.cog.format_currency(payout)}** coins on your way out."
                    )
                    ephemeral_msg = "You were fired after 3 consecutive failed shifts. Wait 6 hours to reapply."
                    status_level = "deny"
                else:
                    consec = stats.get("consecutive_fails", 1)
                    result_text = (
                        f"### {emote.bloob} Sub-Par Shift\n"
                        f"{flavor}\n\n"
                        f"You earned **{self.cog.format_currency(payout)}** coins (1/3 salary).\n"
                        f"-# Consecutive fails today: {consec}/3 (3 in a row results in firing)"
                    )
                    ephemeral_msg = f"Rough shift — you received **{self.cog.format_currency(payout)}** coins."
                    status_level = "warn"

            self.rebuild(result_text, disabled=True)
            await interaction.response.edit_message(view=self)
            await embeds.interaction_respond(interaction, ephemeral_msg, level=status_level)

        except Exception as e:
            print(f"[Work] resolve_minigame error: {e}")
            await embeds.interaction_respond(
                interaction, level="deny", description="An error occurred during shift processing."
            )

    async def on_timeout(self):
        self.cog._active_shifts.discard(self.author.id)
        if not self.resolved:
            self.resolved = True
            try:
                self.rebuild(
                    f"### {emote.bloob} Shift Timed Out\n-# You ran out of time and earned 0 coins.", disabled=True
                )
                if self.message:
                    await self.message.edit(view=self)
            except Exception:
                log.exception("on_timeout failed")


class Work(commands.Cog):
    """Career, jobs, and work shift system matching Dank Memer design."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.JOBS = JOBS
        self._active_shifts: set[int] = set()

    def format_currency(self, amount: int) -> str:
        return f"{int(amount):,}"

    async def get_user_job(self, user_id: int) -> dict:
        uid = int(user_id)
        if not self.bot.pg or not self.bot.pg.pool:
            return {}

        row = await self.bot.pg.fetchrow(
            "SELECT * FROM user_jobs WHERE user_id = $1",
            uid,
        )
        if not row:
            row = await self.bot.pg.fetchrow(
                """INSERT INTO user_jobs (user_id)
                   VALUES ($1)
                   ON CONFLICT (user_id) DO UPDATE SET updated_at = NOW()
                   RETURNING *""",
                uid,
            )
        data = dict(row)
        today = datetime.utcnow().date()
        last_day = data.get("last_day")
        if last_day and last_day < today:
            await self.bot.pg.execute(
                """UPDATE user_jobs
                   SET daily_shifts = 0, daily_fails = 0, consecutive_fails = 0, last_day = $2, updated_at = NOW()
                   WHERE user_id = $1""",
                uid,
                today,
            )
            data["daily_shifts"] = 0
            data["daily_fails"] = 0
            data["consecutive_fails"] = 0
            data["last_day"] = today
        return data

    async def apply_job(self, user_id: int, job_id: str):
        uid = int(user_id)
        await self.bot.pg.execute(
            """INSERT INTO user_jobs (user_id, job_id, updated_at)
               VALUES ($1, $2, NOW())
               ON CONFLICT (user_id) DO UPDATE SET
                   job_id = $2,
                   updated_at = NOW()""",
            uid,
            job_id,
        )

    async def resign_job(self, user_id: int):
        uid = int(user_id)
        await self.bot.pg.execute(
            """UPDATE user_jobs
               SET job_id = NULL, last_resigned = NOW(), updated_at = NOW()
               WHERE user_id = $1""",
            uid,
        )

    async def fire_user(self, user_id: int):
        uid = int(user_id)
        await self.bot.pg.execute(
            """UPDATE user_jobs
               SET job_id = NULL, last_fired = NOW(), consecutive_fails = 0, updated_at = NOW()
               WHERE user_id = $1""",
            uid,
        )

    async def record_shift(self, user_id: int, success: bool, salary: int) -> dict:
        uid = int(user_id)
        now = datetime.utcnow()
        today = now.date()
        profile = await self.get_user_job(uid)

        total_shifts = profile.get("total_shifts", 0) + (1 if success else 0)
        daily_shifts = profile.get("daily_shifts", 0) + (1 if success else 0)
        daily_fails = profile.get("daily_fails", 0) + (0 if success else 1)
        consecutive_fails = 0 if success else (profile.get("consecutive_fails", 0) + 1)
        promotions = profile.get("promotions", 0)
        work_stars = profile.get("work_stars", 0)
        promoted = False
        star_earned = False

        if success:
            job_id = profile.get("job_id")
            job = JOBS.get(job_id) if job_id else None
            if job and daily_shifts > job["shifts_per_day"] and random.random() < 0.25:
                promotions += 1
                promoted = True
                if promotions % 10 == 0:
                    work_stars += 1
                    star_earned = True

        fired = consecutive_fails >= 3
        job_id = None if fired else profile.get("job_id")
        last_fired = now if fired else profile.get("last_fired")

        await self.bot.pg.execute(
            """UPDATE user_jobs
               SET total_shifts = $2,
                   daily_shifts = $3,
                   daily_fails = $4,
                   consecutive_fails = $5,
                   promotions = $6,
                   work_stars = $7,
                   last_shift = $8,
                   job_id = $9,
                   last_fired = $10,
                   last_day = $11,
                   updated_at = NOW()
               WHERE user_id = $1""",
            uid,
            total_shifts,
            daily_shifts,
            daily_fails,
            consecutive_fails,
            promotions,
            work_stars,
            now,
            job_id,
            last_fired,
            today,
        )

        return {
            "success": success,
            "salary": salary,
            "total_shifts": total_shifts,
            "daily_shifts": daily_shifts,
            "consecutive_fails": consecutive_fails,
            "promotions": promotions,
            "work_stars": work_stars,
            "promoted": promoted,
            "star_earned": star_earned,
            "fired": fired,
        }

    def find_job(self, query: str) -> dict[str, Any] | None:
        clean = query.lower().strip()
        for j_id, j in JOBS.items():
            if clean == j_id or clean == j["name"].lower():
                return j
            if clean in [a.lower() for a in j["aliases"]]:
                return j
        # Partial match
        for j in JOBS.values():
            if clean in j["name"].lower():
                return j
        return None

    @hybrid.group(
        name="work",
        aliases=["job"],
        invoke_without_command=True,
        description="Work shifts, earn salaries, and climb the corporate ladder",
        syntax="{prefix}work (list|apply|shift|resign|stars)",
        example="{prefix}work",
        bot="none",
    )
    async def work(self, ctx: commands.Context, *, job_arg: str | None = None):
        """Work shift by default, or redirect to apply if job name given."""
        if ctx.invoked_subcommand is None:
            if job_arg:
                found = self.find_job(job_arg)
                if found:
                    return await self.apply(ctx, job_name=job_arg)
            await self.shift(ctx)

    @work.command(
        name="list",
        aliases=["jobs", "all"],
        description="View all 28 available jobs across 7 pages",
        syntax="{prefix}work list",
        example="{prefix}work list",
        bot="none",
    )
    async def list_jobs(self, ctx: commands.Context):
        """View all available jobs in a paginated card."""
        profile = await self.get_user_job(ctx.author.id)
        total_shifts = profile.get("total_shifts", 0)
        view = PagedCard(
            ctx.author.id,
            len(WORK_LIST_PAGES),
            lambda page: work_list_items(ctx.author, total_shifts, page),
        )
        view.message = await ctx.send(view=view, allowed_mentions=discord.AllowedMentions.none())

    @work.command(
        name="apply",
        aliases=["hire", "join"],
        description="Apply for a job you have unlocked",
        syntax="{prefix}work apply <job>",
        example="{prefix}work apply discord mod",
        bot="none",
    )
    @app_commands.describe(job_name="The job to apply for, see /work list")
    async def apply(self, ctx: commands.Context, *, job_name: str | None = None):
        """Apply for a new career."""
        if not job_name:
            return await embeds.warn(ctx, "Please specify a job to apply for! View jobs with `/work list`.")

        job = self.find_job(job_name)
        if not job:
            return await embeds.deny(ctx, f"Could not find a job matching **{job_name}**! Check `/work list`.")

        profile = await self.get_user_job(ctx.author.id)
        now = datetime.utcnow()

        # Check if already employed
        current_job_id = profile.get("job_id")
        if current_job_id:
            current_job = JOBS.get(current_job_id, {}).get("name", current_job_id)
            return await embeds.warn(
                ctx,
                f"You already work as a **{current_job}**!\nUse `/work resign` first if you want to switch careers.",
            )

        # Check fired cooldown (6 hours)
        last_fired = profile.get("last_fired")
        if last_fired:
            if last_fired.tzinfo:
                last_fired = last_fired.replace(tzinfo=None)
            diff = now - last_fired
            if diff < timedelta(hours=6):
                rem_ts = int((last_fired + timedelta(hours=6)).timestamp())
                return await embeds.warn(ctx, f"You were recently fired! You must wait <t:{rem_ts}:R> before applying.")

        # Check resigned cooldown (3 hours)
        last_resigned = profile.get("last_resigned")
        if last_resigned:
            if last_resigned.tzinfo:
                last_resigned = last_resigned.replace(tzinfo=None)
            diff = now - last_resigned
            if diff < timedelta(hours=3):
                rem_ts = int((last_resigned + timedelta(hours=3)).timestamp())
                return await embeds.warn(ctx, f"You recently resigned! You must wait <t:{rem_ts}:R> before applying.")

        # Check shifts unlock requirement
        total_shifts = profile.get("total_shifts", 0)
        if total_shifts < job["shifts_to_unlock"]:
            return await embeds.deny(
                ctx,
                f"You need at least **{job['shifts_to_unlock']}** total completed shifts to work as a **{job['name']}**!\n"
                f"You currently have **{total_shifts}** shifts.",
            )

        # Apply!
        await self.apply_job(ctx.author.id, job["id"])
        return await embeds.success(
            ctx,
            f"**Hired!** You are now employed as a **{job['name']}**.\n\n"
            f"• Salary: **{self.format_currency(job['salary'])}** coins/shift\n"
            f"• Shift Cooldown: **{job['cooldown_min']} min**\n"
            f"• Work Item Drop: `{job['work_item']}`\n\n"
            f"-# Run `/work` or `/work shift` to start your first shift.",
        )

    @work.command(
        name="shift",
        aliases=["do"],
        description="Do a shift at your current job and earn your salary",
        syntax="{prefix}work shift",
        example="{prefix}work shift",
        bot="none",
    )
    async def shift(self, ctx: commands.Context):
        """Work a shift at your current job."""
        profile = await self.get_user_job(ctx.author.id)
        job_id = profile.get("job_id")
        if not job_id or job_id not in JOBS:
            return await embeds.warn(
                ctx,
                "You are currently unemployed! Use `/work list` to view jobs and `/work apply <job>` to get hired.",
            )

        job = JOBS[job_id]
        now = datetime.utcnow()

        if ctx.author.id in self._active_shifts:
            return await embeds.warn(
                ctx,
                "You already have an **active shift** in progress! Finish it before starting another.",
            )

        # Check shift cooldown
        last_shift = profile.get("last_shift")
        if last_shift:
            if last_shift.tzinfo:
                last_shift = last_shift.replace(tzinfo=None)
            cd_delta = timedelta(minutes=job["cooldown_min"])
            time_passed = now - last_shift
            if time_passed < cd_delta:
                unix_ts = int((last_shift + cd_delta).timestamp())
                return await embeds.warn(
                    ctx, f"You are exhausted from your last shift! You can work again <t:{unix_ts}:R>"
                )

        # Pick random minigame from the 7 supported types
        minigames = [
            "emoji_match",
            "soccer",
            "basketball",
            "word_order",
            "colors",
            "reaction",
            "quick_math",
        ]
        chosen_mg = random.choice(minigames)

        self._active_shifts.add(ctx.author.id)
        view = WorkShiftLayoutView(self, ctx.author, job, chosen_mg)
        msg = await ctx.send(view=view)
        view.set_message(msg)

    @work.command(
        name="resign",
        aliases=["quit"],
        description="Resign from your current job (3-hour cooldown)",
        syntax="{prefix}work resign",
        example="{prefix}work resign",
        bot="none",
    )
    async def resign(self, ctx: commands.Context):
        """Resign from your current job."""
        profile = await self.get_user_job(ctx.author.id)
        job_id = profile.get("job_id")
        if not job_id or job_id not in JOBS:
            return await embeds.warn(ctx, "You are currently unemployed! Find a career with `/work list`.")

        job_name = JOBS[job_id]["name"]
        await self.resign_job(ctx.author.id)
        return await embeds.success(
            ctx,
            f"You resigned from your job as a **{job_name}**.\n"
            f"-# You must wait **3 hours** before applying for a new job.",
        )

    @work.command(
        name="stars",
        aliases=["stats", "profile", "star"],
        description="View your career stats, promotions, and work stars",
        syntax="{prefix}work stars",
        example="{prefix}work stars",
        bot="none",
    )
    async def stars(self, ctx: commands.Context):
        """View career milestones and stats."""
        profile = await self.get_user_job(ctx.author.id)
        job_id = profile.get("job_id")
        job = JOBS.get(job_id) if job_id else None

        job_display = f"{job['emoji']} **{job['name']}**" if job else "Unemployed"
        salary_display = f"{self.format_currency(job['salary'])} coins/shift" if job else "N/A"
        req_display = f"{profile.get('daily_shifts', 0)}/{job['shifts_per_day']} shifts" if job else "N/A"

        view = discord.ui.LayoutView()
        view.add_item(
            discord.ui.Container(
                discord.ui.Section(
                    discord.ui.TextDisplay("## Career Profile"),
                    discord.ui.TextDisplay(f"-# {ctx.author.name}"),
                    accessory=discord.ui.Thumbnail(ctx.author.display_avatar.url),
                ),
                discord.ui.Separator(),
                discord.ui.TextDisplay(f"**Current Job**\n{job_display}"),
                discord.ui.Separator(),
                discord.ui.TextDisplay(f"**Salary**\n{salary_display}"),
                discord.ui.Separator(),
                discord.ui.TextDisplay(f"**Daily Progress**\n{req_display}"),
                discord.ui.Separator(),
                discord.ui.TextDisplay(f"**Total Shifts**\n{profile.get('total_shifts', 0):,}"),
                discord.ui.Separator(),
                discord.ui.TextDisplay(f"**Promotions**\n{profile.get('promotions', 0):,}"),
                discord.ui.Separator(),
                discord.ui.TextDisplay(f"**Work Stars**\n⭐ {profile.get('work_stars', 0):,}"),
                discord.ui.TextDisplay(
                    "-# Every 10 promotions awards 1 Work Star! Maximize daily shifts for promotion rolls."
                ),
            )
        )
        await ctx.send(view=view)


async def setup(bot: commands.Bot):
    await bot.add_cog(Work(bot))
