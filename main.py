import yt_dlp
from yt_dlp.extractor.instagram import _id_to_pk

import asyncio
import html
import json
import logging
import mimetypes
import re
import subprocess
import tempfile
import time
from os import getenv
from pathlib import Path
from urllib.parse import urlparse

import aiohttp

from dotenv import load_dotenv

import claude_ai
import cookies
import demo as demo_lib
import history
import prefs
from logsetup import aiogram_middleware, setup_logging, watch_loop

from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.filters import Command
from aiogram.types import (ChatMemberUpdated, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup,
                           MenuButtonWebApp, Message, ReplyParameters, WebAppInfo)
from google import genai
from google.genai import errors, types

mimetypes.add_type("image/webp", ".webp")

MAX_SIZE = 50 * 1024 * 1024
MAX_TEXT = 4096
MAX_CAPTION = 1024

PENDING_FILE = Path(getenv("PENDING_FILE", "/data/pending.json"))
RETRY_EVERY = 60
DOWNLOAD_TIMEOUT = 120
SOCKET_TIMEOUT = 20
MIN_SPEED = 200 * 1024
PHOTO_MUSIC_MAX = 15
GIVE_UP_AFTER = 24 * 3600
NETWORK_MARKERS = (
    "timed out", "timeout", "could not resolve", "name resolution", "connection reset",
    "connection refused", "connection aborted", "network is unreachable", "operation too slow",
    "failed to establish", "connect call failed", "cannot connect to host", "connection broken", "broken pipe",
    "curl: (6)", "curl: (7)", "curl: (28)", "curl: (35)", "curl: (56)",
)

INSTAGRAM_POST_RE = re.compile(r"instagram\.com/(?:[\w.]+/)?(?:p|reels?|tv)/")

SOURCES = {
    "instagram": ("instagram.com",),
    "tiktok": ("tiktok.com",),
    "youtube": ("youtube.com", "youtu.be"),
}

SUMMARY_PROMPT = """\
Ты делаешь выжимку для Telegram-канала. {language}

1. Сначала определи, ЧТО это: фрагмент сериала, фильма, мультфильма, аниме, шоу, игра, \
музыка/клип, обзор товара, рецепт, лайфхак, обучение, новость, юмор, блог и т.п. \
Если это отрывок из известного произведения — узнай, из какого именно \
(по кадрам, актёрам, персонажам, названию и описанию ролика), и проверь через поиск.

2. Структура ответа:
<b>ЭМОДЗИ Название</b> — эмодзи по типу (🎬 фильм, 📺 сериал, 🎮 игра, 🎵 музыка, \
🍳 рецепт, 💡 лайфхак, 📰 новость, 🛍 товар, 😂 юмор, 📚 обучение). Для произведений — \
название на русском и в скобках оригинальное; для остального — короткий заголовок сути.
<i>Тип · жанр</i>
1–2 предложения: о чём само произведение/материал и что происходит в этом ролике.

Затем полезные факты пунктами «• <b>Поле:</b> значение», только подходящие по контексту:
- фильм/сериал/аниме: год, сезон и серия (если можно определить), жанр, режиссёр, \
главные актёры, рейтинг IMDb/Кинопоиск, где посмотреть;
- игра: год, разработчик, платформы, рейтинг (Metacritic/Steam);
- музыка: исполнитель, трек, альбом, год;
- рецепт: ингредиенты, время, основные шаги;
- лайфхак/обучение: сами шаги или советы, чтобы можно было применить без просмотра;
- товар: название, модель, примерная цена, плюсы и минусы;
- новость: кто, что, где, когда, почему важно.
Можно закончить строкой «💬 <i>…</i>» — главный вывод или почему стоит посмотреть.

3. Правила:
- Факты (рейтинги, годы, сезоны, актёры) — только если уверен или проверил через поиск. \
Не знаешь — пропусти поле, не выдумывай и не пиши «неизвестно».
- Формат — Telegram HTML, разрешены только теги <b>, <i>, <u>, <code>. \
Символы <, >, & вне тегов пиши как &lt; &gt; &amp;. Без Markdown, без вступления и ссылок-сносок.
- Всего не больше {max_chars} символов.
"""


