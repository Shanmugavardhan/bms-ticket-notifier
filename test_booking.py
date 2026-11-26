#!/usr/bin/env python3
import sys
import os

# 1. Emulate the configurations used in the test run
os.environ["BMS_LINK"] = "https://in.bookmyshow.com/movies/HYD/seat-layout/ET00502600/PRHN/251999/20260806"
os.environ["BMS_DATES"] = "20260806"
os.environ["BMS_THEATRE"] = "prasad"
os.environ["BMS_SCREEN"] = "pcx"
os.environ["BMS_INTERVAL"] = "10"
os.environ["BMS_MOVIE"] = "Test Run (The Odyssey)"

# 2. Preserve any existing Telegram credentials from run_bms.sh if available
if not os.getenv("TELEGRAM_BOT_TOKEN") or not os.getenv("TELEGRAM_CHAT_ID"):
    # Attempt to read from run_bms.sh to pull the configured bot tokens automatically
    run_sh_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "run_bms.sh")
    if os.path.exists(run_sh_path):
        with open(run_sh_path, "r") as f:
            for line in f:
                if "TELEGRAM_BOT_TOKEN=" in line and not line.strip().startswith("#"):
                    os.environ["TELEGRAM_BOT_TOKEN"] = line.split("=")[1].strip().strip('"').strip("'")
                if "TELEGRAM_CHAT_ID=" in line and not line.strip().startswith("#"):
                    os.environ["TELEGRAM_CHAT_ID"] = line.split("=")[1].strip().strip('"').strip("'")

# 3. Emulate command line arguments for the scraper
sys.argv = [
    "bms_scraper.py",
    "--url", os.environ["BMS_LINK"],
    "--dates", os.environ["BMS_DATES"],
    "--theatre", os.environ["BMS_THEATRE"],
    "--screen", os.environ["BMS_SCREEN"],
    "--interval", os.environ["BMS_INTERVAL"],
    "--movie", os.environ["BMS_MOVIE"],
    "--test-mode"
]

print("🚀 Starting Automated Booking Performance Test...")
print(f"🔗 Target Layout: {os.environ['BMS_LINK']}")
print("🧪 Test Scenario: Hiding Row G priority seats on Cycle 1 & 2. Triggering on Cycle 3.")
print("🕒 Interval: 10s. Timing metrics will output in milliseconds.")

from bms_scraper import main

if __name__ == "__main__":
    main()
