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
from datetime import datetime, timezone, timedelta
from functools import lru_cache
from urllib.parse import quote

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("nucifer")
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
    "Find WA Group",
    "Ban Method info",
    "Help and Connect",
]
CAPTION_LIMIT = 500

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
BG_DIR = BASE
MENU_IMAGE = os.path.join(BASE, "menu.jpg")
INTRO_IMAGE = os.path.join(BASE, "intro.jpg")
SECOND_IMAGE = os.path.join(BASE, "second_image.jpg")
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

_raw_owner = _env("OWNER_ID")
_raw_owner_clean = _raw_owner.lstrip("@").strip()
if _raw_owner_clean.isdigit():
    OWNER_ID = int(_raw_owner_clean)
    OWNER_USERNAME = _env("OWNER_USERNAME").lstrip("@").lower()
else:
    OWNER_ID = 0
    OWNER_USERNAME = (_env("OWNER_USERNAME") or _raw_owner_clean).lstrip("@").lower()

DATABASE_URL = _env("DATABASE_URL")
MEMBER_CACHE_SECONDS = 60
RAPIDAPI_KEY = _env("RAPIDAPI_KEY")
RAPIDAPI_HOST = _env("RAPIDAPI_HOST", "tiktok-download5.p.rapidapi.com")
TS_VIDEO_PATH = _env("TS_VIDEO_PATH", "/getVideo")
TS_USER_PATH = _env("TS_USER_PATH", "/userPublishVideo")
TS_SAMPLE_COUNT = 15
SHADOW_VIEW_THRESHOLD = int(_env("SHADOW_VIEW_THRESHOLD", "200") or 200)
TIKTOK_URL_PARAM = _env("TIKTOK_URL_PARAM", "url")
CHANNELS = [
    {"chat": chat, "url": url, "label": f"Join {chat.lstrip('@')}"}
    for chat, url in ((CHANNEL_1_ID, CHANNEL_1_URL), (CHANNEL_2_ID, CHANNEL_2_URL)) if chat
]
APPEAL_PATH = "/api/v2/appeal-status"
APPEAL_PARAM_CANDIDATES = [p for p in dict.fromkeys(
    [_env("APPEAL_PARAM"), "phone_number", "phone", "number"]) if p]
TIKTOK_RE = re.compile(r"https?://[^\s]*tiktok\.com/[^\s]+", re.I)
PORT = int(_env("PORT", "10000"))
RENDER_EXTERNAL_URL = _env("RENDER_EXTERNAL_URL")
SIZE = 1024
PANEL_W = 420
IMG_W = SIZE - PANEL_W
RICH_UNAVAILABLE = [False]
HTTP_CLIENT = None

# --- WA Group Finder config ---
WA_AI_API_KEY = _env("WA_AI_API_KEY")
WA_AI_BASE = _env("WA_AI_BASE", "https://api.openai.com/v1").rstrip("/")
WA_AI_MODEL = _env("WA_AI_MODEL", "gpt-4o-mini")
WA_VISION_MODEL = _env("WA_VISION_MODEL", WA_AI_MODEL)
WA_AI_ENABLED = bool(WA_AI_API_KEY)
WA_MAX_EXEC = int(_env("WA_MAX_EXEC", "1000") or 1000)
WA_MAX_RESULTS = int(_env("WA_MAX_RESULTS", "50") or 50)
WA_CONCURRENCY = int(_env("WA_CONCURRENCY", "1") or 1)          # lowered default
WA_SEED_LINKS = [x.strip() for x in _env("WA_SEED_LINKS").split(",") if x.strip()]
WA_GEN_ALPHABET_OVERRIDE = _env("WA_GEN_ALPHABET")
WA_INVALID_TTL_DAYS = int(_env("WA_INVALID_TTL_DAYS", "2") or 2)

# --- TraceFind API config ---
TRACEFIND_TOKEN = _env("TRACEFIND_TOKEN")
TRACEFIND_BASE = _env("TRACEFIND_BASE", "https://api3.tracefind.info/api/v1").rstrip("/")
TRACEFIND_MIN_INTERVAL = float(_env("TRACEFIND_MIN_INTERVAL", "3.0") or 3.0)   # raised default
TRACEFIND_MAX_SOFT_ERRORS = int(_env("TRACEFIND_MAX_SOFT_ERRORS", "15") or 15)

WA_SAMPLE_LINKS = [
    "https://chat.whatsapp.com/GEVnn2pcLsbKuHIYTDTy4E?s=cl&p=a&iam=2",
    "https://chat.whatsapp.com/LuHNuhJBMNhK9hcVYFiRzE?s=cl&p=a&iam=2",
    "https://chat.whatsapp.com/E5mYMpzoqgg5QJMbHhKzMj?s=cl&p=a&iam=2",
    "https://chat.whatsapp.com/IYDkKUNtLakLpXEhQ5o9r3?s=cl&p=a&iam=2",
    "https://chat.whatsapp.com/JKekn9iDtKKE1bgzTFmwzK?s=cl&p=a&iam=2",
    "https://chat.whatsapp.com/HjrVqKkHrcX7ZBegz8Txtb?s=cl&p=a&iam=2",
    "https://chat.whatsapp.com/FJjlOi8gBeEJLc9l88p4rG?s=sw&p=a&iam=2",
    "https://chat.whatsapp.com/BMmwiOUXQ2475hUCYQIAk4?s=cl&p=a&iam=2",
    "https://chat.whatsapp.com/DZm0Jp64n3mLgHMwyDkEdV?s=cl&p=a&iam=2",
    "https://chat.whatsapp.com/LKq8Z1d8suN0OZcSRdMUDl?s=cl&p=a&iam=2",
    "https://chat.whatsapp.com/E8YO3OY1k2JGguHzvuPoNg?s=cl&p=a&iam=2",
    "https://chat.whatsapp.com/K8Wl52x08qLENA5FMhmxcr",
    "https://chat.whatsapp.com/LdJ89OXu4xL7ZUsm0gXrHC?s=cl&p=a&iam=2",
]

