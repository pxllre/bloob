"""Twitter/X profile lookup helper."""

from __future__ import annotations


def _normalize_user(user: dict, username: str) -> dict:
    verification = user.get("verification", {})
    verified = verification.get("verified", False) if isinstance(verification, dict) else False

    avatar = user.get("avatar_url", "")
    if avatar and "_normal" in avatar:
        avatar = avatar.replace("_normal", "_400x400")

    return {
        "screen_name": user.get("screen_name", username),
        "name": user.get("name", ""),
        "verified": verified,
        "is_blue_verified": verified,
        "description": user.get("description", ""),
        "followers_count": user.get("followers", 0),
        "friends_count": user.get("following", 0),
        "statuses_count": user.get("statuses", 0),
        "profile_image_url_https": avatar,
        "profile_banner_url": user.get("banner_url"),
        "location": user.get("location"),
    }
