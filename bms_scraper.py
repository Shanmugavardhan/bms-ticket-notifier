#!/usr/bin/env python3
import argparse
import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path

from bms.api import (
    ShowInfo,
    fetch_bms,
    fetch_seat_details,
    filter_shows,
    parse_bms_url,
    parse_movie_info,
    parse_shows,
    resolve_region,
)
from bms.notifier import send_telegram_alert
from bms.seat_selector import (
    find_any_contiguous_pair,
    find_target_seats,
    get_seat_priority,
)

# Load runtime environment parameters for custom target overrides
PRIORITY_SEATS: list[str] = []
priority_seats_env = os.getenv("BMS_PRIORITY_SEATS")
if priority_seats_env:
    try:
        PRIORITY_SEATS = json.loads(priority_seats_env)
    except Exception:
        pass

TICKETS_COUNT = int(os.getenv("BMS_TICKETS_COUNT", "2"))
ADJACENT = os.getenv("BMS_ADJACENT", "1") == "1"
BOOK_SEATS_SCRIPT = str(Path(__file__).resolve().parent / "book_seats.py")


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Track seat availability for matching shows from a BMS URL or event/venue/session IDs"
    )
    parser.add_argument(
        "--url",
        default=os.getenv("BMS_LINK", ""),
        help="Full BMS seat-layout URL, e.g. https://in.bookmyshow.com/movies/hyd/seat-layout/ET00452034/PRHN/251807/20260718",
    )
    parser.add_argument("--event", default=os.getenv("BMS_EVENT", ""), help="BookMyShow event ID (e.g. ET00452034)")
    parser.add_argument("--venue", default=os.getenv("BMS_VENUE", ""), help="BookMyShow venue code (e.g. PRHN)")
    parser.add_argument("--session", default=os.getenv("BMS_SESSION", ""), help="BookMyShow session ID (e.g. 251807)")
    parser.add_argument("--region", default=os.getenv("BMS_REGION", "hyd"), help="City/region slug when using --event/--venue/--session")
    parser.add_argument("--dates", default=os.getenv("BMS_DATES", ""), help="Comma-separated list of date codes (YYYYMMDD)")
    parser.add_argument("--theatre", default=os.getenv("BMS_THEATRE", ""), help="Theatre name filter (comma separated)")
    parser.add_argument("--screen", default=os.getenv("BMS_SCREEN", "pcx"), help="Screen attribute filter (comma separated)")
    parser.add_argument("--time", default=os.getenv("BMS_TIME", ""), help="Time period filter (morning, afternoon, evening; comma separated)")
    parser.add_argument("--interval", type=int, default=int(os.getenv("BMS_INTERVAL", "30")), help="Polling interval in seconds")
    parser.add_argument("--movie", default=os.getenv("BMS_MOVIE", ""), help="Friendly name of the movie")
    parser.add_argument("--test-mode", action="store_true", help="Simulate seat unblocks after 2 cycles to test booking speed")
    return parser


