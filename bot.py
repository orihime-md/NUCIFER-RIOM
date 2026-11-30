"""NUCIFER RIOM - WhatsApp ban checker Telegram bot.  Built by Boltix Lab."""
import asyncio
import contextlib
import glob
import html
import json
import logging
import os
import random
import re
import secrets
import statistics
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
CAPTION_LIMIT = 500  # visible characters; Telegram reported this limit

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
INTRO_IMAGE = os.path.join(BASE, "intro.jpg")  # the /start intro screen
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
RICH_MESSAGES_ENABLED = _env("RICH_MESSAGES_ENABLED", "true").lower() == "true"
_owner_digits = re.sub(r"\D", "", _env("OWNER_ID"))  # digits only, so "123456 " or "id: 123456" still work
OWNER_ID = int(_owner_digits) if _owner_digits else 0  # bypasses the join gate, can broadcast
DATABASE_URL = _env("DATABASE_URL")  # Render Postgres; stores users for broadcast
MEMBER_CACHE_SECONDS = 60
RAPIDAPI_KEY = _env("RAPIDAPI_KEY")
RAPIDAPI_HOST = _env("RAPIDAPI_HOST", "tiktok-download5.p.rapidapi.com")
TS_VIDEO_PATH = _env("TS_VIDEO_PATH", "/getVideo")  # confirmed in the RapidAPI code snippet
TS_USER_PATH = _env("TS_USER_PATH", "/userPublishVideo")  # confirmed in the RapidAPI playground
TS_SAMPLE_COUNT = 15
SHADOW_VIEW_THRESHOLD = int(_env("SHADOW_VIEW_THRESHOLD", "200") or 200)  # views below this after 48h = likely shadow ban
TIKTOK_URL_PARAM = _env("TIKTOK_URL_PARAM", "url")
CHANNELS = [
    {"chat": chat, "url": url, "label": f"Join {chat.lstrip('@')}"}
    for chat, url in ((CHANNEL_1_ID, CHANNEL_1_URL), (CHANNEL_2_ID, CHANNEL_2_URL)) if chat
]
APPEAL_PATH = "/api/v2/appeal-status"
APPEAL_PARAM_CANDIDATES = [p for p in dict.fromkeys(
    [_env("APPEAL_PARAM"), "phone_number", "phone", "number"]) if p]  # first one the server accepts is kept
TIKTOK_RE = re.compile(r"https?://[^\s]*tiktok\.com/[^\s]+", re.I)
PORT = int(_env("PORT", "10000"))
RENDER_EXTERNAL_URL = _env("RENDER_EXTERNAL_URL")  # set automatically by Render
SIZE = 1024
PANEL_W = 420
IMG_W = SIZE - PANEL_W
RICH_UNAVAILABLE = [False]
HTTP_CLIENT = None  # one shared connection pool for Telegram and checker calls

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

def _to_int(value):
    try:
        return int(float(str(value).replace(",", "")))
    except (TypeError, ValueError):
        return None


