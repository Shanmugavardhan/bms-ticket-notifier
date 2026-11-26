import os
import sys
import json
import asyncio
import subprocess
import signal
import socket
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel
from typing import List, Optional

# Ensure root folder in path to import bms package
sys.path.append(os.path.dirname(os.path.abspath(__file__)))
from bms.api import (
    fetch_bms,
    fetch_seat_details,
    filter_shows,
    parse_bms_url,
    parse_movie_info,
    parse_shows,
    resolve_region,
)

app = FastAPI(title="Nexus Booking Backend")

# Enable CORS for development
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Global tracker state
scraper_process = None
scraper_log_file = None
LOG_FILE_PATH = "scraper_output.log"

class LayoutRequest(BaseModel):
    url: str
    screen: Optional[str] = ""

class TrackerRequest(BaseModel):
    url: str
    screen: str
    interval: int
    telegram_token: str
    telegram_chat_id: str
    priority_seats: List[str]
    tickets_count: int
    adjacent: bool
    time: Optional[str] = ""
    test_mode: Optional[bool] = False

@app.exception_handler(Exception)
async def global_exception_handler(request, exc: Exception):
    print(f"❌ Unhandled Backend Error on {request.url.path}: {exc}")
    return JSONResponse(
        status_code=500,
        content={"detail": f"Internal Server Error: {str(exc)}"}
    )

@app.post("/api/fetch-layout")
async def fetch_layout(req: LayoutRequest):
    parsed = parse_bms_url(req.url)
    event_code = parsed.get("event_code")
    region_slug = parsed.get("region_slug")
    venue_code = parsed.get("venue_code")
    session_id = parsed.get("session_id")
    date_code = parsed.get("date_code")

    if not event_code or not region_slug or not venue_code or not session_id or not date_code:
        print(f"❌ URL parsing failed for input '{req.url}': event_code={event_code}, region_slug={region_slug}, venue_code={venue_code}, session_id={session_id}, date_code={date_code}")
        raise HTTPException(status_code=400, detail="Invalid BookMyShow URL layout. Must be a seat-layout URL.")

    # 1. Fetch metadata & all matching showtimes
    movie_name = "Unknown Movie"
    theatre_name = "Unknown Theatre"
    layouts = []
    region_code, region_slug_r, lat, lon, geohash = resolve_region(region_slug)
    
    try:
        data = fetch_bms(event_code, date_code, region_code, region_slug_r, lat, lon, geohash, venue_code=venue_code)
        if data:
            movie_info = parse_movie_info(data)
            movie_name = movie_info.get("name", movie_name)
            
            shows = parse_shows(data)
            filtered_shows = filter_shows(
                shows, 
                theatre_filter="", 
                time_periods="", 
                date_codes=date_code, 
                screen_filter=req.screen,
                venue_filter=venue_code
            )
            
            for s in shows:
                if s.venue_code.lower() == venue_code.lower():
                    theatre_name = s.venue_name
                    break
                    
            for show in filtered_shows:
                try:
                    res = fetch_seat_details(event_code, show.venue_code, show.session_id, show.date_code, return_full=True, region_slug=region_slug)
                    if res and res != "__SOLD_OUT__":
                        layouts.append({
                            "screen_name": show.screen_attr or req.screen or "Screen Layout",
                            "show_time": show.time,
                            "session_id": show.session_id,
                            "venue_code": show.venue_code,
                            "date_code": show.date_code,
                            "seat_map": res.get("seat_map", {}),
                            "structured_layout": res.get("structured_layout", {})
                        })
                except Exception as err:
                    print(f"⚠️ Could not fetch layout for show {show.time}: {err}")
    except Exception as e:
        print(f"Error fetching metadata: {e}")

    # Fallback to direct URL session if no show list layouts were fetched
    if not layouts:
        try:
            layout_res = fetch_seat_details(event_code, venue_code, session_id, date_code, return_full=True, region_slug=region_slug)
            if not layout_res:
                raise HTTPException(status_code=503, detail="BookMyShow API rate-limited or unavailable. Retrying recommended.")
            if layout_res == "__SOLD_OUT__":
                raise HTTPException(status_code=404, detail="Seating layout is sold out or session expired.")
            layouts.append({
                "screen_name": req.screen or "Screen Layout",
                "show_time": "Direct Session",
                "session_id": session_id,
                "venue_code": venue_code,
                "date_code": date_code,
                "seat_map": layout_res.get("seat_map", {}),
                "structured_layout": layout_res.get("structured_layout", {})
            })
        except HTTPException:
            raise
        except Exception as err:
            print(f"❌ Unexpected error fetching seat layout: {err}")
            raise HTTPException(status_code=500, detail=f"Failed to fetch seat layout: {str(err)}")

    return {
        "movie_name": movie_name,
        "theatre_name": theatre_name,
        "seat_map": layouts[0]["seat_map"],
        "structured_layout": layouts[0]["structured_layout"],
        "layouts": layouts
    }

