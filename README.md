# BookMyShow Ticket Notifier & Auto-Booker

This project contains scripts to scrape BookMyShow seat layouts in real-time and automate the booking flow using Playwright when tickets become available.

## Prerequisites

To bypass Cloudflare anti-bot protections and ensure that BookMyShow recognizes the session as a legitimate human user (already logged in with OTP), the automated booking script (`book_seats.py`) is designed to hijack an active instance of the **Brave Browser**.

### 1. Pre-run the Brave Browser
Before running the scraping or booking scripts, you **must** start the Brave browser with the remote debugging port exposed. Open your terminal and run:

```bash
brave-browser --remote-debugging-port=9222
```

Leave this browser window open. Make sure you log into BookMyShow manually in this browser window first if you haven't already.

### 2. Run the Scripts
Once the browser is running and connected to port `9222`, you can safely start the scripts.

To run the standalone scraper daemon (which monitors for unblocked seats):
```bash
python3 bms_scraper.py --event <EVENT_ID> --venue <VENUE_CODE> --session <SESSION_ID>
```

To run the automated checkout script directly for testing:
```bash
python3 book_seats.py <URL> <SEAT_IDS> <NUM_SEATS>
```