WA_LINK_RE = re.compile(r"https?://chat\.whatsapp\.com/([A-Za-z0-9]{15,30})")
_WA_CODE_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"


def is_owner(user):
    if not user:
        return False
    if OWNER_ID and user.id == OWNER_ID:
        return True
    if OWNER_USERNAME:
        uname = (user.username or "").lower()
        if uname and uname == OWNER_USERNAME:
            return True
    return False


# ======================================================================
# PURE HELPERS (parsing, tables, images)
# ======================================================================


class CheckError(Exception):
    """A message that is safe to show the user."""


class TraceFindError(Exception):
    """TraceFind API failure; fatal=True aborts the whole search."""

    def __init__(self, message, fatal=False):
        super().__init__(message)
        self.fatal = fatal


NUMBER_RE = re.compile(r"^\s*[?¿]\s*\+?(\d[\d\s\-]{5,22}\d)\s*$")


def parse_number(text):
    match = NUMBER_RE.match(text or "")
    if not match:
        return None
    digits = re.sub(r"\D", "", match.group(1))
    return digits if 8 <= len(digits) <= 15 else None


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
    if not isinstance(body, dict) or not isinstance(body.get("banned"), bool):
        raise CheckError("The checker returned an unexpected answer. Try again.")
    flat = _flat(body, {})
    appeal = flat.get("inappbanappeal")
    return {
        "banned": body["banned"],
        "ban_type": map_ban_type(_pick(flat, ["bantype"]), flat.get("isperma")),
        "reason": _pick(flat, ["violationlabel", "reason", "violationreason"]),
        "appeal": appeal is True,
    }


def _to_int(value):
    try:
        return int(float(str(value).replace(",", "")))
    except (TypeError, ValueError):
        return None


def _parse_post_time(raw):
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
    if target["posted"] is None or target["views"] is None:
        return None, 0
    if (datetime.now(timezone.utc) - target["posted"]).total_seconds() < 48 * 3600:
        return None, 0
    before = sorted((o for o in others if o["posted"] and o["posted"] < target["posted"]),
                    key=lambda o: o["posted"])[-7:]
    after = sorted((o for o in others if o["posted"] and o["posted"] > target["posted"]),
                   key=lambda o: o["posted"])[:7]
    neighbours = [o for o in before + after if o["views"] is not None]
    if len(neighbours) < 4:
        return None, len(neighbours)
    views_mid = statistics.median(o["views"] for o in neighbours)
    if views_mid < 100:
        return None, len(neighbours)
    likes_mid = statistics.median(o["likes"] or 0 for o in neighbours)
    rates = [((o["likes"] or 0) + (o["comments"] or 0) + (o["shares"] or 0)) / o["views"]
             for o in neighbours if o["views"] > 0]
    rate_mid = statistics.median(rates) if rates else None

    views = target["views"]
    likes = target["likes"] or 0
    rate = ((likes + (target["comments"] or 0) + (target["shares"] or 0)) / views) if views > 0 else None
    if views >= 0.5 * views_mid:
        return False, len(neighbours)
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
        "appeal": ban_type == "Temporary ban",
        "ban_time": format_ban_time(body.get("ban_time")) if banned else "-",
    }


def kv_table(rows, separators=True, width=30):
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
    return ImageFont.load_default(size=size)


def make_square(src, out_path):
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
# WA GROUP FINDER (TraceFind-backed)
# ======================================================================

def wa_extract_code(url):
    m = WA_LINK_RE.search(url or "")
    return m.group(1) if m else None


def wa_normalize(url):
    code = wa_extract_code(url)
    return f"https://chat.whatsapp.com/{code}" if code else None


def wa_profile_from_samples():
    codes = [wa_extract_code(u) for u in WA_SAMPLE_LINKS + WA_SEED_LINKS]
    codes = [c for c in codes if c]
    if not codes:
        return {"lengths": {22: 1}, "alphabet": _WA_CODE_CHARS}
    from collections import Counter
    lengths = Counter(len(c) for c in codes)
    alpha = "".join(ch for ch in WA_GEN_ALPHABET_OVERRIDE if ch in _WA_CODE_CHARS) \
        if WA_GEN_ALPHABET_OVERRIDE else _WA_CODE_CHARS
    return {"lengths": dict(lengths), "alphabet": alpha}


_WA_PROFILE = None


