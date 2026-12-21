import json
import logging
import urllib.parse
import urllib.request

from django.conf import settings
from django.core.cache import cache

ADMIN_STATUSES = {"creator", "administrator"}


def call(method: str, **params) -> dict | None:
    """Bot API call; None when Telegram refuses or is unreachable."""
    if not settings.BOT_TOKEN:
        return None
    url = f"https://api.telegram.org/bot{settings.BOT_TOKEN}/{method}?{urllib.parse.urlencode(params)}"
    try:
        with urllib.request.urlopen(url, timeout=8) as response:
            data = json.load(response)
    except Exception as e:
        logging.warning("Telegram %s failed: %s", method, getattr(e, "code", type(e).__name__))
        return None
    return data.get("result") if data.get("ok") else None


def chat_title(chat_id: int) -> str:
    """Channel title, cached for an hour."""
    key = f"title:{chat_id}"
    title = cache.get(key)
    if title is None:
        chat = call("getChat", chat_id=chat_id) or {}
        title = chat.get("title") or chat.get("username") or ""
        cache.set(key, title, 3600 if title else 300)
    return title


def is_admin(chat_id: int, user_id: int) -> bool:
    """Whether the user administers the channel, cached for 10 minutes."""
    key = f"admin:{chat_id}:{user_id}"
    value = cache.get(key)
    if value is None:
        member = call("getChatMember", chat_id=chat_id, user_id=user_id) or {}
        value = member.get("status") in ADMIN_STATUSES
        cache.set(key, value, 600)
    return value