def _parse_post_time(raw):
    """Unix seconds or an ISO date string -> aware datetime, or None."""
    if raw is None:
        return None
    text = str(raw).strip()
    try:
        return datetime.fromtimestamp(int(float(text)), tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        pass
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _items_from(body):
    """The list of videos in a user-posts reply, whatever the wrapper is."""
    best = []

    def walk(value):
        nonlocal best
        if isinstance(value, list):
            if value and all(isinstance(i, dict) for i in value) and len(value) > len(best):
                best = value
            for child in value:
                walk(child)
        elif isinstance(value, dict):
            for child in value.values():
                walk(child)

    walk(body)
    return best


def _top(item, names):
    """A top-level field of the video itself, so nested author or music fields are never used."""
    norm = {re.sub(r"[^a-z]", "", str(k).lower()): v for k, v in item.items()}
    for name in names:
        value = norm.get(name)
        if value not in (None, "", []) and not isinstance(value, (dict, list)):
            return str(value).strip()
    return None


def _video_stats(item):
    flat = _flat(item, {})
    return {
        "id": _top(item, ["videoid", "awemeid", "id"]) or _pick(flat, ["videoid", "awemeid"]),
        "posted": _parse_post_time(_top(item, ["createtime"]) or _pick(flat, ["createtime", "createdat"])),
        "views": _to_int(_top(item, ["playcount"]) or _pick(flat, ["playcount", "viewcount", "views"])),
        "likes": _to_int(_top(item, ["diggcount"]) or _pick(flat, ["diggcount", "likecount", "likes"])),
        "comments": _to_int(_top(item, ["commentcount"]) or _pick(flat, ["commentcount", "comments"])),
        "shares": _to_int(_top(item, ["sharecount"]) or _pick(flat, ["sharecount", "shares"])),
    }


def judge_video(target, others):
    """Compares one video with the posts made just before and after it.
    Returns (verdict, compared_count). Verdict is True, False, or None when there is not enough to judge."""
    if target["posted"] is None or target["views"] is None:
        return None, 0
    if (datetime.now(timezone.utc) - target["posted"]).total_seconds() < 48 * 3600:
        return None, 0  # too new for its numbers to settle
    before = sorted((o for o in others if o["posted"] and o["posted"] < target["posted"]),
                    key=lambda o: o["posted"])[-7:]
    after = sorted((o for o in others if o["posted"] and o["posted"] > target["posted"]),
                   key=lambda o: o["posted"])[:7]
    neighbours = [o for o in before + after if o["views"] is not None]
    if len(neighbours) < 4:
        return None, len(neighbours)
    views_mid = statistics.median(o["views"] for o in neighbours)
    if views_mid < 100:
        return None, len(neighbours)  # the account's own baseline is too small to compare against
    likes_mid = statistics.median(o["likes"] or 0 for o in neighbours)
    rates = [((o["likes"] or 0) + (o["comments"] or 0) + (o["shares"] or 0)) / o["views"]
             for o in neighbours if o["views"] > 0]
    rate_mid = statistics.median(rates) if rates else None

    views = target["views"]
    likes = target["likes"] or 0
    rate = ((likes + (target["comments"] or 0) + (target["shares"] or 0)) / views) if views > 0 else None
    if views >= 0.5 * views_mid:
        return False, len(neighbours)  # reach is normal, so nothing is being held back
    signals = 0
    signals += views < 0.3 * views_mid
    signals += likes < 0.3 * likes_mid
    if rate is not None and rate_mid is not None:
        signals += rate < 0.5 * rate_mid
    if signals >= 2:
        return True, len(neighbours)
    if signals == 0:
        return False, len(neighbours)
    return None, len(neighbours)


def parse_tiktok_answer(body, others_body):
    """Reads the video reply and the account's post list, and returns the verdict and figures."""
    if not isinstance(body, dict):
        raise CheckError("Could not read that video. Check the link and try again.")
    root = body.get("data") if isinstance(body.get("data"), dict) else body
    target = _video_stats(root)
    flat = _flat(root, {})
    flag = flat.get("shadowbanned") if isinstance(flat.get("shadowbanned"), bool) else None
    others = [_video_stats(i) for i in _items_from(others_body or {})]
    others = [o for o in others if not (
        (target["id"] and o["id"] == target["id"]) or
        (target["posted"] and o["posted"] == target["posted"]))]
    if flag is not None:
        shadow, compared = flag, len(others)
    else:
        shadow, compared = judge_video(target, others)
    target["shadowbanned"] = shadow
    target["compared"] = compared
    return target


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
    """Length as Telegram counts it: HTML tags removed, entities decoded."""
    return len(html.unescape(re.sub(r"<[^>]+>", "", caption)))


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
        f"<b>🔎 SHADOW BAN CHECK</b>\n"
        f"<pre>{html.escape(kv_table(rows, separators=False, width=20))}</pre>\n"
        "<b>Send the TikTok video link.</b>\n"
        f"<i>{html.escape(BRAND_LINE)}</i>"
    )


