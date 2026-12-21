import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from urllib.parse import parse_qsl

from django.conf import settings
from rest_framework import permissions
from rest_framework.authentication import BaseAuthentication

MAX_AGE = 7 * 86400


@dataclass
class TelegramUser:
    id: int
    first_name: str = ""
    username: str = ""
    is_authenticated: bool = True

    @property
    def is_owner(self) -> bool:
        return self.id in settings.ALLOWED_IDS


def check_init(raw: str) -> dict | None:
    """Telegram Mini App initData → user dict, or None when the signature or age is wrong."""
    token = settings.BOT_TOKEN
    if not raw or not token:
        return None
    pairs = dict(parse_qsl(raw, keep_blank_values=True))
    got = pairs.pop("hash", "")
    check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    if not hmac.compare_digest(hmac.new(secret, check.encode(), hashlib.sha256).hexdigest(), got):
        return None
    if time.time() - int(pairs.get("auth_date", "0") or 0) > MAX_AGE:
        return None
    try:
        return json.loads(pairs.get("user", "{}"))
    except ValueError:
        return None


class TelegramAuthentication(BaseAuthentication):
    def authenticate(self, request):
        data = check_init(request.headers.get("X-Init-Data", ""))
        if not data or not data.get("id"):
            return None
        return TelegramUser(int(data["id"]), data.get("first_name") or "", data.get("username") or ""), None

    def authenticate_header(self, request):
        return "TelegramInitData"


class HasInternalToken(permissions.BasePermission):
    """The bot's own requests, signed with INTERNAL_TOKEN."""

    def has_permission(self, request, view):
        token = settings.INTERNAL_TOKEN
        return bool(token) and hmac.compare_digest(request.headers.get("X-Internal-Token", ""), token)
