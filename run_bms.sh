#!/bin/bash

# ==========================================
# BMS Ticket Notifier Automation Script
# ==========================================

# brave-browser --remote-debugging-port=9222

# 1. Activate the Python virtual environment
source .venv/bin/activate

# 2. Movie/Theatre Configuration for Exact Seat Tracking
# Using the event, venue, and session ID to track seat layout changes
# 2. Dynamic configuration via variables
# Provide the full seat‑layout URL you want to track
export BMS_LINK="https://in.bookmyshow.com/movies/hyd/seat-layout/ET00436621/PRHN/256669/20260926"
# Comma‑separated list of dates to consider (Optional: defaults to date in link if empty/commented)
# export BMS_DATES="20260808"
# Screen attribute you care about (e.g., pcx, carro, screen 1; comma-separated for multiple)
export BMS_SCREEN="PCX HDR by BARCO,PCX Screen"
# Time period filter: morning (<12:00 PM), afternoon (12:00 PM-6:00 PM), evening (>=6:00 PM)
# Comma-separated list (e.g., "morning,afternoon,evening"); leave empty to fetch all shows
export BMS_TIME="afternoon,evening"
# Optional friendly names for output (now dynamically resolved if empty/commented)
# export BMS_MOVIE=""
# export BMS_THEATRE=""
# Polling interval (seconds)
export BMS_INTERVAL="5"
# You can still set explicit event/venue/session if you need them elsewhere
# export BMS_EVENT="ET00452034"
# export BMS_VENUE="PRHN"
# export BMS_SESSION="251807"

# 3. Webshare Proxies (Unused for direct API currently, but kept for future)
# export BMS_PROXY_FILE="Webshare 10 proxies.txt"

# 4. Telegram & Optional Env Configuration (loaded from .env if present)
if [ -f .env ]; then
  set -a
  source .env
  set +a
fi
export TELEGRAM_BOT_TOKEN="${TELEGRAM_BOT_TOKEN:-}"
export TELEGRAM_CHAT_ID="${TELEGRAM_CHAT_ID:-}"

# 5. Email Configuration (Optional)
# export RESEND_API_KEY="re_your_api_key_here"
# export RESEND_FROM_EMAIL="onboarding@resend.dev"
# export RESEND_TO_EMAIL="your_registered_resend_email@example.com"

echo "Starting the exact BMS Seat Tracker..."

# 6. Run the scraper with dynamic parameters
python3 bms_scraper.py \
  --url "$BMS_LINK" \
  --dates "$BMS_DATES" \
  --theatre "$BMS_THEATRE" \
  --screen "$BMS_SCREEN" \
  --time "$BMS_TIME" \
  --interval "$BMS_INTERVAL" \
  --movie "$BMS_MOVIE"