def _yes_no(value):
    return "Not provided" if value is None else ("Yes" if value else "No")


def tiktok_caption(info):
    shadow = info["shadowbanned"]
    status = "UNKNOWN" if shadow is None else ("SHADOW BANNED 🚫" if shadow else "NOT SHADOW BANNED")
    icon = "⚪" if shadow is None else ("" if shadow else "🟢")
    views = info["views"] or 0
    engagement = (
        f"{((info['likes'] or 0) + (info['comments'] or 0) + (info['shares'] or 0)) / views * 100:.1f}%"
        if views else "Not provided")
    fmt = lambda v: f"{v:,}" if v is not None else "Not provided"
    rows = [
        ("POSTED", info["posted"].strftime("%d %b %Y %H:%M UTC") if info["posted"] else "Not provided"),
        ("VIEWS", fmt(info["views"])),
        ("LIKES", fmt(info["likes"])),
        ("COMMENTS", fmt(info["comments"])),
        ("SHARES", fmt(info["shares"])),
        ("ENGAGEMENT", engagement),
        ("COMPARED", str(info["compared"])),
    ]
    return (
        f"<b>◈ SHADOW BAN RESULT ◈</b>\n"
        f"<pre>{html.escape(kv_table(rows, separators=False, width=24))}</pre>\n"
        f"{(icon + ' ') if icon else ''}<b>{html.escape(status)}</b>\n"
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
from aiogram.exceptions import TelegramRetryAfter


def _shared_client():
    global HTTP_CLIENT
    if HTTP_CLIENT is None or HTTP_CLIENT.is_closed:
        HTTP_CLIENT = httpx.AsyncClient(
            timeout=45,
            limits=httpx.Limits(max_connections=100, max_keepalive_connections=30),
        )
    return HTTP_CLIENT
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
    async with contextlib.nullcontext(_shared_client()) as client:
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
MEMORY_USERS = set()  # fallback when DATABASE_URL is not set
_SEEN_USERS = set()  # users already saved this run
_DB = None
BROADCAST_WAIT = set()  # owner ids waiting to send the next message
BROADCAST_PENDING = {}  # owner id -> (chat_id, message_id)


async def db_init():
    global _DB
    if not DATABASE_URL:
        log.warning("DATABASE_URL is not set: broadcast only reaches users seen since this start.")
        return
    import asyncpg
    _DB = await asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=3)
    await _DB.execute(
        "CREATE TABLE IF NOT EXISTS nucifer_users (user_id BIGINT PRIMARY KEY, seen_at TIMESTAMPTZ DEFAULT now())")


async def remember_user(uid):
    if _DB is not None:
        try:
            await _DB.execute(
                "INSERT INTO nucifer_users (user_id) VALUES ($1) ON CONFLICT (user_id) DO NOTHING", uid)
            return
        except Exception as exc:
            log.warning("Could not save user %s: %s", uid, exc)
    MEMORY_USERS.add(uid)


async def all_user_ids():
    if _DB is not None:
        rows = await _DB.fetch("SELECT user_id FROM nucifer_users")
        return [row["user_id"] for row in rows]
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


_USER_LOCKS = {}


def _user_lock(uid):
    return _USER_LOCKS.setdefault(uid, asyncio.Lock())


def _navigate(uid):
    """The user moved to another screen: a running check must not overwrite it, and any TikTok step ends."""
    s = session(uid)
    s["ver"] = s.get("ver", 0) + 1
    s["ts_step"] = None


async def show(bot, chat_id, uid, image, caption, rows):
    async with _user_lock(uid):
        await _show_unlocked(bot, chat_id, uid, image, caption, rows)


