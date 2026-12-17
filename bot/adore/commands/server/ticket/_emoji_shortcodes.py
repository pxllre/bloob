"""
Discord-style :shortcode: → unicode conversion for ticket button emojis.
"""

# Common Discord shortcodes (subset). Optional `emoji` package extends coverage.
_SHORTCODE_UNICODE = {
    "100": "💯",
    "1234": "🔢",
    "anger": "💢",
    "bell": "🔔",
    "bomb": "💣",
    "bug": "🐛",
    "chart_with_upwards_trend": "📈",
    "clipboard": "📋",
    "credit_card": "💳",
    "crown": "👑",
    "cry": "😢",
    "dart": "🎯",
    "email": "📧",
    "envelope": "✉️",
    "envelope_with_arrow": "📩",
    "exclamation": "❗",
    "eyes": "👀",
    "fire": "🔥",
    "gear": "⚙️",
    "gift": "🎁",
    "hammer": "🔨",
    "handshake": "🤝",
    "heart": "❤️",
    "hourglass": "⏳",
    "information_source": "ℹ️",
    "key": "🔑",
    "label": "🏷️",
    "link": "🔗",
    "lock": "🔒",
    "mag": "🔍",
    "mailbox": "📫",
    "memo": "📝",
    "microphone": "🎤",
    "money_with_wings": "💸",
    "moneybag": "💰",
    "muscle": "💪",
    "negative_squared_cross_mark": "❎",
    "new": "🆕",
    "no_entry": "⛔",
    "ok_hand": "👌",
    "open_file_folder": "📂",
    "package": "📦",
    "paperclip": "📎",
    "pencil": "✏️",
    "pencil2": "✏️",
    "phone": "📞",
    "point_right": "👉",
    "pray": "🙏",
    "question": "❓",
    "raised_hand": "✋",
    "recycle": "♻️",
    "red_circle": "🔴",
    "robot": "🤖",
    "rocket": "🚀",
    "scroll": "📜",
    "shield": "🛡️",
    "shopping_cart": "🛒",
    "skull": "💀",
    "sparkles": "✨",
    "speech_balloon": "💬",
    "star": "⭐",
    "star2": "🌟",
    "sos": "🆘",
    "thinking": "🤔",
    "thought_balloon": "💭",
    "thumbsdown": "👎",
    "thumbsup": "👍",
    "+1": "👍",
    "-1": "👎",
    "ticket": "🎫",
    "tools": "🛠️",
    "triangular_flag_on_post": "🚩",
    "trophy": "🏆",
    "unlock": "🔓",
    "warning": "⚠️",
    "wave": "👋",
    "white_check_mark": "✅",
    "white_circle": "⚪",
    "wrench": "🔧",
    "x": "❌",
    "zap": "⚡",
    "blue_circle": "🔵",
    "green_circle": "🟢",
    "orange_circle": "🟠",
    "yellow_circle": "🟡",
    "purple_circle": "🟣",
    "brown_circle": "🟤",
    "black_circle": "⚫",
}


def shortcode_to_unicode(value: str) -> str | None:
    """Convert :shortcode: or shortcode name to a unicode emoji string."""
    if not value:
        return None

    name = value.strip()
    if name.startswith(":") and name.endswith(":"):
        name = name[1:-1]

    name = name.lower()
    if not name:
        return None

    if name in _SHORTCODE_UNICODE:
        return _SHORTCODE_UNICODE[name]

    try:
        import emoji

        converted = emoji.emojize(f":{name}:", language="alias")
        if converted != f":{name}:":
            return converted
    except ImportError:
        pass

    return None
