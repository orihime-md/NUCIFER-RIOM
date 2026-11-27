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
from datetime import datetime, timezone
from functools import lru_cache
from urllib.parse import quote

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("nucifer")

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
RAPIDAPI_KEY = _env("RAPIDAPI_KEY")
RAPIDAPI_HOST = _env("RAPIDAPI_HOST", "tiktok-shadow-ban-checker.p.rapidapi.com")
TIKTOK_CHECK_PATH = _env("TIKTOK_CHECK_PATH", "/api/tiktok/check")  # confirm in the RapidAPI Endpoints tab
TIKTOK_URL_PARAM = _env("TIKTOK_URL_PARAM", "url")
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


def parse_ban_answer(body):
    if not isinstance(body, dict) or not isinstance(body.get("banned"), bool):
        raise CheckError("The checker returned an unexpected answer. Try again.")
    flat = _flat(body, {})
    return {
        "banned": body["banned"],
        "ban_type": _pick(flat, ["bantype", "bankind", "category", "type"]) or "Not provided",
        "reason": (_pick(flat, ["reason", "banreason"]) or "Not provided")[:80],
        "banned_at": _pick(flat, ["bannedat", "bandate", "bannedon", "date"]) or "Not provided",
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
    y = _label_value(draw, x, y, "BANNED AT", info["banned_at"], (230, 230, 230))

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


def join_caption(name, sid):
    rows = [("NAME", name), ("TIME", utc_now()), ("SESSION", sid)]
    return (
        f"<b>◈ {html.escape(BOT_NAME)} ◈</b>\n"
        f"<pre>{html.escape(kv_table(rows))}</pre>\n"
        f"{features_text()}\n\n"
        "<b>Join both channels, then tap Verify.</b>\n"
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
        ("TYPE", info["ban_type"]),
        ("BANNED AT", info["banned_at"]),
    ]
    status = "🔴 <b>BANNED</b>" if info["banned"] else "🟢 <b>ACTIVE</b>"
    return (
        f"<b>◈ BAN CHECK RESULT ◈</b>\n"
        f"<pre>{html.escape(kv_table(rows, separators=False, width=24))}</pre>\n"
        f"{status}\n"
        f"<b>Reason:</b> {html.escape(info['reason'][:60])}\n"
        f"<i>{html.escape(BRAND_LINE)}</i>"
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
        f"Banned at: {info['banned_at']}\n"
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
from aiogram.filters import CommandStart
from aiogram.types import (
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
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
    async with httpx.AsyncClient(timeout=45) as client:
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


async def show(bot, chat_id, uid, image, caption, rows):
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


async def joined_all(bot, uid):
    """True if the user is in every configured channel. A channel the bot cannot check counts as not joined."""
    for channel in (CHANNEL_1_ID, CHANNEL_2_ID):
        if not channel:
            continue
        try:
            member = await bot.get_chat_member(channel, uid)
        except TelegramAPIError as exc:
            log.warning("Membership check failed for %s: %s", channel, exc)
            return False
        status = str(getattr(member.status, "value", member.status)).lower()
        if status in ("left", "kicked", "banned"):
            return False
        if status == "restricted" and not getattr(member, "is_member", False):
            return False
    return True


def _user_name(user):
    return (user.full_name or "User")[:30]


async def show_join(bot, chat_id, user):
    s = session(user.id)
    s["verified"] = False
    await show(bot, chat_id, user.id, INTRO_SQUARE,
               join_caption(_user_name(user), s["sid"]), join_rows())


async def show_menu(bot, chat_id, user):
    s = session(user.id)
    await show(bot, chat_id, user.id, MENU_SQUARE, menu_caption(_user_name(user), s["sid"]), menu_rows())


def join_rows():
    return [
        [Btn("✅ Join Channel 1", url=CHANNEL_1_URL, style="success"),
         Btn("✅ Join Channel 2", url=CHANNEL_2_URL, style="success")],
        [Btn("✅ Verify", data="verify", style="success")],
    ]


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


async def check_number(number):
    if not BANCHECK_API_KEY:
        raise CheckError("The ban checker is not configured yet. The admin needs to add BANCHECK_API_KEY.")
    try:
        async with httpx.AsyncClient(timeout=25) as client:
            resp = await client.post(
                f"{BANCHECK_BASE}/api/v2/check",
                headers={
                    "Authorization": f"Bearer {BANCHECK_API_KEY}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                json={"number": f"+{number}"},
            )
    except httpx.HTTPError as exc:
        log.warning("Ban checker request failed: %s", exc)
        raise CheckError("The checker is not responding. Try again in a moment.")
    try:
        body = resp.json()
    except ValueError:
        body = None
    if not resp.is_success:
        log.warning("Ban checker HTTP %s: %s", resp.status_code, str(body)[:300])
        raise CheckError("The checker is unavailable right now. Try again later.")
    return parse_ban_answer(body)


async def check_tiktok(url):
    if not RAPIDAPI_KEY:
        raise CheckError("The TikTok checker is not configured yet. The admin needs to add RAPIDAPI_KEY.")
    try:
        async with httpx.AsyncClient(timeout=30) as client:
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
        log.warning("TikTok checker request failed: %s", exc)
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
    s = session(user.id)
    if s["verified"] or await joined_all(bot, user.id):
        s["verified"] = True
        return True
    await show_join(bot, chat_id, user)
    return False


dp = Dispatcher()
MENU_SQUARE = None
INTRO_SQUARE = None
SQUARE_BACKGROUNDS = []


@dp.message(CommandStart())
async def on_start(message):
    session(message.from_user.id)["mid"] = None  # fresh screen on /start
    if await joined_all(message.bot, message.from_user.id):
        session(message.from_user.id)["verified"] = True
        await show_menu(message.bot, message.chat.id, message.from_user)
    else:
        await show_join(message.bot, message.chat.id, message.from_user)


@dp.callback_query(F.data == "verify")
async def on_verify(cb):
    user = cb.from_user
    session(user.id)["mid"] = cb.message.message_id
    if await joined_all(cb.bot, user.id):
        session(user.id)["verified"] = True
        await cb.answer("Verified ✅")
        await show_menu(cb.bot, cb.message.chat.id, user)
    else:
        await cb.answer("Join both channels first.", show_alert=True)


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
    await cb.bot.send_photo(
        cb.message.chat.id,
        FSInputFile(card_path),
        caption=(
            "<b>Save this image, then forward it in WhatsApp.</b>\n"
            "<i>Telegram cannot attach files to WhatsApp directly.</i>\n"
            f"<i>{html.escape(BRAND_LINE)}</i>"
        ),
        reply_markup=kb,
    )
    try:
        os.remove(card_path)
    except OSError:
        pass


async def handle_tiktok(message, url):
    user = message.from_user
    try:
        await message.delete()
    except TelegramAPIError:
        pass
    if not await require_verified(message.bot, message.chat.id, user):
        return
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
    prepare_assets()
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    await health_server()
    if RENDER_EXTERNAL_URL:
        asyncio.create_task(keepalive_loop(RENDER_EXTERNAL_URL))
    await bot.delete_webhook(drop_pending_updates=True)
    log.info("%s is running. %s", BOT_NAME, BRAND_LINE)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