async def _show_unlocked(bot, chat_id, uid, image, caption, rows):
    """Edit the user's current screen, or send it. Rich Message first, standard photo as fallback."""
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
            if "message is not modified" in str(exc).lower():
                return
            log.warning("Rich Message failed, using standard photo: %s", exc)

    kb = to_markup(rows) if rows else None
    if mid and not s.get("rich"):
        try:
            await bot.edit_message_media(
                chat_id=chat_id, message_id=mid,
                media=InputMediaPhoto(media=FSInputFile(image), caption=caption, parse_mode=ParseMode.HTML),
                reply_markup=kb,
            )
            s["image"] = image
            return
        except TelegramAPIError as exc:
            if "not modified" in str(exc).lower():
                return
    msg = await bot.send_photo(chat_id, FSInputFile(image), caption=caption, reply_markup=kb)
    if mid and mid != msg.message_id:
        try:
            await bot.delete_message(chat_id, mid)
        except TelegramAPIError:
            pass
    s.update(mid=msg.message_id, chat=chat_id, image=image, rich=False, file_id=None)


_MEMBER_OK_UNTIL = {}  # user id -> time until a passed check is trusted (fast path)


async def _one_channel(bot, ch, uid):
    """Status of one channel for one user. Retries once after Telegram's flood wait. None if unknown."""
    for attempt in range(2):
        try:
            member = await bot.get_chat_member(chat_id=ch["chat"], user_id=uid)
        except TelegramRetryAfter as exc:
            if attempt == 0:
                await asyncio.sleep(min(exc.retry_after, 3))
                continue
            return None
        except TelegramAPIError as exc:
            log.error("Could not verify membership in %s: %s", ch["chat"], exc)
            return None
        status = str(getattr(member.status, "value", member.status)).lower()
        not_in = status in ("left", "kicked", "banned") or (
            status == "restricted" and not bool(getattr(member, "is_member", False)))
        return ch if not_in else False
    return None


async def channel_status(bot, uid):
    """Channels the user has NOT joined, checked in parallel. None if any channel could not be checked."""
    results = await asyncio.gather(*(_one_channel(bot, ch, uid) for ch in CHANNELS))
    if any(r is None for r in results):
        return None  # fail closed; never silently skip a channel
    return [r for r in results if r]


async def is_member(bot, uid, fresh=False):
    """True if joined everywhere, False if not, None if Telegram cannot verify.
    A passed check is trusted for 60 seconds; Verify always checks fresh."""
    if not CHANNELS:
        return True
    if not fresh and _MEMBER_OK_UNTIL.get(uid, 0) > time.monotonic():
        return True
    missing = await channel_status(bot, uid)
    if missing is None:
        _MEMBER_OK_UNTIL.pop(uid, None)
        return None
    if missing:
        _MEMBER_OK_UNTIL.pop(uid, None)
        return False
    _MEMBER_OK_UNTIL[uid] = time.monotonic() + MEMBER_CACHE_SECONDS
    return True


def _user_name(user):
    return (user.full_name or "User")[:30]


async def show_join(bot, chat_id, user):
    """Join screen with only the channels this user still needs to join."""
    s = session(user.id)
    s["verified"] = False
    missing = await channel_status(bot, user.id)
    if missing is None:
        missing = CHANNELS  # cannot check: show all of them
    await show(bot, chat_id, user.id, INTRO_SQUARE,
               join_caption(_user_name(user), s["sid"]), join_rows(missing))


async def show_intro(bot, chat_id, user):
    """The 'what I can do' intro, for users who have already joined."""
    s = session(user.id)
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
        [Btn("🔒 Ban Method", data="ban_method")],
        [Btn("🧾 Generate Receipt", url="https://t.me/ReceiptM_bot"), Btn("📢 Channel React", data="channel_react")],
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


