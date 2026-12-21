import logging
import time
from dataclasses import dataclass, fields
from os import getenv

import aiohttp

API_URL = getenv("SETTINGS_API_URL", "http://api:8000")
TOKEN = getenv("INTERNAL_TOKEN", "")
TTL = 20

LANGUAGES = {
    "ru": "Пиши на русском, даже если оригинал на другом языке.",
    "uk": "Пиши українською мовою, навіть якщо оригінал іншою мовою.",
    "en": "Write in English, even if the original is in another language.",
}
SHORT_CHARS = 400

_cache: dict[int, tuple[float, "Settings"]] = {}


@dataclass(frozen=True)
class Settings:
    """Chat settings from the Mini App; defaults when the API is down."""

    send_media: bool = True
    summary: bool = True
    articles: bool = True
    music: bool = True
    instagram: bool = True
    tiktok: bool = True
    youtube: bool = True
    language: str = "ru"
    length: str = "full"

    def source_on(self, source: str) -> bool:
        return bool(getattr(self, source, True))

    def max_chars(self, limit: int) -> int:
        return min(limit, SHORT_CHARS) if self.length == "short" else limit

    @property
    def language_line(self) -> str:
        return LANGUAGES.get(self.language, LANGUAGES["ru"])


NAMES = {f.name for f in fields(Settings)}


async def get(chat_id: int) -> Settings:
    """Settings of the chat, cached for TTL seconds; stale or default ones if the API fails."""
    cached = _cache.get(chat_id)
    if cached and time.monotonic() - cached[0] < TTL:
        return cached[1]
    if not TOKEN:
        return Settings()
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=4)) as session:
            async with session.get(f"{API_URL}/api/internal/settings/{chat_id}",
                                   headers={"X-Internal-Token": TOKEN}) as response:
                response.raise_for_status()
                data = await response.json()
    except Exception as e:
        logging.warning("Settings API failed, using %s settings: %s", "cached" if cached else "default", e)
        return cached[1] if cached else Settings()
    value = Settings(**{k: v for k, v in data.items() if k in NAMES})
    _cache[chat_id] = (time.monotonic(), value)
    return value