def wa_generate_codes(n, excluded=None):
    global _WA_PROFILE
    if _WA_PROFILE is None:
        _WA_PROFILE = wa_profile_from_samples()
    alpha = _WA_PROFILE["alphabet"]
    lengths = _WA_PROFILE["lengths"]
    lens, weights = zip(*lengths.items()) if lengths else ((22,), (1,))
    excluded = excluded or set()
    seen, out = set(), []
    attempts = 0
    while len(out) < n and attempts < n * 20:
        attempts += 1
        L = random.choices(lens, weights=weights)[0]
        code = "".join(secrets.choice(alpha) for _ in range(L))
        if code not in seen and code not in excluded:
            seen.add(code)
            out.append(code)
    return out


# ---------- Invalid-link persistence (Postgres or memory) ----------
_DB_INVALID = None
_MEM_INVALID = {}


async def invalid_store_init():
    global _DB_INVALID
    if not DATABASE_URL:
        return
    import asyncpg
    _DB_INVALID = await asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=2)
    await _DB_INVALID.execute(
        "CREATE TABLE IF NOT EXISTS nucifer_invalid_links ("
        "code TEXT PRIMARY KEY, created_at TIMESTAMPTZ DEFAULT now())")


async def invalid_store_get():
    cutoff = datetime.now(timezone.utc) - timedelta(days=WA_INVALID_TTL_DAYS)
    if _DB_INVALID is not None:
        try:
            rows = await _DB_INVALID.fetch(
                "SELECT code FROM nucifer_invalid_links WHERE created_at > $1", cutoff)
            return {r["code"] for r in rows}
        except Exception as exc:
            log.warning("Invalid store read failed: %s", exc)
    return {code for code, ts in _MEM_INVALID.items() if ts > cutoff}


async def invalid_store_add(code):
    now = datetime.now(timezone.utc)
    if _DB_INVALID is not None:
        try:
            await _DB_INVALID.execute(
                "INSERT INTO nucifer_invalid_links (code) VALUES ($1) "
                "ON CONFLICT (code) DO UPDATE SET created_at = now()", code)
            return
        except Exception as exc:
            log.warning("Invalid store write failed: %s", exc)
    _MEM_INVALID[code] = now


async def invalid_store_cleanup():
    cutoff = datetime.now(timezone.utc) - timedelta(days=WA_INVALID_TTL_DAYS)
    if _DB_INVALID is not None:
        try:
            await _DB_INVALID.execute(
                "DELETE FROM nucifer_invalid_links WHERE created_at < $1", cutoff)
        except Exception as exc:
            log.warning("Invalid store cleanup failed: %s", exc)
    else:
        old = [c for c, ts in _MEM_INVALID.items() if ts < cutoff]
        for c in old:
            _MEM_INVALID.pop(c, None)
    log.info("Invalid-link cleanup removed entries older than %s days", WA_INVALID_TTL_DAYS)


async def invalid_store_clear():
    if _DB_INVALID is not None:
        try:
            await _DB_INVALID.execute("DELETE FROM nucifer_invalid_links")
        except Exception as exc:
            log.warning("Invalid store clear (DB) failed: %s", exc)
    _MEM_INVALID.clear()
    log.info("Invalid-link store cleared (DB + memory)")


# ---------- TraceFind API inspection ----------
_TRACEFIND_LOCK = asyncio.Lock()
_TRACEFIND_LAST = 0.0


async def _tracefind_rate_limit():
    global _TRACEFIND_LAST
    async with _TRACEFIND_LOCK:
        now = time.monotonic()
        wait = TRACEFIND_MIN_INTERVAL - (now - _TRACEFIND_LAST)
        if wait > 0:
            await asyncio.sleep(wait)
        _TRACEFIND_LAST = time.monotonic()


def _as_dict(value):
    """TraceFind sometimes returns lists of dicts. Normalize to a single dict."""
    if isinstance(value, dict):
        return value
    if isinstance(value, list):
        merged = {}
        for item in value:
            if isinstance(item, dict):
                for k, v in item.items():
                    merged.setdefault(k, v)
        return merged
    return {}