async def _checker_call(method, path, **kwargs):
    """One request to the Baron checker. Returns (ok, body); logs the raw output on Render."""
    try:
        async with contextlib.nullcontext(_shared_client()) as client:
            resp = await client.request(
                method, f"{BANCHECK_BASE}{path}",
                headers={"Authorization": f"Bearer {BANCHECK_API_KEY}", "Accept": "application/json"},
                **kwargs,
            )
    except httpx.HTTPError as exc:
        log.warning("Ban checker %s %s failed: %s: %s", method, path, type(exc).__name__, exc or "no details")
        raise CheckError("The checker is not responding. Try again in a moment.")
    log.info("Ban checker raw output %s %s (HTTP %s): %s", method, path, resp.status_code, resp.text[:3000])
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
    for param in APPEAL_PARAM_CANDIDATES:
        ok, body = await _checker_call("GET", APPEAL_PATH, params={param: number})
        if ok:
            log.info("Appeal-status accepted parameter name '%s'", param)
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


async def _rapid_get(path, params, label):
    """One GET to the TikTok service. A rate-limited reply is retried once after a short wait."""
    for attempt in range(2):
        try:
            async with contextlib.nullcontext(_shared_client()) as client:
                resp = await client.get(
                    f"https://{RAPIDAPI_HOST}{path}",
                    params=params,
                    headers={"x-rapidapi-key": RAPIDAPI_KEY, "x-rapidapi-host": RAPIDAPI_HOST,
                             "Accept": "application/json"},
                )
        except httpx.HTTPError as exc:
            log.warning("TikTok %s request failed: %s: %s", label, type(exc).__name__, exc or "no details")
            raise CheckError("The TikTok service is not responding. Try again in a moment.")
        log.info("TikTok %s raw output (HTTP %s): %s", label, resp.status_code, resp.text[:3000])
        if resp.status_code == 429 and attempt == 0:
            await asyncio.sleep(3)
            continue
        try:
            body = resp.json()
        except ValueError:
            body = None
        for _ in range(2):  # some replies are JSON wrapped in a JSON string
            if isinstance(body, str):
                try:
                    body = json.loads(body)
                except ValueError:
                    break
        if not resp.is_success or body is None:
            raise CheckError("The TikTok service is busy right now. Try again in a minute.")
        return body
    raise CheckError("The TikTok service is busy right now. Try again in a minute.")


async def check_tiktok(video_url, username):
    if not RAPIDAPI_KEY or not TS_VIDEO_PATH or not TS_USER_PATH:
        raise CheckError("The TikTok check is not configured yet. The admin needs to finish the setup.")
    # One request at a time, with a short pause, so the service does not rate-limit the second one
    try:
        video_res = await _rapid_get(TS_VIDEO_PATH, {"url": video_url, "hd": "1"}, "video")
    except CheckError:
        raise
    await asyncio.sleep(1.5)
    try:
        others_body = await _rapid_get(TS_USER_PATH, {"unique_id": username, "count": str(TS_SAMPLE_COUNT), "cursor": "0"}, "user")
    except CheckError:
        others_body = None  # the verdict can still use the video itself
    return parse_tiktok_answer(video_res, others_body)


async def require_verified(bot, chat_id, user):
    """Join gate run before every feature, like Boltix's ChannelGateMiddleware."""
    if user.id not in _SEEN_USERS:
        _SEEN_USERS.add(user.id)
        asyncio.create_task(remember_user(user.id))  # does not hold up the reply
    if OWNER_ID and user.id == OWNER_ID:
        return True
    status = await is_member(bot, user.id)
    if status is True:
        return True
    if status is None:
        await show(bot, chat_id, user.id, INTRO_SQUARE,
                   f"<b>⚠ Couldn't verify your membership right now. Try again in a moment.</b>\n"
                   f"<i>{html.escape(BRAND_LINE)}</i>",
                   [[Btn("✅ Verify", data="verify", style="success")]])
        return False
    await show_join(bot, chat_id, user)
    return False


dp = Dispatcher()
MENU_SQUARE = None
INTRO_SQUARE = None
SQUARE_BACKGROUNDS = []


