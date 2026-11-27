"""NUCIFER RIOM - WhatsApp ban checker Telegram bot.  Built by Boltix Lab."""
import asyncio
import glob
import html
import json
import logging
import os
import random
import re
import secrets
import textwrap
import time
from datetime import datetime, timezone
from functools import lru_cache
from urllib.parse import quote

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("nucifer")
# httpx logs every request URL at INFO, which includes the Telegram bot token. Keep it quiet.
logging.getLogger("httpx").setLevel(logging.WARNING)

# ======================================================================
# EDIT THESE
# ======================================================================

HELP_TEXT = (
    "<b>How to use NUCIFER RIOM</b>\n"
    "1. Tap <b>Ban Check</b>.\n"
    "2. Send the number with <b>?</b> or <b>¿</b> in front, for example <code>?234 800 000 0000</code>.\n"
    "3. Read the result card. Tap <b>Check Another</b> for another number, or <b>Share to WhatsApp</b> to forward it."
)

BAN_METHOD_TEXT = (
    "<b>Ban Method</b>\n"
    "The checker looks up the number and reports whether it is restricted. "
    "When the service provides them, the ban type, reason and date are shown too."
)

FEATURES = [
    "WhatsApp Ban Check",
    "TikTok Shadow Ban Check",
    "Ban Method info",
    "Help and Connect",
]
BOT_DESCRIPTION = (
    "What can this bot do?\n\n"
    "Ban checks for WhatsApp numbers and TikTok shadow ban checks for videos.\n\n"
    "Features:\n"
    "1. WhatsApp Ban Check\n"
    "2. TikTok Shadow Ban Check\n"
    "3. Ban Method info\n"
    "4. Help and Connect\n\n"
    "Tap Start to begin. Join the channels first.\n"
    "Built by Boltix Lab"
)  # shown on the screen before users tap Start (max 512 characters)
BOT_SHORT_DESCRIPTION = "WhatsApp and TikTok ban checks. Built by Boltix Lab."  # max 120 characters
# Telegram photo captions allow up to 1,024 characters after entity parsing.
# Keep a small safety margin for emoji and HTML entities.
CAPTION_LIMIT = 1000

DARK_QUOTES = [
    "The dark does not hide what is true. It only waits.",
    "Silence is where the answers live.",
    "Every shadow was once a light that went out.",
    "Walk carefully. The night remembers every step.",
    "What is cut in the dark still bleeds in the light.",
    "Some doors open only for those who knock with patience.",
]

# ======================================================================
# CONFIG (from Render environment variables)
# ======================================================================

BASE = os.path.dirname(os.path.abspath(__file__))
BG_DIR = BASE  # all images sit in the same folder as bot.py
MENU_IMAGE = os.path.join(BASE, "menu.jpg")
INTRO_IMAGE = os.path.join(BASE, "intro.jpg")  # retained as the original portrait intro artwork
DESCRIPTION_BANNER_IMAGE = os.path.join(BASE, "description-banner.jpg")
SECOND_IMAGE = os.path.join(BASE, "second_image.jpg")  # drawn on only for Share to WhatsApp
WORK = os.path.join("/tmp", "nucifer")


def _env(name, default=""):
    return os.environ.get(name, default).strip()


BOT_TOKEN = _env("BOT_TOKEN")
BOT_NAME = _env("BOT_NAME", "NUCIFER RIOM")
BRAND_LINE = _env("BRAND_LINE", "Built by Boltix Lab")
BANCHECK_API_KEY = _env("BANCHECK_API_KEY")
BANCHECK_BASE = _env("BANCHECK_BASE", "https://baron0.com").rstrip("/")
CHANNEL_1_ID = _env("CHANNEL_1_ID", "@Boltix_labs")
CHANNEL_1_URL = _env("CHANNEL_1_URL", "https://t.me/Boltix_labs")
CHANNEL_2_ID = _env("CHANNEL_2_ID", "@Hoshigami_anime")
CHANNEL_2_URL = _env("CHANNEL_2_URL", "https://t.me/Hoshigami_anime")
CONTACT_URL = _env("CONTACT_URL", "https://t.me/")
# Telegram's regular sendPhoto/editMessageMedia methods are the reliable fast path.
# Rich Messages remain optional, but are disabled by default because they are not
# available on every Bot API deployment.
RICH_MESSAGES_ENABLED = _env("RICH_MESSAGES_ENABLED", "false").lower() == "true"


def _parse_owner_ids(*values):
    """Accept one or more numeric Telegram user IDs, separated by commas/spaces."""
    result = set()
    for value in values:
        for token in re.split(r"[,;\s]+", str(value or "").strip()):
            token = token.strip().strip("\"'")
            if re.fullmatch(r"\d{1,20}", token):
                try:
                    result.add(int(token))
                except ValueError:
                    pass
    return frozenset(result)


OWNER_IDS = _parse_owner_ids(_env("OWNER_IDS"), _env("OWNER_ID"))
# Backwards-compatible single-owner value for any external code that imports it.
OWNER_ID = next(iter(sorted(OWNER_IDS)), 0)


def is_owner(user_or_id):
    uid = getattr(user_or_id, "id", user_or_id)
    try:
        return int(uid) in OWNER_IDS
    except (TypeError, ValueError):
        return False


DATABASE_URL = _env("DATABASE_URL")  # Render Postgres; stores users for broadcast
MEMBER_CHECK_TIMEOUT = 5.0
RAPIDAPI_KEY = _env("RAPIDAPI_KEY")
RAPIDAPI_HOST = _env("RAPIDAPI_HOST", "tiktok-shadow-ban-checker.p.rapidapi.com")
TIKTOK_CHECK_PATH = _env("TIKTOK_CHECK_PATH", "/api/tiktok/check")  # confirm in the RapidAPI Endpoints tab
TIKTOK_URL_PARAM = _env("TIKTOK_URL_PARAM", "url")
CHANNELS = [
    {"chat": chat, "url": url, "label": f"Join {chat.lstrip('@')}"}
    for chat, url in ((CHANNEL_1_ID, CHANNEL_1_URL), (CHANNEL_2_ID, CHANNEL_2_URL)) if chat
]
APPEAL_PATH = "/api/v2/appeal-status"
APPEAL_PARAM_CANDIDATES = [p for p in dict.fromkeys(
    [_env("APPEAL_PARAM"), "phone_number", "phone", "number"]) if p]
APPEAL_PARAM_CACHED = [_env("APPEAL_PARAM") or None]
TIKTOK_RE = re.compile(r"https?://[^\s]*tiktok\.com/[^\s]+", re.I)
PORT = int(_env("PORT", "10000"))
RENDER_EXTERNAL_URL = _env("RENDER_EXTERNAL_URL")  # set automatically by Render
SIZE = 1024
PANEL_W = 420
IMG_W = SIZE - PANEL_W
RICH_UNAVAILABLE = [False]

