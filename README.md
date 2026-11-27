# NUCIFER RIOM - Ban Checker Bot
Built by Boltix Lab

## Render setup
- Build command: `pip install -r requirements.txt`
- Start command: `python bot.py`

## Environment variables
| Name | Required | Example |
|---|---|---|
| BOT_TOKEN | yes | from @BotFather |
| BANCHECK_API_KEY | yes | your ban checker API key |
| BANCHECK_BASE | no | https://baron0.com |
| CHANNEL_1_ID | yes | @yourchannel or -100... |
| CHANNEL_1_URL | yes | https://t.me/yourchannel |
| CHANNEL_2_ID | yes | @yourchannel2 or -100... |
| CHANNEL_2_URL | yes | https://t.me/yourchannel2 |
| CONTACT_URL | no | https://t.me/yourname |
| BOT_NAME | no | NUCIFER RIOM |
| BRAND_LINE | no | Built by Boltix Lab |
| RICH_MESSAGES_ENABLED | no | true |
| RAPIDAPI_KEY | for TikTok check | your regenerated RapidAPI key |
| RAPIDAPI_HOST | no | tiktok-shadow-ban-checker.p.rapidapi.com |
| TIKTOK_CHECK_PATH | no | /api/tiktok/check (confirm in RapidAPI) |
| TIKTOK_URL_PARAM | no | url (the query parameter name) |

The bot must be an admin in both channels so it can verify membership.

## Editing text
Open `bot.py` and edit `HELP_TEXT`, `BAN_METHOD_TEXT` and `DARK_QUOTES` near the top.

## Images (all in the same folder as bot.py)
- `menu.jpg` is the menu image (the crowned figure).
- `intro.jpg` is the /start intro image.
- `bg-01.jpg` to `bg-09.jpg` are picked at random for each screen (shown as squares, nothing cropped).
- `second_image.jpg` is the ghost figure. The result image is drawn on it only when the user taps Share to WhatsApp.
- The ban check result is shown as a text table in the message caption.

## Ban checker API
The bot sends `POST {BANCHECK_BASE}/api/v2/check` with `Authorization: Bearer <key>` and body `{"number": "+234..."}`, and expects a JSON reply with a boolean `banned` field. Ban type, reason and date are read when present. If your API uses different field names, change `parse_ban_answer()` in `bot.py`.

## Notes
- Telegram cannot attach files to WhatsApp directly. "Share to WhatsApp" sends the result image with a WhatsApp link so the user can forward it.
- Verification is kept in memory, so a restart asks users to verify again on their next /start.