def detect_source(url: str) -> str | None:
    for source, domains in SOURCES.items():
        if any(domain in url for domain in domains):
            return source
    return None


def probe(path: Path) -> dict:
    """Кодек, розміри і тривалість відео через ffprobe."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=codec_name,pix_fmt,width,height:format=duration",
         "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    )
    data = json.loads(out.stdout)
    stream = data["streams"][0]
    return {
        "codec": stream.get("codec_name"),
        "pix_fmt": stream.get("pix_fmt"),
        "width": stream.get("width"),
        "height": stream.get("height"),
        "duration": round(float(data.get("format", {}).get("duration", 0))),
    }


def make_telegram_friendly(path: Path) -> Path:
    """Telegram нормально показує лише H.264 — інакше (VP9, AV1, HEVC) грає тільки звук."""
    info = probe(path)
    out = path.with_name(f"tg_{path.name}")
    if info["codec"] == "h264" and info["pix_fmt"] == "yuv420p":
        args = ["-c", "copy"]
    else:
        logging.info("Re-encode %s -> h264", info["codec"])
        args = [
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
            "-vf", "scale='if(gt(iw,ih),-2,min(720,iw))':'if(gt(iw,ih),min(720,ih),-2)'",
            "-c:a", "aac", "-b:a", "128k",
        ]
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(path), *args, "-movflags", "+faststart", str(out)],
        check=True,
    )
    return out


class SlowDownload(Exception):
    """Мережа надто повільна: закачка не вклалась у DOWNLOAD_TIMEOUT."""


def deadline_hook(deadline: float):
    def hook(d: dict) -> None:
        if d.get("status") == "downloading" and time.monotonic() > deadline:
            raise SlowDownload(f"operation too slow: download took longer than {DOWNLOAD_TIMEOUT}s")
    return hook


class YdlLogger:
    """Передає попередження yt-dlp у logging, крім очікуваних для постів з фото."""
    EXPECTED = ("There is no video in this post", "No video formats found", "Requested format is not available")

    def debug(self, msg: str) -> None:
        pass

    def info(self, msg: str) -> None:
        pass

    def warning(self, msg: str) -> None:
        if not any(text in msg for text in self.EXPECTED):
            logging.warning(msg)

    def error(self, msg: str) -> None:
        logging.error(msg)


def fetch(ydl_opts: dict, url: str, source: str, folder: str,
          with_music: bool = True) -> tuple[dict, list, Path | None, tuple | None]:
    """Качає відео, а для поста з фото — картинку і музику до неї."""
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=False)
        entries = info.get('entries') or [info]
        videos = [entry for entry in entries if entry.get('formats')]
        if videos:
            ydl.process_ie_result(videos[0], download=True)
            image = music = None
        else:
            image_url = next((entry['thumbnail'] for entry in entries if entry.get('thumbnail')), None)
            if image_url is None:
                raise RuntimeError("В посте нет ни видео, ни фото")
            image = download(ydl, image_url, Path(folder) / "image")
            music = get_instagram_music(ydl, url, folder) if source == "instagram" and with_music else None
    return info, videos, image, music


def get_media(url: str, source: str, folder: str, with_music: bool = True) -> tuple[Path, str, dict | None]:
    """Качає відео з поста. Для поста лише з фото повертає картинку і None замість даних відео."""
    ydl_opts = {
        'format': 'bv*+ba/b',
        'format_sort': ['vcodec:h264', 'res:720', 'acodec:aac'],
        'merge_output_format': 'mp4',
        'outtmpl': f'{folder}/%(id)s.%(ext)s',
        'noplaylist': True,
        'quiet': True,
        'noprogress': True,
        'logger': YdlLogger(),
        'remote_components': ['ejs:github'],
        'ignore_no_formats_error': True,
        'socket_timeout': SOCKET_TIMEOUT,
        'progress_hooks': [deadline_hook(time.monotonic() + DOWNLOAD_TIMEOUT)],
    }
    if source == "instagram":
        ydl_opts['cookiesfrombrowser'] = cookies.options()

    try:
        info, videos, image, music = fetch(ydl_opts, url, source, folder, with_music)
        if source == "instagram":
            cookies.mark_alive()
    except Exception as e:
        if 'cookiesfrombrowser' not in ydl_opts or is_network_error(e):
            raise
        logging.warning("Download with cookies failed, retrying without them")
        ydl_opts.pop('cookiesfrombrowser', None)
        try:
            info, videos, image, music = fetch(ydl_opts, url, source, folder, with_music)
        except SlowDownload:
            cookies.mark_dead(url)
            raise
        cookies.mark_dead(url)

    meta = "\n".join(
        f"{label}: {info[key]}"
        for label, key in (("Название", "title"), ("Автор", "uploader"), ("Описание", "description"))
        if info.get(key)
    )
    if videos:
        path = make_telegram_friendly(next(Path(folder).glob("*.mp4")))
    elif music:
        audio, start, duration, track = music
        meta += f"\nМузыка в посте: {track}"
        path = photo_with_music(image, audio, start, duration)
    else:
        return image, meta, None
    return path, meta, probe(path)


class QuietLogger:
    def debug(self, msg: str) -> None:
        pass

    warning = error = info = debug


def instagram_cookies_work(url: str) -> bool:
    opts = {
        'quiet': True,
        'noprogress': True,
        'logger': QuietLogger(),
        'socket_timeout': SOCKET_TIMEOUT,
        'ignore_no_formats_error': True,
        'cookiesfrombrowser': cookies.options(),
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.extract_info(url, download=False)
        return True
    except Exception as e:
        if is_network_error(e):
            raise
        return False


def download(ydl: yt_dlp.YoutubeDL, url: str, stem: Path) -> Path:
    """Качає файл з кукі yt-dlp, розширення бере з Content-Type."""
    with ydl.urlopen(url) as response:
        content_type = response.headers.get("Content-Type", "")
        ext = next((ext for ext in ("png", "webp", "mp4", "m4a") if ext in content_type), "jpg")
        path = stem.with_suffix(f".{ext}")
        path.write_bytes(response.read())
    return path


def get_instagram_music(ydl: yt_dlp.YoutubeDL, url: str, folder: str) -> tuple[Path, float, float, str] | None:
    """Музика до фото-поста: файл, з якої секунди грає, скільки і назва треку.
    Instagram віддає її тільки через API для залогіненого акаунта."""
    shortcode = re.search(r"/(?:p|reels?|tv)/([\w-]+)", url)
    if shortcode is None:
        return None
    ie = ydl.get_info_extractor("Instagram")
    data = ie._download_json(
        f"{ie._API_BASE_URL}/media/{_id_to_pk(shortcode[1])}/info/", shortcode[1],
        headers=ie._api_headers, impersonate=ie._can_impersonate and ie._is_web_app, fatal=False,
    )
    music = ((data or {}).get("items") or [{}])[0].get("music_metadata") or {}
    info = music.get("music_info") or {}
    asset = info.get("music_asset_info") or {}
    audio_url = asset.get("progressive_download_url") or asset.get("fast_start_progressive_download_url")
    if not audio_url:
        return None
    timing = info.get("music_consumption_info") or {}
    start = (timing.get("audio_asset_start_time_in_ms") or 0) / 1000
    duration = min((timing.get("overlap_duration_in_ms") or 30000) / 1000, PHOTO_MUSIC_MAX)
    track = " — ".join(filter(None, (asset.get("display_artist"), asset.get("title"))))
    clip = cut_audio(audio_url, start, duration, Path(folder) / "music_clip.m4a")
    if clip is not None:
        return clip, 0.0, duration, track
    return download(ydl, audio_url, Path(folder) / "music"), start, duration, track


def cut_audio(url: str, start: float, duration: float, out: Path) -> Path | None:
    """Тягне з CDN лише потрібний шматок треку, а не всю пісню; None — якщо не вийшло."""
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-rw_timeout", str(SOCKET_TIMEOUT * 1_000_000),
             "-ss", str(start), "-t", str(duration), "-i", url,
             "-vn", "-c:a", "aac", "-b:a", "128k", str(out)],
            check=True, timeout=DOWNLOAD_TIMEOUT,
        )
    except (subprocess.SubprocessError, OSError) as e:
        logging.warning("Can't cut music clip, downloading whole track: %s", type(e).__name__)
        return None
    return out if out.exists() and out.stat().st_size > 0 else None


def photo_with_music(image: Path, audio: Path, start: float, duration: float) -> Path:
    """Склеює фото і шматок треку у відео, як його показує Instagram."""
    out = image.with_name("photo_music.mp4")
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error",
         "-loop", "1", "-framerate", "1", "-i", str(image),
         "-ss", str(start), "-t", str(duration), "-i", str(audio),
         "-map", "0:v", "-map", "1:a", "-shortest", "-t", str(duration),
         "-c:v", "libx264", "-tune", "stillimage", "-preset", "veryfast", "-r", "25",
         "-vf", "scale='trunc(min(1080,iw)/2)*2':-2:out_range=tv,format=yuv420p",
         "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(out)],
        check=True,
    )
    return out


load_dotenv()
TOKEN = getenv("BOT_TOKEN")
GEMINI_MODEL = getenv("GEMINI_MODEL", "gemini-flash-latest")
FALLBACK_MODELS = ["gemini-2.5-flash", "gemini-flash-lite-latest"]

gemini = genai.Client(api_key=getenv("GEMINI_API_KEY"))
dp = Dispatcher()
background: set[asyncio.Task] = set()


async def generate(contents, tools=None) -> str:
    config = types.GenerateContentConfig(
        tools=tools,
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
    )
    last_error = None
    for model in [GEMINI_MODEL, *FALLBACK_MODELS]:
        for attempt in range(2):
            try:
                response = await gemini.aio.models.generate_content(
                    model=model, contents=contents, config=config,
                )
                return response.text
            except errors.APIError as e:
                if e.code not in (429, 500, 503):
                    raise
                logging.warning("Gemini %s busy (%s), attempt %d", model, e.code, attempt + 1)
                last_error = e
                if e.code == 429:
                    break
                await asyncio.sleep(5)
    raise last_error


SEARCH = types.Tool(google_search=types.GoogleSearch())


def gemini_exhausted(error: BaseException) -> bool:
    return isinstance(error, errors.APIError) and error.code in (402, 429, 500, 503)


def summary_prompt(settings: prefs.Settings, limit: int) -> str:
    return SUMMARY_PROMPT.format(max_chars=settings.max_chars(limit), language=settings.language_line)


async def summarize_media(path: Path, meta: str, duration: float | None = None,
                          settings: prefs.Settings = prefs.Settings()) -> str:
    prompt = summary_prompt(settings, MAX_CAPTION - 200)
    try:
        return await gemini_media(path, meta, prompt)
    except Exception as e:
        if not gemini_exhausted(e):
            raise
        logging.warning("Gemini limits exhausted (%s), summary by Claude", e.code)
    return await claude_ai.summarize_media(path, meta, prompt, duration)


async def gemini_media(path: Path, meta: str, prompt: str) -> str:
    file = await gemini.aio.files.upload(file=path)
    try:
        while file.state == types.FileState.PROCESSING:
            await asyncio.sleep(2)
            file = await gemini.aio.files.get(name=file.name)
        if file.state == types.FileState.FAILED:
            raise RuntimeError("Gemini не смог обработать файл")

        return await generate(
            [file, f"{prompt}\nДанные поста с сайта:\n{meta[:3000]}"],
            tools=[SEARCH],
        )
    finally:
        await gemini.aio.files.delete(name=file.name)


async def summarize_url(url: str, settings: prefs.Settings = prefs.Settings()) -> str:
    prompt = summary_prompt(settings, MAX_TEXT - 500)
    try:
        return await generate(
            f"{prompt}\n\n{url}",
            tools=[types.Tool(url_context=types.UrlContext()), SEARCH],
        )
    except Exception as e:
        if not gemini_exhausted(e):
            raise
        logging.warning("Gemini limits exhausted (%s), summary by Claude", e.code)
    return await claude_ai.summarize_url(url, prompt)


async def show_summary(target: Message, summary_coro, note: str = "") -> None:
    """Дописує вижимку в підпис до відео чи фото або в текст повідомлення, note — рядок у кінці."""
    if target.video or target.photo:
        edit, field, limit = target.edit_caption, "caption", MAX_CAPTION
    else:
        edit, field, limit = target.edit_text, "text", MAX_TEXT

    async def safe_edit(value: str) -> None:
        try:
            await edit(**{field: value[:limit]})
        except TelegramBadRequest as e:
            logging.warning("Can't edit summary message: %s", e.message)

    try:
        summary = await summary_coro
    except Exception as e:
        logging.exception("Summary failed")
        await safe_edit(f"Не удалось сделать выжимку: {e}{note}")
        return

    body = f"📝 <b>Выжимка</b>\n\n<blockquote>{summary.strip()}</blockquote>"
    if len(body) + len(note) <= limit:
        try:
            await edit(**{field: body + note}, parse_mode="HTML")
            return
        except TelegramBadRequest as e:
            logging.warning("HTML edit failed (%s), sending plain text", e.message)

    plain = html.unescape(re.sub(r"<[^>]+>", "", body))
    await safe_edit(plain[:limit - len(note)] + note)


WEBAPP_URL = getenv("WEBAPP_URL", "https://server.tail637fbe.ts.net:8443/link/")


def settings_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="⚙️ Настройки", web_app=WebAppInfo(url=WEBAPP_URL)),
    ]])


@dp.message(Command("start"), F.chat.type == "private")
async def command_start_handler(message: Message) -> None:
    await message.answer(
        "Пришли ссылку на видео из Instagram, TikTok или YouTube, "
        "или на любую статью, и я сделаю выжимку.\n\n"
        "В настройках можно выключить видео, выжимку, музыку или отдельные сайты — для лички и для своих каналов.",
        reply_markup=settings_keyboard(),
    )


@dp.message(Command("settings"), F.chat.type == "private")
async def command_settings_handler(message: Message) -> None:
    await message.answer("Настройки бота для лички и каналов, где ты админ:", reply_markup=settings_keyboard())


async def is_reachable(url: str) -> bool:
    try:
        async with aiohttp.ClientSession(headers={"User-Agent": "Mozilla/5.0"}) as session:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as response:
                return response.status not in (404, 410) and response.status < 500
    except Exception:
        return False


async def delete_quietly(message: Message) -> None:
    try:
        await message.delete()
    except TelegramBadRequest as e:
        logging.warning("Can't delete status message: %s", e.message)


def stat(result: str, source: str | None) -> None:
    logging.info("Link %s", result, extra={"event": "stat", "stat": "links", "result": result, "source": source or "web"})


def is_network_error(error: BaseException | None) -> bool:
    """Сбой сети, а не проблема с самой ссылкой: смотрим всю цепочку исключений."""
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        if isinstance(error, (TimeoutError, ConnectionError, aiohttp.ClientConnectionError, TelegramNetworkError)):
            return True
        if any(marker in str(error).lower() for marker in NETWORK_MARKERS):
            return True
        error = error.__cause__ or error.__context__
    return False


async def internet_ok() -> bool:
    try:
        async with aiohttp.ClientSession() as session:
            for url in ("https://api.telegram.org", "https://www.google.com"):
                async with session.head(url, timeout=aiohttp.ClientTimeout(total=10)):
                    pass
        return True
    except Exception:
        return False


async def network_fast() -> bool:
    """Чи тягне мережа відео: 1 МБ має скачатись зі швидкістю не нижче MIN_SPEED."""
    size = 1024 * 1024
    try:
        async with aiohttp.ClientSession() as session:
            start = time.monotonic()
            async with session.get(f"https://speed.cloudflare.com/__down?bytes={size}",
                                   timeout=aiohttp.ClientTimeout(total=size / MIN_SPEED)) as response:
                await response.read()
        return time.monotonic() - start <= size / MIN_SPEED
    except Exception:
        return False


def load_pending() -> list[dict]:
    try:
        return json.loads(PENDING_FILE.read_text())
    except FileNotFoundError:
        return []
    except Exception:
        logging.exception("Can't read %s", PENDING_FILE)
        return []


def save_pending(items: list[dict]) -> None:
    PENDING_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = PENDING_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1))
    tmp.replace(PENDING_FILE)


def add_pending(chat_id: int, message_id: int, url: str, status_id: int | None) -> None:
    items = [i for i in load_pending() if (i["chat_id"], i["message_id"]) != (chat_id, message_id)]
    items.append({"chat_id": chat_id, "message_id": message_id, "url": url,
                  "status_id": status_id, "added": time.time()})
    save_pending(items)


def drop_pending(chat_id: int, message_id: int) -> None:
    save_pending([i for i in load_pending() if (i["chat_id"], i["message_id"]) != (chat_id, message_id)])


async def process_link(bot: Bot, chat_id: int, message_id: int, url: str, source: str, status: Message) -> None:
    """Качает видео по ссылке и отвечает им на исходное сообщение.
    Сбой сети пробрасывает наружу, чтобы ссылку поставили в очередь."""
    reply_to = ReplyParameters(message_id=message_id, allow_sending_without_reply=True)
    settings = await prefs.get(chat_id)
    note = ""
    waiting = "⏳ Делаю выжимку..." if settings.summary else None

    with tempfile.TemporaryDirectory() as folder:
        try:
            path, meta, video = await asyncio.to_thread(get_media, url, source, folder, settings.music)
        except Exception as e:
            if is_network_error(e) or not await internet_ok():
                raise
            logging.exception("Download failed")
            if "login" in str(e).lower() or "empty media response" in str(e):
                stat("private", source)
                await status.edit_text("Instagram не отдаёт этот пост: он закрытый, удалён или нужен вход в аккаунт.")
            else:
                stat("failed", source)
                await status.edit_text("Не удалось скачать видео по этой ссылке.")
            return

        if source == "instagram" and video is None and settings.music and cookies.is_dead():
            note = "\n\n🔇 Если в посте была музыка, её нет: Instagram разлогинил бота, трек отдаёт только после входа."

        if not settings.send_media:
            stat("summary", source)
            target = status
            await target.edit_text("⏳ Делаю выжимку...")
        elif video is None:
            target = await bot.send_photo(chat_id, FSInputFile(path), caption=waiting or (note.strip() or None),
                                          reply_parameters=reply_to)
            await delete_quietly(status)
            stat("photo", source)
        elif path.stat().st_size > MAX_SIZE:
            stat("too_big", source)
            target = status
            await target.edit_text("Видео больше 50 МБ, Telegram не даёт боту его отправить."
                                   + ("\n⏳ Делаю выжимку..." if settings.summary else ""))
        else:
            target = await bot.send_video(
                chat_id, FSInputFile(path), caption=waiting or (note.strip() or None), supports_streaming=True,
                width=video["width"], height=video["height"], duration=video["duration"],
                reply_parameters=reply_to,
            )
            await delete_quietly(status)
            stat("video", source)

        if not settings.summary and settings.send_media:
            return
        try:
            await show_summary(target, summarize_media(path, meta, video["duration"] if video else None, settings),
                               note)
        except Exception:
            logging.exception("Summary failed after video was sent")


async def queue_link(chat_id: int, message_id: int, url: str, status: Message | None) -> None:
    logging.warning("No network, queued %s", url)
    stat("queued", detect_source(url))
    add_pending(chat_id, message_id, url, status.message_id if status else None)
    if status:
        try:
            await status.edit_text("📡 Сеть сейчас пропала или очень медленная. Скачаю видео сам, как только она наладится.")
        except Exception:
            pass


async def retry_pending(bot: Bot) -> None:
    """Раз в минуту проверяет сеть и докачивает ссылки из очереди, отвечая на исходные сообщения."""
    while True:
        try:
            items = load_pending()
            if items and await network_fast():
                for item in items:
                    await retry_one(bot, item)
        except Exception as e:
            if not is_network_error(e):
                logging.exception("Retry loop failed")
        await asyncio.sleep(RETRY_EVERY)


async def retry_one(bot: Bot, item: dict) -> None:
    chat_id, message_id, url = item["chat_id"], item["message_id"], item["url"]
    status_id = item.get("status_id")

    if time.time() - item["added"] > GIVE_UP_AFTER:
        drop_pending(chat_id, message_id)
        if status_id:
            try:
                await bot.edit_message_text("Не удалось скачать видео: связи не было больше суток.",
                                            chat_id=chat_id, message_id=status_id)
            except Exception:
                pass
        return

    text = "🔄 Сеть наладилась, скачиваю видео..."
    status = None
    if status_id:
        try:
            status = await bot.edit_message_text(text, chat_id=chat_id, message_id=status_id)
        except Exception:
            status = None
    if status is None:
        status = await bot.send_message(
            chat_id, text, reply_parameters=ReplyParameters(message_id=message_id, allow_sending_without_reply=True),
        )

    logging.info("Retrying queued link %s", url)
    try:
        await process_link(bot, chat_id, message_id, url, detect_source(url), status)
    except Exception as e:
        if is_network_error(e) or not await internet_ok():
            items = load_pending()
            for i in items:
                if (i["chat_id"], i["message_id"]) == (chat_id, message_id):
                    i["status_id"] = status.message_id
            save_pending(items)
            try:
                await status.edit_text("📡 Сеть опять пропала или тормозит. Попробую ещё раз позже.")
            except Exception:
                pass
            raise
        logging.exception("Retry of %s failed", url)
        try:
            await status.edit_text("Не удалось скачать видео по этой ссылке.")
        except Exception:
            pass
    drop_pending(chat_id, message_id)


async def handle_links(bot: Bot, chat_id: int, message_id: int, urls: list[str]) -> None:
    reply_to = ReplyParameters(message_id=message_id, allow_sending_without_reply=True)
    settings = await prefs.get(chat_id)
    for url in urls:
        if "." not in (urlparse(url).hostname or ""):
            continue
        source = detect_source(url)
        if source is None:
            if not settings.articles:
                continue
            if not await is_reachable(url):
                logging.info("Skip unreachable link %s", url)
                continue
            status = await bot.send_message(chat_id, "⏳ Делаю выжимку...", reply_parameters=reply_to)
            stat("summary", None)
            await show_summary(status, summarize_url(url, settings))
            continue

        if not settings.source_on(source) or not (settings.send_media or settings.summary):
            logging.info("Skip %s link: off in settings", source)
            continue

        if source == "instagram" and not INSTAGRAM_POST_RE.search(url):
            continue

        status = None
        try:
            status = await bot.send_message(chat_id, "Скачиваю видео...", reply_parameters=reply_to)
            await process_link(bot, chat_id, message_id, url, source, status)
        except Exception as e:
            if not (is_network_error(e) or not await internet_ok()):
                logging.exception("Link %s failed", url)
                continue
            await queue_link(chat_id, message_id, url, status)


DEMO = demo_lib.Demo(getenv("ACCESS_FILE", "/access/LinkBot.json"), Path(getenv("DATA_DIR", "/data")) / "demo.json",
                     {int(x) for x in (getenv("ALLOWED_IDS") or "").replace(" ", "").split(",") if x.isdigit()})
DEMO_ASKED: dict[int, float] = {}


async def demo_allows(message: Message) -> bool:
    """Demo quota for private chats: one message with links = one request. Channels are never limited."""
    user = message.from_user
    if user is None:
        return True
    quota = DEMO.check(user.id)
    if quota.ok is None or quota.unlimited:
        return True
    if quota.ok:
        logging.info("Demo request", extra=demo_lib.log_fields(user.id, user.full_name, user.username or "", quota))
        return True
    if time.time() - DEMO_ASKED.get(user.id, 0) > 600:
        DEMO_ASKED[user.id] = time.time()
        logging.info("Demo quota is over", extra={"event": "access_request", "demo": True, "user_id": user.id,
                                                  "user_name": user.full_name, "username": user.username or ""})
    await message.answer(demo_lib.exhausted_text(quota, "ru"))
    return False


@dp.my_chat_member()
async def chat_member_handler(event: ChatMemberUpdated) -> None:
    if event.chat.type in history.CHAT_TYPES and event.new_chat_member.status in ("administrator", "member"):
        if not history.is_known(event.chat.id):
            start_catch_up(event.bot, event.chat.id, event.chat.title)


@dp.channel_post()
@dp.message(F.chat.type.in_({"private", "group", "supergroup"}))
async def link_handler(message: Message) -> None:
    urls = history.find_urls(message.text or message.caption, message.entities or message.caption_entities)
    if message.chat.type not in history.CHAT_TYPES:
        origin = message.forward_origin
        if origin is not None and origin.type == "channel" and message.chat.id == history.SCAN_CHAT:
            await connect_chat(message, origin.chat, origin.message_id)
            return
        if urls and await demo_allows(message):
            await handle_links(message.bot, message.chat.id, message.message_id, urls)
        return
    if not history.is_known(message.chat.id):
        start_catch_up(message.bot, message.chat.id, message.chat.title)
    history.note_post(message.chat.id, message.message_id)
    if not history.claim(message.chat.id, message.message_id):
        return
    try:
        if urls:
            await handle_links(message.bot, message.chat.id, message.message_id, urls)
    finally:
        history.release(message.chat.id, message.message_id)


async def connect_chat(message: Message, chat, from_id: int) -> None:
    try:
        member = await message.bot.get_chat_member(chat.id, message.bot.id)
    except Exception as e:
        await message.answer(f"Не вижу канал «{chat.title}»: {e}")
        return
    if member.status not in ("administrator", "member"):
        await message.answer(f"Меня нет в канале «{chat.title}», сначала добавь меня туда админом.")
        return
    start_catch_up(message.bot, chat.id, chat.title, from_id)
    await message.answer(f"Слежу за «{chat.title}». Проверяю посты начиная с этого и обработаю пропущенные ссылки.")


def start_catch_up(bot: Bot, chat_id: int, title: str | None, from_id: int = 1) -> None:
    history.register(chat_id, from_id)
    logging.info("Chat %s (%s) connected, checking from post %s", chat_id, title, from_id)
    task = asyncio.create_task(catch_up_loop(bot, delay=0, only=chat_id))
    background.add(task)
    task.add_done_callback(background.discard)


async def catch_up_loop(bot: Bot, delay: float = history.START_DELAY, only: int | None = None) -> None:
    while True:
        try:
            await history.catch_up(bot, handle_links, delay, only)
            return
        except Exception as e:
            if not is_network_error(e):
                logging.exception("Catch-up failed")
                return
            logging.warning("Catch-up waits for network: %s", e)
        delay = 0
        await asyncio.sleep(RETRY_EVERY)


async def main() -> None:
    watch_loop()
    dp.update.outer_middleware(aiogram_middleware())
    bot = Bot(token=TOKEN)
    bot.session.middleware(history.RememberSent())
    try:
        await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text="Настройки", web_app=WebAppInfo(url=WEBAPP_URL)))
    except Exception:
        logging.exception("Can't set menu button")
    retry_task = asyncio.create_task(retry_pending(bot))
    catch_up_task = asyncio.create_task(catch_up_loop(bot))
    cookies_task = asyncio.create_task(cookies.watch(bot, instagram_cookies_work))
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        retry_task.cancel()
        catch_up_task.cancel()
        cookies_task.cancel()


if __name__ == "__main__":
    setup_logging("link-bot")
    asyncio.run(main())