# ======================================================================
# PURE HELPERS (parsing, tables, images)
# ======================================================================


class CheckError(Exception):
    """A message that is safe to show the user."""


NUMBER_RE = re.compile(r"^\s*[?¿]\s*\+?(\d[\d\s\-]{5,22}\d)\s*$")


def parse_number(text):
    """'¿234 800 000 0000' or '?234800000000' -> '234800000000'. None if invalid."""
    match = NUMBER_RE.match(text or "")
    if not match:
        return None
    digits = re.sub(r"\D", "", match.group(1))
    return digits if 8 <= len(digits) <= 15 else None  # same rule as the obsidian checker


def _flat(data, out):
    if isinstance(data, dict):
        for key, value in data.items():
            norm = re.sub(r"[^a-z]", "", str(key).lower())
            if isinstance(value, (dict, list)):
                _flat(value, out)
            else:
                out.setdefault(norm, value)
    elif isinstance(data, list):
        for item in data:
            _flat(item, out)
    return out


def _pick(flat, names):
    for name in names:
        value = flat.get(name)
        if value not in (None, "", []):
            return str(value).strip()[:120]
    return None


WHATSAPP_REASON_FALLBACK = "Not stated. Usually spam reports or bulk messaging."


def parse_ban_answer(body):
    """Reads the /api/v2/check reply. Shape: banned, ban_type, violation_label, in_app_ban_appeal, ..."""
    if not isinstance(body, dict) or not isinstance(body.get("banned"), bool):
        raise CheckError("The checker returned an unexpected answer. Try again.")
    flat = _flat(body, {})
    appeal = flat.get("inappbanappeal")
    return {
        "banned": body["banned"],
        "ban_type": map_ban_type(_pick(flat, ["bantype"]), flat.get("isperma")),
        "reason": _pick(flat, ["violationlabel", "reason", "violationreason"]),  # exact text, or None
        "appeal": appeal is True,  # from in_app_ban_appeal
    }

def parse_tiktok_answer(body):
    if not isinstance(body, dict):
        raise CheckError("The TikTok checker returned an unexpected answer. Try again.")
    flat = _flat(body, {})
    shadow = flat.get("shadowbanned")
    index = flat.get("indexenabled")
    promoted = flat.get("willbepromoted")
    if isinstance(shadow, bool):
        shadowbanned = shadow
    elif isinstance(index, bool):
        shadowbanned = not index
    else:
        shadowbanned = None  # the answer did not say
    return {
        "shadowbanned": shadowbanned,
        "index_enabled": index if isinstance(index, bool) else None,
        "will_be_promoted": promoted if isinstance(promoted, bool) else None,
        "username": _pick(flat, ["uniqueid", "username"]) or "Not provided",
        "nickname": _pick(flat, ["nickname", "displayname"]) or "Not provided",
        "views": _pick(flat, ["views", "playcount"]) or "Not provided",
        "likes": _pick(flat, ["likes", "diggcount"]) or "Not provided",
        "comments": _pick(flat, ["comments", "commentcount"]) or "Not provided",
        "shares": _pick(flat, ["shares", "sharecount"]) or "Not provided",
    }


def map_ban_type(raw, is_perma=None):
    """Turns the checker's ban_type values into labels people can read."""
    raw = str(raw or "").lower()
    if is_perma is True or "perma" in raw:
        return "Permanent ban"
    if is_perma is False or "hard" in raw or "temp" in raw:
        return "Temporary ban"
    return "Not provided"


ACTIVE_STATUSES = {"NOT_BANNED", "NOT BANNED", "ACTIVE", "NONE", "CLEAN"}


def format_ban_time(raw):
    if not raw:
        return "Not provided"
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).strftime("%d %b %Y %H:%M UTC")
    except ValueError:
        return str(raw)[:24]


def parse_appeal_status(body):
    """Reads /api/v2/appeal-status. Banned unless the status says the number is not banned."""
    if not isinstance(body, dict) or not body.get("status"):
        raise CheckError("The checker returned an unexpected answer. Try again.")
    status = str(body["status"]).strip().upper()
    banned = status not in ACTIVE_STATUSES
    ban_type = map_ban_type(body.get("ban_type"), body.get("is_perma")) if banned else "Not provided"
    reason = body.get("reason")
    return {
        "banned": banned,
        "ban_type": ban_type,
        "reason": str(reason)[:200] if reason else None,
        "appeal": ban_type == "Temporary ban",  # temporary bans can appeal; permanent bans cannot
        "ban_time": format_ban_time(body.get("ban_time")) if banned else "-",
    }


def kv_table(rows, separators=True, width=30):
    """Neat box table for a monospace <pre> block."""
    key_w = max(len(k) for k, _ in rows)
    val_w = max(min(len(str(v)), width) for _, v in rows)
    lines = [f"┌{'─' * (key_w + 2)}┬{'─' * (val_w + 2)}┐"]
    for index, (key, value) in enumerate(rows):
        value = str(value)[:width]
        lines.append(f"│ {key.ljust(key_w)} │ {value.ljust(val_w)} │")
        if separators and index < len(rows) - 1:
            lines.append(f"├{'─' * (key_w + 2)}┼{'─' * (val_w + 2)}┤")
    lines.append(f"└{'─' * (key_w + 2)}┴{'─' * (val_w + 2)}┘")
    return "\n".join(lines)


FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
]


@lru_cache(maxsize=None)
def load_font(size):
    for path in FONT_CANDIDATES:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size=size)  # Pillow 10.1+ bundled font


