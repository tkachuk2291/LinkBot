import json

from django.conf import settings

from . import telegram


def known_channels() -> list[int]:
    """Channels the bot works in, from the bot's channels.json."""
    try:
        data = json.loads(settings.CHANNELS_FILE.read_text())
    except (OSError, ValueError):
        return []
    return [int(k) for k in data if k.lstrip("-").isdigit()]


def can_manage(user, chat_id: int) -> bool:
    """Own private chat always; a channel — the bot owner or that channel's admin."""
    if chat_id == user.id:
        return True
    if chat_id not in known_channels():
        return False
    return user.is_owner or telegram.is_admin(chat_id, user.id)


def manageable_channels(user) -> list[int]:
    return [chat_id for chat_id in known_channels() if user.is_owner or telegram.is_admin(chat_id, user.id)]