async def wa_inspect_link(bot, url):
    """Inspect a WhatsApp invite link via TraceFind API.
    Returns dict for valid, None for definitely invalid,
    raises TraceFindError for API/network errors."""
    if not TRACEFIND_TOKEN:
        raise TraceFindError("TRACEFIND_TOKEN is not configured", fatal=True)

    await _tracefind_rate_limit()
    try:
        async with contextlib.nullcontext(_shared_client()) as client:
            resp = await client.post(
                f"{TRACEFIND_BASE}/tools/whatsapp/invite",
                headers={
                    "Authorization": f"Bearer {TRACEFIND_TOKEN}",
                    "Content-Type": "application/json",
                },
                json={"value": url},
                timeout=90,
            )
    except httpx.TimeoutException:
        raise TraceFindError("TraceFind request timed out")
    except httpx.HTTPError as exc:
        raise TraceFindError(f"TraceFind network error: {exc}")

    # 401/402/403 = auth/credit = fatal
    if resp.status_code in (401, 402, 403):
        raise TraceFindError(
            f"TraceFind auth/credit error HTTP {resp.status_code}: {resp.text[:150]}",
            fatal=True,
        )

    # 502 with "429" detail = WhatsApp rate-limited TraceFind. Retry once after a pause.
    text_lower = resp.text.lower()
    if resp.status_code == 502 and "429" in text_lower:
        log.warning("TraceFind 502/429 for %s — retrying once after 10s", url)
        await asyncio.sleep(10)
        try:
            async with contextlib.nullcontext(_shared_client()) as client:
                resp = await client.post(
                    f"{TRACEFIND_BASE}/tools/whatsapp/invite",
                    headers={
                        "Authorization": f"Bearer {TRACEFIND_TOKEN}",
                        "Content-Type": "application/json",
                    },
                    json={"value": url},
                    timeout=90,
                )
        except (httpx.TimeoutException, httpx.HTTPError) as exc:
            raise TraceFindError(f"TraceFind retry network error: {exc}")
        if not resp.is_success:
            raise TraceFindError(f"TraceFind HTTP {resp.status_code} after retry: {resp.text[:150]}")

    if resp.status_code == 429:
        raise TraceFindError("TraceFind rate limit hit (HTTP 429)")
    if not resp.is_success:
        raise TraceFindError(f"TraceFind HTTP {resp.status_code}: {resp.text[:150]}")

    try:
        body = resp.json()
    except ValueError:
        raise TraceFindError("TraceFind returned invalid JSON")

    if not isinstance(body, dict) or "found" not in body:
        raise TraceFindError("TraceFind returned unexpected response shape")

    if body.get("found") is not True:
        log.info("TraceFind: %s -> not found (invalid link)", url)
        return None

    profile = _as_dict(body.get("profile"))
    fields = _as_dict(body.get("fields"))
    stats = _as_dict(body.get("stats"))
    notes = body.get("notes")

    name = (
        profile.get("name")
        or profile.get("title")
        or profile.get("subject")
        or fields.get("name")
        or fields.get("group_name")
        or fields.get("subject")
        or fields.get("title")
        or ""
    )
    description = (
        profile.get("description")
        or profile.get("desc")
        or fields.get("description")
        or fields.get("desc")
        or ""
    )
    if not description and notes:
        if isinstance(notes, list):
            description = " ".join(str(n) for n in notes if n)
        else:
            description = str(notes)

    members = None
    for source in (stats, fields, profile):
        if not isinstance(source, dict):
            continue
        for key in ("members", "member_count", "participants",
                    "participant_count", "size"):
            val = source.get(key)
            if val is not None:
                try:
                    members = int(val)
                except (TypeError, ValueError):
                    pass
                if members is not None:
                    break
        if members is not None:
            break

    log.info("TraceFind: %s -> found=True name=%r members=%s", url, name[:60], members)
    return {
        "name": str(name).strip(),
        "description": str(description).strip(),
        "members": members,
    }


async def wa_ai_chat(messages, model=None, max_tokens=400, temperature=0.2):
    if not WA_AI_ENABLED:
        return None
    try:
        async with contextlib.nullcontext(_shared_client()) as client:
            resp = await client.post(
                f"{WA_AI_BASE}/chat/completions",
                headers={"Authorization": f"Bearer {WA_AI_API_KEY}",
                         "Content-Type": "application/json"},
                json={"model": model or WA_AI_MODEL, "messages": messages,
                      "max_tokens": max_tokens, "temperature": temperature},
            )
        if not resp.is_success:
            return None
        return resp.json()["choices"][0]["message"]["content"]
    except Exception as exc:
        log.warning("WA AI call failed: %s", exc)
        return None


def wa_keyword_theme(user_text):
    words = re.findall(r"[a-zA-Z0-9]+", user_text.lower())
    stop = {"a", "an", "the", "of", "for", "and", "or", "to", "in", "on", "group", "groups",
            "i", "am", "looking", "find", "me", "want", "need", "some", "with", "about",
            "is", "are", "that", "this", "chat", "join", "please", "pls"}
    return [w for w in words if w not in stop and len(w) > 2]


async def wa_understand_theme(user_text):
    if WA_AI_ENABLED:
        content = await wa_ai_chat([
            {"role": "system", "content":
                "You interpret a user's request for a WhatsApp group theme. "
                "Reply with a JSON object only: "
                '{"theme_label":"short label","keywords":["k1","k2","k3"],"strict":true|false}. '
                "keywords are lowercase, 3-8 items, include synonyms. strict=true means the user "
                "wants an exact theme match."},
            {"role": "user", "content": user_text},
        ])
        if content:
            try:
                m = re.search(r"\{.*\}", content, re.S)
                if m:
                    parsed = json.loads(m.group(0))
                    return {
                        "theme_label": str(parsed.get("theme_label", user_text))[:40],
                        "keywords": [str(k).lower() for k in parsed.get("keywords", [])][:10],
                        "strict": bool(parsed.get("strict", False)),
                    }
            except Exception as exc:
                log.warning("Theme parse failed: %s", exc)
    return {"theme_label": user_text.strip()[:40],
            "keywords": wa_keyword_theme(user_text), "strict": False}