def make_square(src, out_path):
    """Square image with the whole picture kept: blurred background fills the empty edges, nothing is cropped."""
    if os.path.exists(out_path):
        return out_path
    img = Image.open(src).convert("RGB")
    canvas = ImageOps.fit(img, (SIZE, SIZE), Image.LANCZOS).filter(ImageFilter.GaussianBlur(36))
    canvas = ImageEnhance.Brightness(canvas).enhance(0.4)
    fg = ImageOps.contain(img, (SIZE, SIZE), Image.LANCZOS)
    canvas.paste(fg, ((SIZE - fg.width) // 2, (SIZE - fg.height) // 2))
    canvas.save(out_path, "JPEG", quality=92)
    return out_path


def make_banner(src, out_path):
    """Optimize the 16:9 banner without cropping or needlessly upscaling it."""
    img = Image.open(src).convert("RGB")
    if os.path.exists(out_path):
        try:
            with Image.open(out_path) as existing:
                if existing.size == img.size:
                    return out_path
        except OSError:
            pass
    # Keep the supplied 640×360 source size; only downscale unusually large replacements.
    img.thumbnail((1280, 720), Image.Resampling.LANCZOS)
    img.save(out_path, "JPEG", quality=90, optimize=True, progressive=True)
    return out_path


def _label_value(draw, x, y, label, value, fill):
    draw.text((x, y), label, font=load_font(18), fill=(150, 150, 150))
    y += 26
    for line in textwrap.wrap(str(value), 22)[:4] or ["-"]:
        draw.text((x, y), line, font=load_font(26), fill=fill)
        y += 34
    return y + 14


def make_result_card(src, out_path, number, info):
    """Square card: the picture on the left (not cropped), the ban details on a dark panel on the right."""
    img = Image.open(src).convert("RGB")
    canvas = ImageOps.fit(img, (SIZE, SIZE), Image.LANCZOS).filter(ImageFilter.GaussianBlur(36))
    canvas = ImageEnhance.Brightness(canvas).enhance(0.4).convert("RGBA")
    fg = ImageOps.contain(img, (IMG_W, SIZE), Image.LANCZOS).convert("RGBA")
    canvas.paste(fg, ((IMG_W - fg.width) // 2, (SIZE - fg.height) // 2), fg)

    panel = Image.new("RGBA", (PANEL_W, SIZE), (0, 0, 0, 215))
    canvas.alpha_composite(panel, (IMG_W, 0))
    draw = ImageDraw.Draw(canvas)

    x = IMG_W + 28
    draw.text((x, 40), BOT_NAME, font=load_font(36), fill=(255, 255, 255))
    draw.text((x, 92), "BAN CHECK RESULT", font=load_font(22), fill=(190, 190, 190))
    draw.line([(x, 132), (SIZE - 28, 132)], fill=(110, 110, 110), width=2)

    y = 150
    y = _label_value(draw, x, y, "NUMBER", f"+{number}", (255, 255, 255))
    banned = info["banned"]
    y = _label_value(draw, x, y, "STATUS", "BANNED" if banned else "ACTIVE",
                     (255, 70, 70) if banned else (80, 230, 130))
    y = _label_value(draw, x, y, "TYPE", info["ban_type"], (230, 230, 230))
    y = _label_value(draw, x, y, "REASON", info["reason"], (230, 230, 230))
    y = _label_value(draw, x, y, "APPEAL", "Yes" if info["appeal"] else "No", (230, 230, 230))
    y = _label_value(draw, x, y, "BAN TIME", info.get("ban_time", "-"), (230, 230, 230))

    draw.line([(x, SIZE - 90), (SIZE - 28, SIZE - 90)], fill=(110, 110, 110), width=2)
    draw.text((x, SIZE - 70), BRAND_LINE, font=load_font(22), fill=(170, 170, 170))
    canvas.convert("RGB").save(out_path, "JPEG", quality=92)
    return out_path


def visible_length(caption):
    """Count visible text after stripping HTML and decoding entities.

    UTF-16 code units provide a conservative count for Telegram's entity model,
    especially for emoji and other supplementary Unicode characters.
    """
    plain = html.unescape(re.sub(r"<[^>]+>", "", caption or ""))
    return len(plain.encode("utf-16-le")) // 2


def fit_caption(caption, limit=CAPTION_LIMIT):
    """Keep a caption within Telegram's 1,024-character photo-caption limit."""
    caption = caption or ""
    if visible_length(caption) <= limit:
        return caption

    # The fallback is plain text so truncation can never leave broken HTML tags.
    plain = html.unescape(re.sub(r"<[^>]+>", "", caption))
    kept = []
    used = 0
    for char in plain:
        units = len(char.encode("utf-16-le")) // 2
        if used + units > limit - 1:
            break
        kept.append(char)
        used += units
    return html.escape("".join(kept)) + "…"


def utc_now():
    return datetime.now(timezone.utc).strftime("%d %b %Y %H:%M UTC")


def random_quote():
    return random.choice(DARK_QUOTES)


def menu_caption(name, sid):
    rows = [("NAME", name), ("TIME", utc_now()), ("SESSION", sid)]
    return (
        f"<b>◈ {html.escape(BOT_NAME)} ◈</b>\n"
        f"<pre>{html.escape(kv_table(rows))}</pre>\n"
        f"<blockquote>{html.escape(random_quote())}</blockquote>\n"
        f"<i>{html.escape(BRAND_LINE)}</i>"
    )


def features_text():
    lines = [f"<b>What I can do ({len(FEATURES)}):</b>"]
    lines += [f"{i}. {html.escape(item)}" for i, item in enumerate(FEATURES, 1)]
    return "\n".join(lines)


def join_caption(name, sid, joined=False):
    rows = [("NAME", name), ("TIME", utc_now()), ("SESSION", sid)]
    action = "<b>Tap Open Menu to continue.</b>" if joined else "<b>Join the channels below, then tap Verify.</b>"
    return (
        f"<b>◈ {html.escape(BOT_NAME)} ◈</b>\n"
        f"<pre>{html.escape(kv_table(rows))}</pre>\n"
        f"{features_text()}\n\n"
        f"{action}\n"
        f"<i>{html.escape(BRAND_LINE)}</i>"
    )


def prompt_caption(name, sid):
    rows = [("NAME", name), ("TIME", utc_now()), ("SESSION", sid)]
    return (
        f"<b>◈ BAN CHECK ◈</b>\n"
        f"<pre>{html.escape(kv_table(rows))}</pre>\n"
        "<b>Send the number with ? or ¿ in front:</b>\n"
        "<code>?234 800 000 0000</code>\n"
        f"<blockquote>{html.escape(random_quote())}</blockquote>\n"
        f"<i>{html.escape(BRAND_LINE)}</i>"
    )


def result_caption(number, info):
    rows = [
        ("NUMBER", f"+{number}"),
        ("STATUS", "BANNED" if info["banned"] else "ACTIVE"),
        ("BAN TYPE", info["ban_type"]),
        ("APPEAL", "Yes" if info["appeal"] else "No"),
        ("BAN TIME", info.get("ban_time", "-")),
    ]
    status = "🔴 <b>BANNED</b>" if info["banned"] else "🟢 <b>ACTIVE</b>"
    return (
        f"<b>◈ BAN CHECK RESULT ◈</b>\n"
        f"<pre>{html.escape(kv_table(rows, separators=False, width=24))}</pre>\n"
        f"{status}\n"
        + (f"<b>Reason:</b> {html.escape(info['reason'][:150])}\n" if info["banned"] else "")
        + f"<i>{html.escape(BRAND_LINE)}</i>"
    )


def tiktok_prompt_caption(name, sid):
    rows = [("NAME", name[:20]), ("TIME", utc_now()), ("SESSION", sid)]
    return (
        f"<b>🔎 SHADOW BAN CHECKER</b>\n"
        f"<pre>{html.escape(kv_table(rows, separators=False, width=20))}</pre>\n"
        "<b>Send me a TikTok video link to check.</b>\n"
        "<code>https://www.tiktok.com/@username/video/123456789</code>\n"
        f"<i>{html.escape(BRAND_LINE)}</i>"
    )


def _yes_no(value):
    return "Not provided" if value is None else ("Yes" if value else "No")


def tiktok_caption(info):
    shadow = info["shadowbanned"]
    status = "UNKNOWN" if shadow is None else ("SHADOW BANNED" if shadow else "NOT SHADOW BANNED")
    icon = "⚪" if shadow is None else ("🔴" if shadow else "🟢")
    rows = [
        ("STATUS", status),
        ("INDEXED", _yes_no(info["index_enabled"])),
        ("PROMOTABLE", _yes_no(info["will_be_promoted"])),
        ("USERNAME", info["username"][:20]),
        ("VIEWS", info["views"]),
        ("LIKES", info["likes"]),
        ("COMMENTS", info["comments"]),
        ("SHARES", info["shares"]),
    ]
    return (
        f"<b>◈ SHADOW BAN RESULT ◈</b>\n"
        f"<pre>{html.escape(kv_table(rows, separators=False, width=20))}</pre>\n"
        f"{icon} <b>{html.escape(status)}</b>\n"
        "<i>Checks one video only.</i>\n"
        f"<i>{html.escape(BRAND_LINE)}</i>"
    )


def share_summary(number, info):
    status = "BANNED" if info["banned"] else "ACTIVE"
    return (
        f"{BOT_NAME} ban check\n"
        f"Number: +{number}\n"
        f"Status: {status}\n"
        f"Type: {info['ban_type']}\n"
        f"Reason: {info['reason']}\n"
        f"Appeal: {'Yes' if info['appeal'] else 'No'}\n"
        f"Ban time: {info.get('ban_time', '-')}\n"
        f"{BRAND_LINE}"
    )


def background_pool():
    return sorted(glob.glob(os.path.join(BG_DIR, "bg-*.jpg")))


# ======================================================================
# AIOGRAM SECTION (bot, handlers, Telegram calls)
# ======================================================================

from dataclasses import dataclass
from types import SimpleNamespace

import httpx
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    Message,
)


@dataclass
class Btn:
    text: str
    data: str = None
    url: str = None
    style: str = "primary"  # success (green), primary, danger


def to_markup(rows):
    keyboard = []
    for row in rows:
        line = []
        for b in row:
            if b.url:
                line.append(InlineKeyboardButton(text=b.text, url=b.url))
            else:
                line.append(InlineKeyboardButton(text=b.text, callback_data=b.data))
        keyboard.append(line)
    return InlineKeyboardMarkup(inline_keyboard=keyboard)


def to_rich(rows):
    """Native Telegram Rich Message buttons, same format the Boltix bot uses."""
    out = []
    for row in rows:
        buttons = []
        for b in row:
            if b.url:
                kind, attrs = "url", f'url="{html.escape(b.url, quote=True)}"'
            else:
                kind, attrs = "callback_data", f'data="{html.escape(b.data, quote=True)}"'
            buttons.append(
                f'<tg-button type="{kind}" style="{b.style}" {attrs}>{html.escape(b.text)}</tg-button>'
            )
        out.append('<tg-button-row align="center">' + "".join(buttons) + "</tg-button-row>")
    return "\n".join(out)


def photo_file_id(data):
    best = (0, None)

    def walk(value):
        nonlocal best
        if isinstance(value, dict):
            photos = value.get("photo")
            if isinstance(photos, list):
                for item in photos:
                    if isinstance(item, dict) and item.get("file_id"):
                        area = int(item.get("width", 0) or 0) * int(item.get("height", 0) or 0)
                        if area >= best[0]:
                            best = (area, item["file_id"])
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    walk(data)
    return best[1]


async def rich_request(bot, method, chat_id, caption, rows, message_id=None, image_path=None, file_id=None):
    upload = None if file_id else "rich_photo_upload"
    body = f'<img src="tg://photo?id=screen_photo"/>\n{caption}'
    buttons = to_rich(rows) if rows else ""
    if buttons:
        body += "\n" + buttons
    source = file_id or f"attach://{upload}"
    rich = {
        "html": body,
        "media": [{"id": "screen_photo", "media": {"type": "photo", "media": source}}],
    }
    data = {"chat_id": str(chat_id), "rich_message": json.dumps(rich, ensure_ascii=False)}
    if message_id is not None:
        data["message_id"] = str(message_id)
    files = None
    if file_id is None:
        with open(image_path, "rb") as stream:
            files = {upload: (os.path.basename(image_path), stream.read(), "image/jpeg")}
    timeout = httpx.Timeout(8.0, connect=3.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(f"https://api.telegram.org/bot{bot.token}/{method}", data=data, files=files)
    try:
        payload = resp.json()
    except ValueError:
        raise RuntimeError(f"Telegram {method} returned HTTP {resp.status_code} with an invalid response.")
    if not resp.is_success or not payload.get("ok"):
        desc = payload.get("description") or f"HTTP {resp.status_code}"
        if "method not found" in desc.lower() or "unknown method" in desc.lower():
            RICH_UNAVAILABLE[0] = True
        raise RuntimeError(f"Telegram {method} failed: {desc}")
    return payload.get("result") or {}


SESSIONS = {}
MEMORY_USERS = set()  # in-memory fallback and current-process recent users
DB_SEEN_USERS = set()
DB_WRITE_TASKS = set()
_DB = None
BROADCAST_WAIT = set()  # owner ids waiting to send the next message
BROADCAST_PENDING = {}  # owner id -> (chat_id, message_id)


async def db_init():
    global _DB
    if not DATABASE_URL:
        log.warning("DATABASE_URL is not set: broadcast only reaches users seen since this start.")
        return
    try:
        import asyncpg
        _DB = await asyncpg.create_pool(
            DATABASE_URL, min_size=1, max_size=3, timeout=5, command_timeout=5
        )
        await asyncio.wait_for(
            _DB.execute(
                "CREATE TABLE IF NOT EXISTS nucifer_users (user_id BIGINT PRIMARY KEY, seen_at TIMESTAMPTZ DEFAULT now())"
            ),
            timeout=5,
        )
        log.info("User database connected")
    except Exception as exc:
        log.warning("Database unavailable; using in-memory user list: %s", exc)
        if _DB is not None:
            try:
                await _DB.close()
            except Exception:
                pass
        _DB = None


async def _save_user(uid):
    if _DB is None:
        return
    try:
        await asyncio.wait_for(
            _DB.execute(
                "INSERT INTO nucifer_users (user_id) VALUES ($1) ON CONFLICT (user_id) DO NOTHING", uid
            ),
            timeout=3,
        )
    except Exception as exc:
        log.warning("Could not save user %s: %s", uid, exc)


async def remember_user(uid):
    """Record a user without making the command wait on a database round trip."""
    MEMORY_USERS.add(uid)
    if _DB is None or uid in DB_SEEN_USERS:
        return
    DB_SEEN_USERS.add(uid)
    task = asyncio.create_task(_save_user(uid))
    DB_WRITE_TASKS.add(task)
    task.add_done_callback(DB_WRITE_TASKS.discard)


async def all_user_ids():
    if _DB is not None:
        try:
            rows = await asyncio.wait_for(_DB.fetch("SELECT user_id FROM nucifer_users"), timeout=5)
            return list(set(MEMORY_USERS).union(row["user_id"] for row in rows))
        except Exception as exc:
            log.warning("Could not fetch broadcast recipients from database: %s", exc)
    return list(MEMORY_USERS)


def session(uid):
    return SESSIONS.setdefault(uid, {
        "sid": secrets.token_hex(3).upper(),
        "verified": False,
        "mid": None,
        "rich": False,
        "image": None,
        "file_id": None,
        "number": None,
        "info": None,
    })


PHOTO_FILE_IDS = {}  # Telegram file_id cache: uploads each fixed image only once.


async def show(bot, chat_id, uid, image, caption, rows):
    """Render one screen; serialize edits per user to avoid racing message IDs."""
    s = session(uid)
    lock = s.setdefault("_render_lock", asyncio.Lock())
    async with lock:
        await _show_screen(bot, chat_id, uid, image, fit_caption(caption), rows)


async def _show_screen(bot, chat_id, uid, image, caption, rows):
    """Use standard Telegram photo messages, with optional one-shot Rich Message fallback."""
    s = session(uid)
    mid = s.get("mid")
    if RICH_MESSAGES_ENABLED and not RICH_UNAVAILABLE[0]:
        try:
            if mid is None:
                result = await rich_request(bot, "sendRichMessage", chat_id, caption, rows, image_path=image)
                if not result.get("message_id"):
                    raise RuntimeError("sendRichMessage returned no message_id")
                s["mid"] = int(result["message_id"])
                s["file_id"] = photo_file_id(result)
            else:
                same = s.get("image") == image and s.get("file_id")
                result = await rich_request(
                    bot, "editMessageText", chat_id, caption, rows, message_id=mid,
                    image_path=None if same else image,
                    file_id=s["file_id"] if same else None,
                )
                s["file_id"] = photo_file_id(result) or (s.get("file_id") if same else None)
            s["chat"] = chat_id
            s["image"] = image
            s["rich"] = True
            return
        except Exception as exc:
            # Never repeat a slow/unsupported rich call for every screen.
            RICH_UNAVAILABLE[0] = True
            log.warning("Rich Message unavailable; switching to native Telegram photos: %s", exc)

    kb = to_markup(rows) if rows else None
    cached_file_id = PHOTO_FILE_IDS.get(image)
    photo = cached_file_id or FSInputFile(image)

    if mid and not s.get("rich"):
        try:
            edited = await bot.edit_message_media(
                chat_id=chat_id,
                message_id=mid,
                media=InputMediaPhoto(media=photo, caption=caption, parse_mode=ParseMode.HTML),
                reply_markup=kb,
            )
            if getattr(edited, "photo", None):
                PHOTO_FILE_IDS[image] = edited.photo[-1].file_id
            s.update(image=image, chat=chat_id, rich=False, file_id=None)
            return
        except TelegramAPIError as exc:
            if "not modified" in str(exc).lower():
                return
            # A stale cached file_id should not prevent the local file upload fallback.
            if cached_file_id:
                PHOTO_FILE_IDS.pop(image, None)
                photo = FSInputFile(image)
                try:
                    edited = await bot.edit_message_media(
                        chat_id=chat_id,
                        message_id=mid,
                        media=InputMediaPhoto(media=photo, caption=caption, parse_mode=ParseMode.HTML),
                        reply_markup=kb,
                    )
                    if getattr(edited, "photo", None):
                        PHOTO_FILE_IDS[image] = edited.photo[-1].file_id
                    s.update(image=image, chat=chat_id, rich=False, file_id=None)
                    return
                except TelegramAPIError as retry_exc:
                    if "not modified" in str(retry_exc).lower():
                        return
                    log.debug("Could not edit screen %s; sending a replacement: %s", mid, retry_exc)
            else:
                log.debug("Could not edit screen %s; sending a replacement: %s", mid, exc)

    msg = await bot.send_photo(
        chat_id=chat_id,
        photo=photo,
        caption=caption,
        parse_mode=ParseMode.HTML,
        reply_markup=kb,
    )
    if getattr(msg, "photo", None):
        PHOTO_FILE_IDS[image] = msg.photo[-1].file_id
    if mid and mid != msg.message_id:
        try:
            await bot.delete_message(chat_id, mid)
        except TelegramAPIError:
            pass
    s.update(mid=msg.message_id, chat=chat_id, image=image, rich=False, file_id=None)


_MEMBER_CHECKS = {}


async def _fetch_channel_status(bot, uid):
    """Check all required channels concurrently; return None on verification failure."""
    if not CHANNELS:
        return []

    async def check_one(channel):
        try:
            member = await asyncio.wait_for(
                bot.get_chat_member(chat_id=channel["chat"], user_id=uid),
                timeout=MEMBER_CHECK_TIMEOUT,
            )
            status = str(getattr(member.status, "value", member.status)).lower()
            not_in = status in ("left", "kicked", "banned") or (
                status == "restricted" and not bool(getattr(member, "is_member", False))
            )
            return channel, not_in, None
        except (TelegramAPIError, asyncio.TimeoutError) as exc:
            return channel, None, exc
        except Exception as exc:
            return channel, None, exc

    results = await asyncio.gather(*(check_one(ch) for ch in CHANNELS))
    missing = []
    errors = []
    for channel, not_in, error in results:
        if error is not None:
            errors.append((channel, error))
        elif not_in:
            missing.append(channel)
    if errors:
        for channel, error in errors:
            log.warning("Could not verify membership in %s: %s", channel["chat"], error)
        return None
    return missing


def _clear_membership_task(uid, task):
    if _MEMBER_CHECKS.get(uid) is task:
        _MEMBER_CHECKS.pop(uid, None)


async def channel_status(bot, uid):
    """Fresh membership check for each action; overlapping checks for one user coalesce."""
    task = _MEMBER_CHECKS.get(uid)
    if task is None or task.done():
        task = asyncio.create_task(_fetch_channel_status(bot, uid))
        _MEMBER_CHECKS[uid] = task
        task.add_done_callback(lambda finished, user_id=uid: _clear_membership_task(user_id, finished))
    try:
        return await asyncio.shield(task)
    except Exception as exc:
        log.warning("Membership verification failed for user %s: %s", uid, exc)
        return None


def _user_name(user):
    return (user.full_name or "User")[:30]


async def show_join(bot, chat_id, user, missing):
    """Join screen; uses the membership result already fetched by the gate."""
    s = session(user.id)
    s["verified"] = False
    await show(bot, chat_id, user.id, INTRO_SQUARE,
               join_caption(_user_name(user), s["sid"]), join_rows(missing))


async def show_intro(bot, chat_id, user):
    """Show the original intro screen after successful channel verification."""
    s = session(user.id)
    s["verified"] = True
    await show(bot, chat_id, user.id, INTRO_SQUARE,
               join_caption(_user_name(user), s["sid"], joined=True),
               [[Btn("📋 Open Menu", data="menu", style="success")]])


async def show_menu(bot, chat_id, user):
    s = session(user.id)
    await show(bot, chat_id, user.id, MENU_SQUARE, menu_caption(_user_name(user), s["sid"]), menu_rows())


def join_rows(missing):
    rows = []
    if missing:
        rows.append([Btn(f"✅ {ch['label']}", url=ch["url"], style="success") for ch in missing])
    rows.append([Btn("✅ Verify", data="verify", style="success")])
    return rows


def menu_rows():
    return [
        [Btn("🔎 Ban Check", data="ban_check", style="success"), Btn("🎵 Shadow Ban Check", data="tiktok", style="success")],
        [Btn("❓ Help", data="help"), Btn("🔗 Connect", url=CONTACT_URL)],
        [Btn("🛡 Ban Method", data="ban_method")],
    ]


def back_rows():
    return [[Btn("⬅ Back to Menu", data="menu")]]


def tiktok_rows():
    return [
        [Btn("🔁 Check Another", data="tiktok", style="success")],
        [Btn("⬅ Back to Menu", data="menu")],
    ]


def result_rows():
    return [
        [Btn("🔁 Check Another", data="ban_check", style="success")],
        [Btn("📤 Share to WhatsApp", data="share")],
        [Btn("⬅ Back to Menu", data="menu")],
    ]


_HTTP_CLIENT = None


async def http_client():
    """Reuse a pooled HTTP client for checker requests to avoid reconnect overhead."""
    global _HTTP_CLIENT
    if _HTTP_CLIENT is None or _HTTP_CLIENT.is_closed:
        timeout = httpx.Timeout(18.0, connect=5.0)
        limits = httpx.Limits(max_connections=40, max_keepalive_connections=20)
        _HTTP_CLIENT = httpx.AsyncClient(timeout=timeout, limits=limits)
    return _HTTP_CLIENT


async def _checker_call(method, path, **kwargs):
    """One request to the Baron checker. Returns (ok, body); logs the raw output on Render."""
    try:
        client = await http_client()
        resp = await client.request(
            method, f"{BANCHECK_BASE}{path}",
            headers={"Authorization": f"Bearer {BANCHECK_API_KEY}", "Accept": "application/json"},
            **kwargs,
        )
    except httpx.HTTPError as exc:
        log.warning("Ban checker %s %s failed: %s", method, path, type(exc).__name__)
        raise CheckError("The checker is not responding. Try again in a moment.")
    log.info("Ban checker %s %s -> HTTP %s", method, path, resp.status_code)
    try:
        body = resp.json()
    except ValueError:
        body = None
    return resp.is_success, body


async def check_with_check_endpoint(number):
    """POST /api/v2/check: exact reason, active/banned status and appeal flag."""
    if not BANCHECK_API_KEY:
        raise CheckError("The ban checker is not configured yet. The admin needs to add BANCHECK_API_KEY.")
    ok, body = await _checker_call("POST", "/api/v2/check", json={"number": f"+{number}"})
    if not ok:
        log.warning("Ban checker check HTTP error: %s", str(body)[:300])
        raise CheckError("The checker is unavailable right now. Try again later.")
    return parse_ban_answer(body)


async def check_with_appeal_status(number):
    """GET /api/v2/appeal-status, trying each parameter name."""
    if not BANCHECK_API_KEY:
        raise CheckError("The ban checker is not configured yet. The admin needs to add BANCHECK_API_KEY.")
    last_status = None
    preferred = APPEAL_PARAM_CACHED[0]
    candidates = ([preferred] if preferred else []) + [
        param for param in APPEAL_PARAM_CANDIDATES if param != preferred
    ]
    for param in candidates:
        ok, body = await _checker_call("GET", APPEAL_PATH, params={param: number})
        if ok:
            APPEAL_PARAM_CACHED[0] = param
            log.info("Appeal-status parameter selected: '%s'", param)
            return parse_appeal_status(body)
        last_status = body
        log.warning("Appeal-status rejected parameter '%s': %s", param, str(body)[:200])
    log.warning("Appeal-status failed for every parameter name: %s", str(last_status)[:300])
    raise CheckError("The checker rejected the request. The admin needs to check the appeal-status setup.")


async def check_number(number):
    """Runs /api/v2/check and /api/v2/appeal-status together and combines them."""
    if not BANCHECK_API_KEY:
        raise CheckError("The ban checker is not configured yet. The admin needs to add BANCHECK_API_KEY.")
    check_result, appeal_result = await asyncio.gather(
        check_with_check_endpoint(number), check_with_appeal_status(number), return_exceptions=True)
    check_info = None if isinstance(check_result, Exception) else check_result
    appeal_info = None if isinstance(appeal_result, Exception) else appeal_result
    if isinstance(check_result, Exception):
        log.warning("Check endpoint failed: %s: %s", type(check_result).__name__, check_result)
    if isinstance(appeal_result, Exception):
        log.warning("Appeal-status failed: %s: %s", type(appeal_result).__name__, appeal_result)
    if check_info is None and appeal_info is None:
        raise CheckError("The checker is unavailable right now. Try again later.")

    banned = check_info["banned"] if check_info else appeal_info["banned"]
    info = {"banned": banned, "ban_type": "Not provided", "reason": None, "appeal": False, "ban_time": "-"}
    if check_info:
        info["ban_type"] = check_info["ban_type"]
        info["reason"] = check_info["reason"]
        info["appeal"] = check_info["appeal"] if banned else False
    if banned and appeal_info:
        info["ban_type"] = appeal_info["ban_type"]
        info["appeal"] = appeal_info["appeal"]
        info["ban_time"] = appeal_info["ban_time"]
        info["reason"] = info["reason"] or appeal_info["reason"]
    info["reason"] = info["reason"] or WHATSAPP_REASON_FALLBACK  # only when the endpoints give no reason
    return info


async def check_tiktok(url):
    if not RAPIDAPI_KEY:
        raise CheckError("The TikTok checker is not configured yet. The admin needs to add RAPIDAPI_KEY.")
    try:
        client = await http_client()
        resp = await client.get(
            f"https://{RAPIDAPI_HOST}{TIKTOK_CHECK_PATH}",
            params={TIKTOK_URL_PARAM: url},
            headers={
                "X-RapidAPI-Key": RAPIDAPI_KEY,
                "X-RapidAPI-Host": RAPIDAPI_HOST,
                "Accept": "application/json",
            },
        )
    except httpx.HTTPError as exc:
        log.warning("TikTok checker request failed: %s", type(exc).__name__)
        raise CheckError("The TikTok checker is not responding. Try again in a moment.")
    try:
        body = resp.json()
    except ValueError:
        body = None
    if not resp.is_success:
        log.warning("TikTok checker HTTP %s: %s", resp.status_code, str(body)[:300])
        raise CheckError("The TikTok checker is unavailable right now. Try again later.")
    return parse_tiktok_answer(body)


async def require_verified(bot, chat_id, user):
    """Run the force-join check before every user feature action."""
    if user is None:
        return False
    await remember_user(user.id)  # schedules persistence; never waits on database I/O
    if is_owner(user):
        return True

    missing = await channel_status(bot, user.id)
    if missing is None:
        await show(
            bot, chat_id, user.id, INTRO_SQUARE,
            f"<b>⚠ Couldn't verify channel membership right now.</b>\n"
            f"<i>Please tap Verify again shortly.</i>\n"
            f"<i>{html.escape(BRAND_LINE)}</i>",
            [[Btn("✅ Retry verification", data="verify", style="success")]],
        )
        return False
    if missing:
        await show_join(bot, chat_id, user, missing)
        return False
    return True



dp = Dispatcher()
MENU_SQUARE = None
INTRO_SQUARE = None
SQUARE_BACKGROUNDS = []


@dp.message(CommandStart())
async def on_start(message):
    session(message.from_user.id)["mid"] = None  # fresh screen on /start
    if await require_verified(message.bot, message.chat.id, message.from_user):
        await show_intro(message.bot, message.chat.id, message.from_user)


@dp.callback_query(F.data == "verify")
async def on_verify(cb):
    user = cb.from_user
    session(user.id)["mid"] = cb.message.message_id
    await remember_user(user.id)
    if is_owner(user):
        await cb.answer("Verified ✅")
        await show_intro(cb.bot, cb.message.chat.id, user)
        return
    missing = await channel_status(cb.bot, user.id)
    if missing is None:
        await cb.answer("Couldn't verify right now. Try again shortly.", show_alert=True)
    elif missing:
        await cb.answer("Join the channels first.", show_alert=True)
        await show_join(cb.bot, cb.message.chat.id, user, missing)
    else:
        await cb.answer("Verified ✅")
        await show_intro(cb.bot, cb.message.chat.id, user)


@dp.callback_query(F.data == "menu")
async def on_menu(cb):
    session(cb.from_user.id)["mid"] = cb.message.message_id
    await cb.answer()
    if await require_verified(cb.bot, cb.message.chat.id, cb.from_user):
        await show_menu(cb.bot, cb.message.chat.id, cb.from_user)


@dp.callback_query(F.data == "ban_check")
async def on_ban_check(cb):
    user = cb.from_user
    session(user.id)["mid"] = cb.message.message_id
    await cb.answer()
    if not await require_verified(cb.bot, cb.message.chat.id, user):
        return
    s = session(user.id)
    await show(cb.bot, cb.message.chat.id, user.id, random.choice(SQUARE_BACKGROUNDS),
               prompt_caption(_user_name(user), s["sid"]), back_rows())


@dp.callback_query(F.data == "help")
async def on_help(cb):
    user = cb.from_user
    session(user.id)["mid"] = cb.message.message_id
    await cb.answer()
    if await require_verified(cb.bot, cb.message.chat.id, user):
        await show(cb.bot, cb.message.chat.id, user.id, MENU_SQUARE, HELP_TEXT, back_rows())


@dp.callback_query(F.data == "ban_method")
async def on_ban_method(cb):
    user = cb.from_user
    session(user.id)["mid"] = cb.message.message_id
    await cb.answer()
    if await require_verified(cb.bot, cb.message.chat.id, user):
        await show(cb.bot, cb.message.chat.id, user.id, MENU_SQUARE, BAN_METHOD_TEXT, back_rows())


@dp.callback_query(F.data == "tiktok")
async def on_tiktok(cb):
    user = cb.from_user
    session(user.id)["mid"] = cb.message.message_id
    await cb.answer()
    if not await require_verified(cb.bot, cb.message.chat.id, user):
        return
    s = session(user.id)
    await show(cb.bot, cb.message.chat.id, user.id, random.choice(SQUARE_BACKGROUNDS),
               tiktok_prompt_caption(_user_name(user), s["sid"]), back_rows())


@dp.callback_query(F.data == "share")
async def on_share(cb):
    if not await require_verified(cb.bot, cb.message.chat.id, cb.from_user):
        await cb.answer()
        return
    s = session(cb.from_user.id)
    if not s.get("number") or not s.get("info"):
        await cb.answer("Run a ban check first.", show_alert=True)
        return
    await cb.answer("Preparing image...")
    os.makedirs(WORK, exist_ok=True)
    card_path = os.path.join(WORK, f"share-{uuid_hex()}.jpg")
    await asyncio.to_thread(make_result_card, SECOND_IMAGE, card_path, s["number"], s["info"])
    wa_link = "https://wa.me/?text=" + quote(share_summary(s["number"], s["info"]))
    kb = to_markup([[Btn("📲 Open WhatsApp", url=wa_link)]])
    await cb.bot.send_photo(cb.message.chat.id, FSInputFile(card_path), reply_markup=kb)
    try:
        os.remove(card_path)
    except OSError:
        pass


async def handle_tiktok(message, url):
    user = message.from_user
    if not await require_verified(message.bot, message.chat.id, user):
        return
    try:
        await message.delete()
    except TelegramAPIError:
        pass
    s = session(user.id)
    await show(message.bot, message.chat.id, user.id, random.choice(SQUARE_BACKGROUNDS),
               f"<b>◈ CHECKING TIKTOK ◈</b>\n<i>Please wait...</i>\n<i>{html.escape(BRAND_LINE)}</i>", [])
    try:
        info = await check_tiktok(url)
    except CheckError as exc:
        await show(message.bot, message.chat.id, user.id, MENU_SQUARE,
                   f"<b>⚠ {html.escape(str(exc))}</b>\n<i>{html.escape(BRAND_LINE)}</i>", back_rows())
        return
    await show(message.bot, message.chat.id, user.id, random.choice(SQUARE_BACKGROUNDS),
               tiktok_caption(info), tiktok_rows())


def _owner_is_writing(message):
    return bool(message.from_user) and message.from_user.id in BROADCAST_WAIT


@dp.message(Command("broadcast"))
async def on_broadcast_command(message: Message):
    if not is_owner(message.from_user):
        return
    await remember_user(message.from_user.id)
    BROADCAST_WAIT.add(message.from_user.id)
    await message.answer("Send the message to broadcast (text, photo, or video). Send /cancel to stop.")


@dp.message(_owner_is_writing)
async def on_broadcast_content(message: Message):
    uid = message.from_user.id
    text = (message.text or "").strip()
    if text.lower() == "/cancel":
        BROADCAST_WAIT.discard(uid)
        await message.answer("Broadcast cancelled.")
        return
    if text.startswith("/"):
        return  # other commands still work while waiting
    BROADCAST_WAIT.discard(uid)
    BROADCAST_PENDING[uid] = (message.chat.id, message.message_id)
    count = len(await all_user_ids())
    await message.answer(
        f"Send this to <b>{count}</b> users?",
        reply_markup=to_markup([
            [Btn("✅ Send to all", data="bc_send", style="success")],
            [Btn("❌ Cancel", data="bc_cancel", style="danger")],
        ]),
    )


@dp.callback_query(F.data == "bc_cancel")
async def on_bc_cancel(cb):
    if not is_owner(cb.from_user):
        await cb.answer("Owner only.", show_alert=True)
        return
    BROADCAST_PENDING.pop(cb.from_user.id, None)
    await cb.answer("Broadcast cancelled.")


@dp.callback_query(F.data == "bc_send")
async def on_bc_send(cb):
    if not is_owner(cb.from_user):
        await cb.answer("Owner only.", show_alert=True)
        return
    pending = BROADCAST_PENDING.pop(cb.from_user.id, None)
    if not pending:
        await cb.answer("Nothing to send. Use /broadcast again.", show_alert=True)
        return
    await cb.answer("Broadcasting...")
    asyncio.create_task(run_broadcast(cb.bot, cb.message.chat.id, pending))


async def run_broadcast(bot, owner_chat, pending):
    from_chat, message_id = pending
    user_ids = await all_user_ids()
    sent = failed = 0
    for uid in user_ids:
        try:
            await bot.copy_message(chat_id=uid, from_chat_id=from_chat, message_id=message_id)
            sent += 1
        except TelegramAPIError:
            failed += 1  # blocked the bot, deleted the account, or Telegram refused
        await asyncio.sleep(0.05)  # stay under Telegram's rate limit
    await bot.send_message(
        owner_chat,
        f"📣 <b>Broadcast finished</b>\nUsers: <b>{len(user_ids)}</b>\nSent: <b>{sent}</b>\nFailed: <b>{failed}</b>",
    )


@dp.message(F.text)
async def on_number(message):
    text = message.text or ""
    tiktok = TIKTOK_RE.search(text)
    if tiktok:
        await handle_tiktok(message, tiktok.group(0))
        return
    if not text.lstrip().startswith(("?", "¿")):
        return  # ordinary chat: ignore
    user = message.from_user
    number = parse_number(text)
    if not await require_verified(message.bot, message.chat.id, user):
        return
    try:
        await message.delete()
    except TelegramAPIError:
        pass
    if not number:
        await message.answer(
            "That number doesn't look right. Start with ? or ¿ and include the country code, "
            "for example <code>?234 800 000 0000</code>."
        )
        return

    s = session(user.id)
    await show(message.bot, message.chat.id, user.id, random.choice(SQUARE_BACKGROUNDS),
               f"<b>◈ CHECKING +{html.escape(number)} ◈</b>\n<i>Please wait...</i>\n<i>{html.escape(BRAND_LINE)}</i>", [])
    try:
        info = await check_number(number)
    except CheckError as exc:
        await show(message.bot, message.chat.id, user.id, MENU_SQUARE,
                   f"<b>⚠ {html.escape(str(exc))}</b>\n<i>{html.escape(BRAND_LINE)}</i>", back_rows())
        return

    s["number"] = number
    s["info"] = info
    await show(message.bot, message.chat.id, user.id, random.choice(SQUARE_BACKGROUNDS),
               result_caption(number, info), result_rows())


def uuid_hex():
    return secrets.token_hex(6)


async def health_server():
    app = web.Application()
    app.router.add_get("/", lambda request: web.Response(text=f"{BOT_NAME} is running"))
    app.router.add_get("/health", lambda request: web.Response(text="ok"))
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    log.info("Web server on port %s", PORT)


def prepare_assets():
    global MENU_SQUARE, INTRO_SQUARE, SQUARE_BACKGROUNDS
    os.makedirs(WORK, exist_ok=True)
    MENU_SQUARE = make_square(MENU_IMAGE, os.path.join(WORK, "menu-square.jpg"))
    INTRO_SQUARE = make_square(INTRO_IMAGE, os.path.join(WORK, "intro-square.jpg"))
    SQUARE_BACKGROUNDS = [
        make_square(path, os.path.join(WORK, f"bg-{os.path.basename(path)}"))
        for path in background_pool()
    ]


async def keepalive_loop(url, interval=600):
    """Ping our own /health endpoint using the shared HTTP connection pool."""
    client = await http_client()
    while True:
        await asyncio.sleep(interval)
        try:
            resp = await client.get(url.rstrip("/") + "/health")
            log.info("Keep-alive -> %s", resp.status_code)
        except Exception as exc:
            log.warning("Keep-alive failed: %s", type(exc).__name__)


async def main():
    if not BOT_TOKEN:
        raise SystemExit("BOT_TOKEN is not set. Add it in Render environment variables.")
    if not BANCHECK_API_KEY:
        log.warning("BANCHECK_API_KEY is not set. Ban checks will show a setup message.")
    prepare_assets()
    await db_init()
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    if OWNER_IDS:
        log.info("Owner authorization loaded for %s numeric ID(s)", len(OWNER_IDS))
    else:
        log.warning("No valid OWNER_ID / OWNER_IDS set; owner-only features will not be available")
    try:
        await bot.set_my_description(description=BOT_DESCRIPTION[:512])
        await bot.set_my_short_description(short_description=BOT_SHORT_DESCRIPTION[:120])
        log.info(
            "Bot description set (description=%s/512, short=%s/120)",
            len(BOT_DESCRIPTION[:512]), len(BOT_SHORT_DESCRIPTION[:120]),
        )
    except TelegramAPIError as exc:
        log.warning("Could not set bot description: %s", exc)
    await health_server()
    if RENDER_EXTERNAL_URL:
        asyncio.create_task(keepalive_loop(RENDER_EXTERNAL_URL))
    await bot.delete_webhook(drop_pending_updates=True)
    log.info("%s is running. %s", BOT_NAME, BRAND_LINE)
    try:
        await dp.start_polling(bot)
    finally:
        if _HTTP_CLIENT is not None:
            await _HTTP_CLIENT.aclose()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