@dp.message(CommandStart())
async def on_start(message):
    _navigate(message.from_user.id)
    session(message.from_user.id)["mid"] = None  # fresh screen on /start
    if await require_verified(message.bot, message.chat.id, message.from_user):
        await show_menu(message.bot, message.chat.id, message.from_user)


@dp.callback_query(F.data == "verify")
async def on_verify(cb):
    _navigate(cb.from_user.id)
    user = cb.from_user
    session(user.id)["mid"] = cb.message.message_id
    if OWNER_ID and user.id == OWNER_ID:
        status = True
    else:
        status = await is_member(cb.bot, user.id, fresh=True)
    if status is True:
        await cb.answer("Verified ✅")
        await show_menu(cb.bot, cb.message.chat.id, user)
    elif status is None:
        await cb.answer("Couldn't verify right now. Try again.", show_alert=True)
    else:
        await cb.answer("Join the channels first.", show_alert=True)
        await show_join(cb.bot, cb.message.chat.id, user)


@dp.callback_query(F.data == "menu")
async def on_menu(cb):
    _navigate(cb.from_user.id)
    session(cb.from_user.id)["mid"] = cb.message.message_id
    await cb.answer()
    if await require_verified(cb.bot, cb.message.chat.id, cb.from_user):
        await show_menu(cb.bot, cb.message.chat.id, cb.from_user)


@dp.callback_query(F.data == "ban_check")
async def on_ban_check(cb):
    _navigate(cb.from_user.id)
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
    _navigate(cb.from_user.id)
    user = cb.from_user
    session(user.id)["mid"] = cb.message.message_id
    await cb.answer()
    if await require_verified(cb.bot, cb.message.chat.id, user):
        await show(cb.bot, cb.message.chat.id, user.id, MENU_SQUARE, HELP_TEXT, back_rows())


@dp.callback_query(F.data == "ban_method")
async def on_ban_method(cb):
    _navigate(cb.from_user.id)
    await cb.answer("🔒 Ban Method is locked.", show_alert=True)


@dp.callback_query(F.data == "tiktok")
async def on_tiktok(cb):
    _navigate(cb.from_user.id)
    user = cb.from_user
    session(user.id)["mid"] = cb.message.message_id
    session(user.id)["ts_step"] = "link"
    await cb.answer()
    if not await require_verified(cb.bot, cb.message.chat.id, user):
        return
    s = session(user.id)
    await show(cb.bot, cb.message.chat.id, user.id, random.choice(SQUARE_BACKGROUNDS),
               tiktok_prompt_caption(_user_name(user), s["sid"]), back_rows())


@dp.callback_query(F.data == "channel_react")
async def on_channel_react(cb):
    await cb.answer("📢 Channel React is coming soon.", show_alert=True)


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


def _owner_is_writing(message):
    return bool(message.from_user) and message.from_user.id in BROADCAST_WAIT


@dp.message(Command("broadcast"))
async def on_broadcast_command(message: Message):
    if message.from_user.id != OWNER_ID:
        return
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
    BROADCAST_PENDING.pop(cb.from_user.id, None)
    await cb.answer("Broadcast cancelled.")