def main():
    parser = build_arg_parser()
    args = parser.parse_args()

    if args.url:
        parsed = parse_bms_url(args.url)
        event_code = args.event or parsed.get("event_code")
        region_slug = parsed.get("region_slug") or args.region
        venue_code_from_url = args.venue or parsed.get("venue_code")
        session_id_from_url = args.session or parsed.get("session_id")
        date_code_from_url = parsed.get("date_code")
    elif args.event and args.venue and args.session:
        event_code = args.event
        venue_code_from_url = args.venue
        session_id_from_url = args.session
        region_slug = args.region
        date_code_from_url = None
    else:
        parser.error("Provide either --url (or BMS_LINK) or all of --event, --venue, and --session.")
        return

    if not (event_code or venue_code_from_url) or not region_slug:
        print("❌ Could not extract event code, venue code, or region slug from inputs")
        sys.exit(1)

    region_code, region_slug_r, lat, lon, geohash = resolve_region(region_slug)

    if args.dates:
        date_codes = [d.strip() for d in args.dates.split(",") if d.strip()]
    elif date_code_from_url:
        date_codes = [date_code_from_url]
    else:
        date_codes = [""]

    all_shows = []
    movie_name = args.movie or "Movie"
    theatre_name = args.theatre

    for date_code in date_codes:
        if not date_code:
            continue
        data = fetch_bms(
            event_code,
            date_code,
            region_code,
            region_slug_r,
            lat,
            lon,
            geohash,
            venue_code=venue_code_from_url,
        )
        if data:
            if not args.movie or movie_name == "Movie":
                movie_info = parse_movie_info(data)
                movie_name = movie_info.get("name", "Movie")

            shows = parse_shows(data)
            filtered = filter_shows(
                shows,
                theatre_filter=args.theatre if not venue_code_from_url else "",
                time_periods=args.time if args.time else "",
                date_codes=date_code,
                screen_filter=args.screen,
                venue_filter=venue_code_from_url,
            )

            if venue_code_from_url and not theatre_name:
                for s in shows:
                    if s.venue_code.lower() == venue_code_from_url.lower():
                        theatre_name = s.venue_name
                        break

            all_shows.extend(filtered)

    if not all_shows:
        if venue_code_from_url and session_id_from_url:
            print(
                f"ℹ️ Direct seat-layout target detected ({venue_code_from_url}/{session_id_from_url}). "
                "Constructing direct tracker target..."
            )
            all_shows = [
                ShowInfo(
                    venue_code=venue_code_from_url,
                    venue_name=theatre_name or venue_code_from_url,
                    session_id=session_id_from_url,
                    date_code=date_code_from_url or "",
                    time="Direct Session",
                    time_code="",
                    screen_attr=args.screen or "",
                )
            ]
        else:
            print("⚠️ No matching shows found for the given criteria.")
            sys.exit(0)

    resolved_theatre = theatre_name if theatre_name else "All Matching Theatres"
    dates_display = ", ".join(d for d in date_codes if d) or "Direct Session"
    print(f"🎟️  Tracking {len(all_shows)} show(s) for '{movie_name}' at '{resolved_theatre}' on dates {dates_display}")

    prev_state = {}
    session_blocked_seats = {}
    test_target_seats = None
    iteration_count = 0

    try:
        while True:
            changes = []
            priority_changes = []
            unblocked_priority_by_key = {}
            show_by_key = {}

            successful_checks = 0
            shows_to_keep = []
            for show in all_shows:
                key = f"{show.venue_code}|{show.session_id}|{show.date_code}"
                show_by_key[key] = show
                time.sleep(random.uniform(0.3, 1.2))
                current_seats = fetch_seat_details(
                    event_code,
                    show.venue_code,
                    show.session_id,
                    show.date_code,
                    region_slug=region_slug,
                )
                if current_seats == "__SOLD_OUT__":
                    print(f"   ℹ️ Show {show.time} ({show.date_code}) is completely sold out. Removing from tracking.")
                    continue
                if current_seats is None:
                    shows_to_keep.append(show)
                    continue

                if args.test_mode and test_target_seats is None:
                    test_target_seats = find_any_contiguous_pair(current_seats)
                    if test_target_seats:
                        print(
                            f"   [Test Mode] Selected test target pair: {test_target_seats} "
                            "(neglecting priority rules for testing)"
                        )

                if args.test_mode and test_target_seats:
                    fake_blocked_count = 0
                    for seat_id in test_target_seats:
                        if seat_id in current_seats and current_seats[seat_id][0] == "1":
                            if iteration_count < 2:
                                val = current_seats[seat_id]
                                current_seats[seat_id] = ("2", val[1], val[2])
                                fake_blocked_count += 1
                    if fake_blocked_count > 0:
                        print(
                            f"   [Test Mode] Artificially hiding test target seats {test_target_seats} "
                            f"for iteration {iteration_count + 1}/2..."
                        )

                shows_to_keep.append(show)
                successful_checks += 1
                if key in prev_state:
                    old_seats = prev_state[key]
                    all_seat_keys = set(old_seats.keys()) | set(current_seats.keys())
                    for seat_id in all_seat_keys:
                        old_val = old_seats.get(seat_id)
                        new_val = current_seats.get(seat_id)
                        if old_val != new_val:
                            old_status = old_val[0] if old_val else "None"
                            new_status = new_val[0] if new_val else "None"
                            row = new_val[1] if new_val else old_val[1]
                            num = new_val[2] if new_val else old_val[2]
                            priority = get_seat_priority(row, num, PRIORITY_SEATS)
                            if old_status == "1" and new_status == "2":
                                change_type = "🔴 BOOKED"
                                session_blocked_seats.setdefault(key, set()).add(seat_id)
                            elif old_status == "2" and new_status == "1":
                                if key in session_blocked_seats and seat_id in session_blocked_seats[key]:
                                    change_type = "🟠 CANCELED BOOKING"
                                    session_blocked_seats[key].remove(seat_id)
                                else:
                                    change_type = "🟢 UNBLOCKED"
                                if priority or (args.test_mode and test_target_seats and seat_id in test_target_seats):
                                    unblocked_priority_by_key.setdefault(key, []).append(seat_id)
                            else:
                                change_type = f"⚙️ {old_status}→{new_status}"
                            desc = f"{seat_id} ({change_type})"
                            is_test_unblock = args.test_mode and test_target_seats and seat_id in test_target_seats
                            if priority or is_test_unblock:
                                desc += f" [{priority}]" if priority else " [Test Target]"
                                priority_changes.append(f"[{show.date_code}] {show.time} [{show.screen_attr}] {desc}")
                            else:
                                changes.append(f"[{show.date_code}] {show.time} [{show.screen_attr}] {desc}")
                else:
                    print(f"   [First run] Scanning show {show.time} ({show.date_code}) for initially available priority seats...")
                    for seat_id, val in current_seats.items():
                        status, row, num = val[0], val[1], val[2]
                        priority = get_seat_priority(row, num, PRIORITY_SEATS)
                        if status == "1" and priority:
                            print(f"   🔥 Found initially available priority seat: {seat_id} [{priority}]")
                            unblocked_priority_by_key.setdefault(key, []).append(seat_id)
                prev_state[key] = current_seats

            if priority_changes or unblocked_priority_by_key:
                if priority_changes:
                    alert_msg = "⚠️ BMS PRIORITY ALERT! Seat changes inside your matrix:\n" + "\n".join(
                        f"- {c}" for c in priority_changes
                    )
                    print("⚡️ Priority seat changes detected:")
                    print(alert_msg)
                    send_telegram_alert(alert_msg, repeat=1)
                else:
                    all_startup_seats = []
                    for key, seats in unblocked_priority_by_key.items():
                        show = show_by_key[key]
                        all_startup_seats.extend([f"{s} ({show.time})" for s in seats])
                    startup_msg = "ℹ️ BMS Startup Scan: Found available priority seats:\n" + "\n".join(
                        f"- {s}" for s in all_startup_seats
                    )
                    print(startup_msg)
                    send_telegram_alert(startup_msg, repeat=1)

                for key, _seats in unblocked_priority_by_key.items():
                    show = show_by_key[key]
                    date_seg = show.date_code or "20260808"
                    layout_url = (
                        f"https://in.bookmyshow.com/movies/{region_slug}/seat-layout/"
                        f"{event_code}/{show.venue_code}/{show.session_id}/{date_seg}"
                    )

                    if args.test_mode and test_target_seats:
                        target_seats = test_target_seats
                    else:
                        target_seats = find_target_seats(
                            prev_state[key],
                            priority_seats=PRIORITY_SEATS,
                            tickets_count=TICKETS_COUNT,
                            adjacent=ADJACENT,
                        )

                    if not target_seats:
                        print(
                            f"   ⚠️ Skipping booking trigger for show {show.time} — "
                            "no valid priority seats are available matching configuration constraints."
                        )
                        continue
                    seats_str = ",".join(target_seats)
                    print(
                        f"🚀 LAUNCHING AUTOMATED BOOKING for FIRST available show: "
                        f"{show.time} ({show.date_code}) | Seats: {seats_str}"
                    )

                    subprocess.Popen(
                        [
                            sys.executable,
                            BOOK_SEATS_SCRIPT,
                            layout_url,
                            seats_str,
                            str(TICKETS_COUNT),
                        ]
                    )

                    for seat_id in target_seats:
                        session_blocked_seats.setdefault(key, set()).add(seat_id)
                    break

            elif changes:
                print(
                    f"🕒 Checked {successful_checks}/{len(all_shows)} shows. "
                    f"Other seat changes detected (outside matrix) at {time.strftime('%H:%M:%S')}:"
                )
                for c in changes:
                    print(f"  • {c}")
            else:
                print(f"🕒 Checked {successful_checks}/{len(all_shows)} shows. No changes at {time.strftime('%H:%M:%S')}")

            all_shows = shows_to_keep
            iteration_count += 1
            sleep_time = max(5, args.interval + random.uniform(-4, 4))
            time.sleep(sleep_time)
    except KeyboardInterrupt:
        print("⏹️ Stopped by user.")


if __name__ == "__main__":
    main()