@app.get("/api/status")
async def get_status():
    # Check if anything is listening on remote debugging port 9222 (Brave Browser)
    cdp_active = False
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(1)
            s.connect(("127.0.0.1", 9222))
            cdp_active = True
    except Exception:
        pass
    return {"cdp_active": cdp_active, "is_tracking": scraper_process is not None}

@app.post("/api/start-tracker")
async def start_tracker(req: TrackerRequest):
    global scraper_process
    if scraper_process is not None:
        # Terminate existing first
        await stop_tracker()

    # Clear log file
    with open(LOG_FILE_PATH, "w") as f:
        f.write(">>> Starting scraper service...\n")

    # Build bms_scraper.py command
    cmd = [
        sys.executable,
        "bms_scraper.py",
        "--url", req.url,
        "--screen", req.screen,
        "--interval", str(req.interval)
    ]
    if req.time:
        cmd.extend(["--time", req.time])
    if req.test_mode:
        cmd.append("--test-mode")

    # Setup environment variables for bms_scraper & book_seats subprocesses
    env = os.environ.copy()
    env["TELEGRAM_BOT_TOKEN"] = req.telegram_token
    env["TELEGRAM_CHAT_ID"] = req.telegram_chat_id
    env["BMS_PRIORITY_SEATS"] = json.dumps(req.priority_seats)
    env["BMS_TICKETS_COUNT"] = str(req.tickets_count)
    env["BMS_ADJACENT"] = "1" if req.adjacent else "0"
    env["PYTHONUNBUFFERED"] = "1" # Force flush stdout immediately

    # Run in background redirecting stdout to log file
    global scraper_log_file
    scraper_log_file = open(LOG_FILE_PATH, "a")
    scraper_process = subprocess.Popen(
        cmd,
        stdout=scraper_log_file,
        stderr=subprocess.STDOUT,
        env=env,
        preexec_fn=os.setsid # Create process group to kill children
    )

    return {"status": "started"}

@app.post("/api/stop-tracker")
async def stop_tracker():
    global scraper_process, scraper_log_file
    if scraper_process is not None:
        try:
            pgid = os.getpgid(scraper_process.pid)
            os.killpg(pgid, signal.SIGKILL)
        except Exception:
            try:
                scraper_process.kill()
            except Exception:
                pass
        try:
            scraper_process.wait(timeout=1)
        except Exception:
            pass
        scraper_process = None

    if scraper_log_file:
        try:
            scraper_log_file.close()
        except Exception:
            pass
        scraper_log_file = None

    with open(LOG_FILE_PATH, "a") as f:
        f.write(">>> Scraper halted by Operator.\n")
        
    return {"status": "stopped"}

@app.post("/api/test-trigger")
async def test_trigger():
    # If the process is running, we can trigger the simulated unblock by modifying the test_mode environment
    # Actually, the user can just check the "Test mode" checkbox in the UI, or we can just send signals.
    # To keep it simple, we can run the test script in a separate background thread or trigger it in bms_scraper.
    # For now, we print test trigger message into the log
    with open(LOG_FILE_PATH, "a") as f:
         f.write(">>> [Test Trigger] Simulating unblock sequence...\n")
    return {"status": "triggered"}

@app.get("/api/stream-logs")
async def stream_logs():
    async def log_generator():
        # Ensure log file exists
        if not os.path.exists(LOG_FILE_PATH):
            with open(LOG_FILE_PATH, "w") as _f:
                pass

        # Simple file-tailing generator with clean disconnect handling
        try:
            with open(LOG_FILE_PATH, "r") as f:
                while True:
                    line = f.readline()
                    if not line:
                        await asyncio.sleep(0.2)
                        continue
                    yield f"data: {json.dumps({'log': line.strip()})}\n\n"
        except (asyncio.CancelledError, GeneratorExit):
            # Client disconnected — exit cleanly
            pass

    return StreamingResponse(log_generator(), media_type="text/event-stream")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="0.0.0.0", port=8000, reload=True)