@dp.callback_query(F.data == "bc_send")
async def on_bc_send(cb):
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
    text = (message.text or "").strip()
    user = message.from_user
    s = session(user.id)
    ver = s.get("ver", 0)
    step = s.get("ts_step")
    if step and text.startswith(("?", "¿")):
        s["ts_step"] = None  # a ban number always starts a ban check
        step = None
    if step:
        if not await require_verified(message.bot, message.chat.id, user):
            return
        try:
            await message.delete()
        except TelegramAPIError:
            pass
        if step == "link":
            found = TIKTOK_RE.search(text)
            if not found:
                await message.answer("Send the TikTok video link, or tap Back to Menu.")
                return
            s["ts_link"] = found.group(0)
            s["ts_step"] = "user"
            await show(message.bot, message.chat.id, user.id, random.choice(SQUARE_BACKGROUNDS),
                       f"<b>◈ SHADOW BAN CHECK ◈</b>\n<b>Send the username.</b>\n<i>{html.escape(BRAND_LINE)}</i>",
                       back_rows())
            return
        if step == "user":
            handle = text.lstrip("@")
            if not re.fullmatch(r"[A-Za-z0-9._]{2,24}", handle):
                return
            s["ts_step"] = None
            await show(message.bot, message.chat.id, user.id, random.choice(SQUARE_BACKGROUNDS),
                       f"<b>◈ CHECKING ◈</b>\n<i>Please wait...</i>\n<i>{html.escape(BRAND_LINE)}</i>", [])
            try:
                info = await check_tiktok(s.get("ts_link", ""), handle)
            except CheckError as exc:
                if s.get("ver", 0) == ver:
                    await show(message.bot, message.chat.id, user.id, MENU_SQUARE,
                               f"<b>⚠ {html.escape(str(exc))}</b>\n<i>{html.escape(BRAND_LINE)}</i>", back_rows())
                return
            except Exception:
                log.exception("TikTok check failed")
                if s.get("ver", 0) == ver:
                    await show(message.bot, message.chat.id, user.id, MENU_SQUARE,
                               f"<b>⚠ Something went wrong. Try again.</b>\n<i>{html.escape(BRAND_LINE)}</i>", back_rows())
                return
            if s.get("ver", 0) == ver:
                await show(message.bot, message.chat.id, user.id, random.choice(SQUARE_BACKGROUNDS),
                           tiktok_caption(info), tiktok_rows())
            return
    if not text.lstrip().startswith(("?", "¿")):
        return  # ordinary chat: ignore
    user = message.from_user
    number = parse_number(text)
    try:
        await message.delete()
    except TelegramAPIError:
        pass
    if not await require_verified(message.bot, message.chat.id, user):
        return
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
    except Exception:
        log.exception("Ban check failed")
        if s.get("ver", 0) == ver:
            await show(message.bot, message.chat.id, user.id, MENU_SQUARE,
                       f"<b>⚠ Something went wrong. Try again.</b>\n<i>{html.escape(BRAND_LINE)}</i>", back_rows())
        return

    if s.get("ver", 0) != ver:
        return  # the user has moved on; do not overwrite their screen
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


async def keepalive_loop(url, interval=300):
    """Ping our own /health so Render's free plan does not put the service to sleep."""
    async with httpx.AsyncClient(timeout=20) as client:
        while True:
            await asyncio.sleep(interval)
            try:
                resp = await client.get(url.rstrip("/") + "/health")
                log.info("Keep-alive -> %s", resp.status_code)
            except Exception as exc:
                log.warning("Keep-alive failed: %s", exc)


async def main():
    if not BOT_TOKEN:
        raise SystemExit("BOT_TOKEN is not set. Add it in Render environment variables.")
    if not BANCHECK_API_KEY:
        log.warning("BANCHECK_API_KEY is not set. Ban checks will show a setup message.")
    if OWNER_ID:
        log.info("Owner ID set: %s", OWNER_ID)
    else:
        log.warning("OWNER_ID is not set or has no digits: owner features are off.")
    prepare_assets()
    await db_init()
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    await health_server()
    if RENDER_EXTERNAL_URL:
        asyncio.create_task(keepalive_loop(RENDER_EXTERNAL_URL))
    await bot.delete_webhook(drop_pending_updates=True)
    log.info("%s is running. %s", BOT_NAME, BRAND_LINE)
    while True:
        try:
            await dp.start_polling(bot, handle_as_tasks=True)
            break
        except Exception:
            log.exception("Polling stopped with an error. Restarting in 5 seconds.")
            await asyncio.sleep(5)


if __name__ == "__main__":
    asyncio.run(main())