def wa_match_theme(profile, theme, any_group=False):
    if any_group:
        return True, 0
    if not profile:
        return False, 0
    hay = " ".join([profile.get("name") or "", profile.get("description") or ""]).lower()
    kws = theme.get("keywords") or []
    if not kws:
        return False, 0
    hits = sum(1 for k in kws if k and k in hay)
    if theme.get("strict"):
        return hits >= max(1, len(kws) // 2), hits
    return hits >= 1, hits


async def wa_ai_match_theme(profile, theme):
    if not WA_AI_ENABLED or not profile:
        return None
    content = await wa_ai_chat([
        {"role": "system", "content":
            "You decide if a WhatsApp group matches a requested theme. "
            "Reply with exactly YES or NO, then a 5-word reason on the next line."},
        {"role": "user", "content":
            f"Theme: {theme['theme_label']} | keywords: {', '.join(theme['keywords'])}\n"
            f"Group name: {profile.get('name', '')}\n"
            f"Description: {profile.get('description', '')}"},
    ])
    if not content:
        return None
    return content.strip().upper().startswith("YES")


async def wa_ai_image_analyze(image_bytes, prompt):
    if not WA_AI_ENABLED or not image_bytes:
        return None
    try:
        import base64
        b64 = base64.b64encode(image_bytes).decode()
        async with contextlib.nullcontext(_shared_client()) as client:
            resp = await client.post(
                f"{WA_AI_BASE}/chat/completions",
                headers={"Authorization": f"Bearer {WA_AI_API_KEY}",
                         "Content-Type": "application/json"},
                json={
                    "model": WA_VISION_MODEL,
                    "messages": [{"role": "user", "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url",
                         "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                    ]}],
                    "max_tokens": 200,
                },
            )
        if not resp.is_success:
            return None
        return resp.json()["choices"][0]["message"]["content"]
    except Exception as exc:
        log.warning("WA image analyze failed: %s", exc)
        return None


async def wa_run_search(bot, chat_id, theme_text, n_exec, any_group=False, progress_cb=None):
    theme = await wa_understand_theme(theme_text)
    n_exec = max(1, min(n_exec, WA_MAX_EXEC))
    hits = []
    seen_codes = set()
    sem = asyncio.Semaphore(WA_CONCURRENCY)
    invalid_codes = await invalid_store_get()
    if invalid_codes:
        log.info("Loaded %s invalid codes from store", len(invalid_codes))

    fatal_error = None
    soft_errors = 0
    done_count = 0
    progress_lock = asyncio.Lock()

    async def probe(code):
        nonlocal soft_errors, done_count, fatal_error
        if fatal_error:
            return
        async with sem:
            if fatal_error:
                return
            url = f"https://chat.whatsapp.com/{code}"
            try:
                profile = await wa_inspect_link(bot, url)
            except TraceFindError as exc:
                log.warning("TraceFind inspect error for %s: %s", code, exc)
                if exc.fatal:
                    fatal_error = exc
                    return
                soft_errors += 1
                if soft_errors >= TRACEFIND_MAX_SOFT_ERRORS:
                    fatal_error = TraceFindError(
                        f"Too many TraceFind errors ({soft_errors}), aborting search", fatal=True)
                    return
                return
            except Exception as exc:
                log.warning("Probe %s crashed: %s", code, exc)
                return

            if fatal_error:
                return

            if profile is None:
                await invalid_store_add(code)
            else:
                if WA_AI_ENABLED and not any_group:
                    ai_hit = await wa_ai_match_theme(profile, theme)
                    if ai_hit is None:
                        is_match, score = wa_match_theme(profile, theme)
                    else:
                        is_match, score = ai_hit, (1 if ai_hit else 0)
                else:
                    is_match, score = wa_match_theme(profile, theme, any_group)
                if is_match:
                    hits.append({
                        "code": code, "url": url,
                        "name": profile.get("name") or "(no name)",
                        "members": profile.get("members"),
                        "description": profile.get("description", ""),
                        "score": score,
                    })

            done_count += 1
            if progress_cb and done_count % 20 == 0:
                async with progress_lock:
                    try:
                        await progress_cb(done_count, n_exec, len(hits))
                    except Exception as exc:
                        log.warning("Progress update failed: %s", exc)

    seed_codes = [wa_extract_code(u) for u in (WA_SEED_LINKS + WA_SAMPLE_LINKS)
                  if wa_extract_code(u) and wa_extract_code(u) not in invalid_codes]
    seed_codes = list(dict.fromkeys(seed_codes))[:n_exec]
    for c in seed_codes:
        seen_codes.add(c)

    remaining = n_exec - len(seen_codes)
    gen_codes = []
    if remaining > 0:
        gen_codes = wa_generate_codes(remaining, excluded=invalid_codes | seen_codes)
        seen_codes.update(gen_codes)

    candidates = seed_codes + gen_codes
    if not candidates:
        return [], None

    # Serial batches: concurrency 1 means one probe at a time, protected by rate limiter.
    batch_size = max(1, WA_CONCURRENCY)
    for i in range(0, len(candidates), batch_size):
        if fatal_error:
            break
        batch = candidates[i:i + batch_size]
        try:
            await asyncio.gather(*(probe(c) for c in batch))
        except Exception as exc:
            log.warning("Batch probe failed: %s", exc)
        await asyncio.sleep(0.5)

    await invalid_store_cleanup()
    if fatal_error:
        raise CheckError(str(fatal_error))
    return hits[:WA_MAX_RESULTS], None


# ======================================================================
# AIOGRAM SECTION (bot, handlers, Telegram calls)
# ======================================================================

from dataclasses import dataclass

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
    style: str = "primary"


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
MEMORY_USERS = set()
_SEEN_USERS = set()
_DB = None
BROADCAST_WAIT = set()
BROADCAST_PENDING = {}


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
        "wa_step": None,
        "wa_theme_text": None,
        "wa_any_group": False,
        "wa_running": False,
        "wa_task": None,
        "wa_image": None,
    })


_USER_LOCKS = {}


def _user_lock(uid):
    return _USER_LOCKS.setdefault(uid, asyncio.Lock())


def _navigate(uid):
    s = session(uid)
    s["ver"] = s.get("ver", 0) + 1
    s["ts_step"] = None
    s["wa_step"] = None


async def show(bot, chat_id, uid, image, caption, rows):
    async with _user_lock(uid):
        await _show_unlocked(bot, chat_id, uid, image, caption, rows)


async def _show_unlocked(bot, chat_id, uid, image, caption, rows):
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


_MEMBER_OK_UNTIL = {}


async def _one_channel(bot, ch, uid):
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
    results = await asyncio.gather(*(_one_channel(bot, ch, uid) for ch in CHANNELS))
    if any(r is None for r in results):
        return None
    return [r for r in results if r]


async def is_member(bot, uid, fresh=False):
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
    s = session(user.id)
    s["verified"] = False
    missing = await channel_status(bot, user.id)
    if missing is None:
        missing = CHANNELS
    await show(bot, chat_id, user.id, INTRO_SQUARE,
               join_caption(_user_name(user), s["sid"]), join_rows(missing))


async def show_intro(bot, chat_id, user):
    s = session(user.id)
    await show(bot, chat_id, user.id, INTRO_SQUARE,
               join_caption(_user_name(user), s["sid"], joined=True),
               [[Btn("📋 Open Menu", data="menu", style="success")]])


async def show_menu(bot, chat_id, user):
    s = session(user.id)
    await show(bot, chat_id, user.id, MENU_SQUARE,
               menu_caption(_user_name(user), s["sid"]), menu_rows())


def join_rows(missing):
    rows = []
    if missing:
        rows.append([Btn(f"✅ {ch['label']}", url=ch["url"], style="success") for ch in missing])
    rows.append([Btn("✅ Verify", data="verify", style="success")])
    return rows


def menu_rows():
    return [
        [Btn("🔎 Ban Check", data="ban_check", style="success"),
         Btn("🎵 Shadow Ban Check", data="tiktok", style="success")],
        [Btn("🟢 Find WA Group", data="wa_find", style="success")],
        [Btn("❓ Help", data="help"), Btn("🔗 Connect", url=CONTACT_URL)],
        [Btn("🔒 Ban Method", data="ban_method")],
        [Btn("🧾 Generate Receipt", url="https://t.me/ReceiptM_bot"),
         Btn("📢 Channel React", data="channel_react")],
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


def wa_rows():
    return [
        [Btn("🔎 Find Another WA Group", data="wa_find", style="success")],
        [Btn("⬅ Back to Menu", data="menu")],
    ]


def wa_theme_rows():
    return [
        [Btn("🌐 Any Group", data="wa_any", style="success")],
        [Btn("⬅ Back to Menu", data="menu")],
    ]


async def _checker_call(method, path, **kwargs):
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
    if not BANCHECK_API_KEY:
        raise CheckError("The ban checker is not configured yet. The admin needs to add BANCHECK_API_KEY.")
    ok, body = await _checker_call("POST", "/api/v2/check", json={"number": f"+{number}"})
    if not ok:
        log.warning("Ban checker check HTTP error: %s", str(body)[:300])
        raise CheckError("The checker is unavailable right now. Try again later.")
    return parse_ban_answer(body)


async def check_with_appeal_status(number):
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
    info["reason"] = info["reason"] or WHATSAPP_REASON_FALLBACK
    return info


async def _rapid_get(path, params, label):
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
        for _ in range(2):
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
    try:
        video_res = await _rapid_get(TS_VIDEO_PATH, {"url": video_url, "hd": "1"}, "video")
    except CheckError:
        raise
    await asyncio.sleep(1.5)
    try:
        others_body = await _rapid_get(TS_USER_PATH, {"unique_id": username, "count": str(TS_SAMPLE_COUNT), "cursor": "0"}, "user")
    except CheckError:
        others_body = None
    return parse_tiktok_answer(video_res, others_body)


async def require_verified(bot, chat_id, user):
    if user.id not in _SEEN_USERS:
        _SEEN_USERS.add(user.id)
        asyncio.create_task(remember_user(user.id))
    if is_owner(user):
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
    session(message.from_user.id)["mid"] = None
    if await require_verified(message.bot, message.chat.id, message.from_user):
        await show_menu(message.bot, message.chat.id, message.from_user)


@dp.callback_query(F.data == "verify")
async def on_verify(cb):
    _navigate(cb.from_user.id)
    user = cb.from_user
    session(user.id)["mid"] = cb.message.message_id
    if is_owner(user):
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


@dp.callback_query(F.data == "wa_find")
async def on_wa_find(cb):
    _navigate(cb.from_user.id)
    user = cb.from_user
    session(user.id)["mid"] = cb.message.message_id
    await cb.answer()
    if not await require_verified(cb.bot, cb.message.chat.id, user):
        return
    s = session(user.id)
    old = s.get("wa_task")
    if old and not old.done():
        old.cancel()
    s["wa_running"] = False
    s["wa_task"] = None
    s["wa_step"] = "theme"
    s["wa_theme_text"] = None
    s["wa_any_group"] = False
    await show(cb.bot, cb.message.chat.id, user.id, random.choice(SQUARE_BACKGROUNDS),
               f"<b>◈ FIND WA GROUP ◈</b>\n"
               f"<b>What is the theme of the group you're looking for?</b>\n"
               f"<i>e.g. 'tech group', 'anime fans', 'crypto signals'</i>\n"
               f"<i>{html.escape(BRAND_LINE)}</i>", wa_theme_rows())


@dp.callback_query(F.data == "wa_any")
async def on_wa_any(cb):
    _navigate(cb.from_user.id)
    user = cb.from_user
    session(user.id)["mid"] = cb.message.message_id
    await cb.answer()
    if not await require_verified(cb.bot, cb.message.chat.id, user):
        return
    s = session(user.id)
    s["wa_any_group"] = True
    s["wa_theme_text"] = "Any group"
    s["wa_step"] = "count"
    await show(cb.bot, cb.message.chat.id, user.id, random.choice(SQUARE_BACKGROUNDS),
               f"<b>◈ FIND WA GROUP ◈</b>\n"
               f"<b>Mode:</b> Any group\n"
               f"<b>How many executions?</b>\n"
               f"<i>Send a number between 1 and {WA_MAX_EXEC}.</i>\n"
               f"<i>{html.escape(BRAND_LINE)}</i>", back_rows())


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
    card_path = os.path.join(WORK, f"share-{secrets.token_hex(6)}.jpg")
    await asyncio.to_thread(make_result_card, SECOND_IMAGE, card_path, s["number"], s["info"])
    wa_link = "https://wa.me/?text=" + quote(share_summary(s["number"], s["info"]))
    kb = to_markup([[Btn("📲 Open WhatsApp", url=wa_link)]])
    await cb.bot.send_photo(cb.message.chat.id, FSInputFile(card_path), reply_markup=kb)
    try:
        os.remove(card_path)
    except OSError:
        pass


def _owner_is_writing(message):
    return bool(message.from_user) and is_owner(message.from_user) and message.from_user.id in BROADCAST_WAIT


@dp.message(Command("broadcast"))
async def on_broadcast_command(message: Message):
    if not is_owner(message.from_user):
        return
    BROADCAST_WAIT.add(message.from_user.id)
    await message.answer("Send the message to broadcast (text, photo, or video). Send /cancel to stop.")


@dp.message(Command("clear"))
async def on_clear_command(message: Message):
    if not is_owner(message.from_user):
        return
    await invalid_store_clear()
    await message.answer(
        "🧹 <b>Invalid-link store cleared.</b>\n"
        "All remembered invalid codes have been removed (memory + database if configured)."
    )


@dp.message(_owner_is_writing)
async def on_broadcast_content(message: Message):
    uid = message.from_user.id
    text = (message.text or "").strip()
    if text.lower() == "/cancel":
        BROADCAST_WAIT.discard(uid)
        await message.answer("Broadcast cancelled.")
        return
    if text.startswith("/"):
        return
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
            failed += 1
        await asyncio.sleep(0.05)
    await bot.send_message(
        owner_chat,
        f"📣 <b>Broadcast finished</b>\nUsers: <b>{len(user_ids)}</b>\nSent: <b>{sent}</b>\nFailed: <b>{failed}</b>",
    )


# ---- WA step handler ----
async def wa_handle_text(message):
    user = message.from_user
    s = session(user.id)
    step = s.get("wa_step")
    text = (message.text or "").strip()

    if step == "theme":
        if not text or len(text) < 2:
            await message.answer("Please describe the theme in a few words.")
            return
        s["wa_theme_text"] = text[:200]
        s["wa_any_group"] = False
        s["wa_step"] = "count"
        await show(message.bot, message.chat.id, user.id, random.choice(SQUARE_BACKGROUNDS),
                   f"<b>◈ FIND WA GROUP ◈</b>\n"
                   f"<b>Theme:</b> {html.escape(text[:60])}\n"
                   f"<b>How many executions?</b>\n"
                   f"<i>Send a number between 1 and {WA_MAX_EXEC}.</i>\n"
                   f"<i>{html.escape(BRAND_LINE)}</i>", back_rows())
        return

    if step == "count":
        if not re.fullmatch(r"\d{1,5}", text):
            await message.answer(f"Send a number between 1 and {WA_MAX_EXEC}.")
            return
        n = int(text)
        if n < 1 or n > WA_MAX_EXEC:
            await message.answer(f"Number must be between 1 and {WA_MAX_EXEC}.")
            return
        s["wa_step"] = None
        s["wa_running"] = True
        theme_text = s.get("wa_theme_text") or ""
        any_group = bool(s.get("wa_any_group"))
        image = random.choice(SQUARE_BACKGROUNDS)
        s["wa_image"] = image
        start_ver = s.get("ver", 0)
        await show(message.bot, message.chat.id, user.id, image,
                   f"<b>◈ SEARCHING WA GROUPS ◈</b>\n"
                   f"<b>Theme:</b> {html.escape(theme_text[:60])}\n"
                   f"<b>Executions:</b> {n}\n"
                   f"<i>Running… this can take a while.</i>\n"
                   f"<i>{html.escape(BRAND_LINE)}</i>", [])
        s["wa_task"] = asyncio.create_task(
            wa_search_task(message, theme_text, n, any_group, image, start_ver))
        return


async def wa_search_task(message, theme_text, n, any_group, image, start_ver):
    user = message.from_user
    s = session(user.id)

    async def progress_cb(done, total, found):
        if s.get("ver", 0) != start_ver or not s.get("wa_running"):
            return
        await show(message.bot, message.chat.id, user.id, image,
                   f"<b>◈ SEARCHING WA GROUPS ◈</b>\n"
                   f"<b>Theme:</b> {html.escape(theme_text[:60])}\n"
                   f"<b>Progress:</b> {done}/{total}\n"
                   f"<b>Found:</b> {found}\n"
                   f"<i>Running… this can take a while.</i>\n"
                   f"<i>{html.escape(BRAND_LINE)}</i>", [])

    try:
        hits, _ = await wa_run_search(
            message.bot, message.chat.id, theme_text, n, any_group, progress_cb)
    except CheckError as exc:
        log.warning("WA search aborted: %s", exc)
        s["wa_running"] = False
        if s.get("ver", 0) == start_ver:
            await show(message.bot, message.chat.id, user.id, MENU_SQUARE,
                       f"<b>⚠ {html.escape(str(exc))}</b>\n<i>{html.escape(BRAND_LINE)}</i>",
                       back_rows())
        else:
            try:
                await message.bot.send_message(
                    message.chat.id,
                    f"<b>⚠ {html.escape(str(exc))}</b>\n<i>{html.escape(BRAND_LINE)}</i>")
            except Exception:
                pass
        return
    except Exception:
        log.exception("WA search failed")
        s["wa_running"] = False
        if s.get("ver", 0) == start_ver:
            await show(message.bot, message.chat.id, user.id, MENU_SQUARE,
                       f"<b>⚠ Something went wrong. Try again.</b>\n<i>{html.escape(BRAND_LINE)}</i>",
                       back_rows())
        return
    s["wa_running"] = False
    await wa_send_results(message, theme_text, n, hits, start_ver)


async def wa_send_results(message, theme_text, n_exec, hits, start_ver=0):
    chat_id = message.chat.id
    user = message.from_user
    s = session(user.id)

    if not hits:
        caption = (
            f"<b>◈ WA GROUP SEARCH ◈</b>\n"
            f"<b>Theme:</b> {html.escape(theme_text[:60])}\n"
            f"<b>Executions:</b> {n_exec}\n"
            f"<b>Found:</b> 0\n\n"
            f"<i>No matching groups found. Invalid links have been remembered and "
            f"will not be retried for {WA_INVALID_TTL_DAYS} days.</i>\n"
            f"<i>{html.escape(BRAND_LINE)}</i>"
        )
    else:
        lines = [f"<b>◈ WA GROUP SEARCH ◈</b>",
                 f"<b>Theme:</b> {html.escape(theme_text[:60])}",
                 f"<b>Executions:</b> {n_exec}",
                 f"<b>Found:</b> {len(hits)}", ""]
        for i, h in enumerate(hits, 1):
            members = f" · {h['members']:,} members" if h.get("members") else ""
            lines.append(f"{i}. <b>{html.escape(h['name'][:50])}</b>{members}")
            lines.append(f"   <a href=\"{html.escape(h['url'])}\">{html.escape(h['url'])}</a>")
            if h.get("description"):
                desc = h["description"][:120].replace("\n", " ")
                lines.append(f"   <i>{html.escape(desc)}</i>")
        lines.append("")
        lines.append(f"<i>{html.escape(BRAND_LINE)}</i>")
        caption = "\n".join(lines)
        if visible_length(caption) > CAPTION_LIMIT:
            caption = caption[:CAPTION_LIMIT - 30] + f"\n…\n<i>{html.escape(BRAND_LINE)}</i>"

    if s.get("ver", 0) == start_ver:
        await show(message.bot, chat_id, user.id, MENU_SQUARE, caption, wa_rows())
    else:
        try:
            await message.bot.send_photo(
                chat_id, FSInputFile(MENU_SQUARE), caption=caption,
                reply_markup=to_markup(wa_rows()))
        except Exception as exc:
            log.warning("Could not deliver WA results after navigation: %s", exc)


@dp.message(F.text)
async def on_number(message):
    text = (message.text or "").strip()
    user = message.from_user
    s = session(user.id)
    ver = s.get("ver", 0)
    step = s.get("ts_step")

    if s.get("wa_step") in ("theme", "count") and not text.startswith(("?", "¿")):
        if not await require_verified(message.bot, message.chat.id, user):
            return
        try:
            await message.delete()
        except TelegramAPIError:
            pass
        await wa_handle_text(message)
        return

    if step and text.startswith(("?", "¿")):
        s["ts_step"] = None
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
        return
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
        return
    s["number"] = number
    s["info"] = info
    await show(message.bot, message.chat.id, user.id, random.choice(SQUARE_BACKGROUNDS),
               result_caption(number, info), result_rows())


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
    elif OWNER_USERNAME:
        log.info("Owner username set: @%s", OWNER_USERNAME)
    else:
        log.warning("OWNER_ID / OWNER_USERNAME not set: owner features are off.")
    log.info(
        "TraceFind token configured: %s | Postgres for invalid-links: %s",
        "yes" if TRACEFIND_TOKEN else "NO — set TRACEFIND_TOKEN in Render env",
        "yes" if DATABASE_URL else "no (memory only, wiped on restart)",
    )
    prepare_assets()
    await db_init()
    await invalid_store_init()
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