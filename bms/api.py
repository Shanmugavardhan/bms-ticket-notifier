"""BookMyShow API client, URL parser, region resolver, and seat-layout decryptor."""

import base64
import os
import random
import re
import time
from dataclasses import dataclass, field
from urllib.parse import urlparse

from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from curl_cffi import requests

API_URL = "https://services-in.bookmyshow.com/doTrans.aspx"
KEY = b"kYp3s6v9y$B&E)H+MbQeThWmZq4t7w!z"
IV = b"\x00" * 16

AVAIL_STATUS_MAP = {
    "0": ("SOLD OUT", "🔴"),
    "1": ("ALMOST FULL", "🟡"),
    "2": ("FILLING FAST", "🟠"),
    "3": ("AVAILABLE", "🟢"),
}

DATE_STYLE_MAP = {
    "date-selected": "BOOKABLE",
    "date-disabled": "NOT_OPEN",
    "date-default": "AVAILABLE",
}

TIME_PERIODS = {
    "morning": (0, 1200),
    "afternoon": (1200, 1800),
    "evening": (1800, 2400),
    "night": (1800, 2400),
}

REGION_MAP = {
    "chennai": ("CHEN", "chennai", "13.056", "80.206", "tf3"),
    "mumbai": ("MUMBAI", "mumbai", "19.076", "72.878", "te7"),
    "delhi-ncr": ("NCR", "delhi-ncr", "28.613", "77.209", "ttn"),
    "delhi": ("NCR", "delhi-ncr", "28.613", "77.209", "ttn"),
    "bengaluru": ("BANG", "bengaluru", "12.972", "77.594", "tdr"),
    "bangalore": ("BANG", "bengaluru", "12.972", "77.594", "tdr"),
    "hyderabad": ("HYD", "hyderabad", "17.385", "78.487", "tep"),
    "hyd": ("HYD", "hyderabad", "17.385", "78.487", "tep"),
    "kolkata": ("KOLK", "kolkata", "22.573", "88.364", "tun"),
    "pune": ("PUNE", "pune", "18.520", "73.856", "te2"),
    "kochi": ("KOCH", "kochi", "9.932", "76.267", "t9z"),
}

UA_POOL = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
]


@dataclass
class CatInfo:
    name: str
    price: str
    status: str


@dataclass
class ShowInfo:
    venue_code: str
    venue_name: str
    session_id: str
    date_code: str
    time: str
    time_code: str
    screen_attr: str
    categories: list[CatInfo] = field(default_factory=list)


@dataclass
class DateInfo:
    date_code: str
    status: str


def parse_bms_url(url: str) -> dict:
    """Extract event, venue, session, date, and region from a BookMyShow URL."""
    path = urlparse(url).path.strip("/")
    parts = path.split("/")
    result = {
        "event_code": None,
        "date_code": None,
        "region_slug": None,
        "venue_code": None,
        "session_id": None,
    }

    if "seat-layout" in parts:
        try:
            idx = parts.index("seat-layout")
            result["event_code"] = parts[idx + 1]
            result["venue_code"] = parts[idx + 2]
            result["session_id"] = parts[idx + 3]
            result["date_code"] = parts[idx + 4]
        except IndexError:
            pass
    else:
        for p in parts:
            if re.match(r"^ET\d{8,}$", p):
                result["event_code"] = p
            elif re.match(r"^\d{8}$", p):
                result["date_code"] = p
            elif 3 <= len(p) <= 6 and p.isalnum() and p.isupper():
                result["venue_code"] = p

    if "movies" in parts:
        idx = parts.index("movies")
        if idx + 1 < len(parts):
            result["region_slug"] = parts[idx + 1]
    elif "cinemas" in parts:
        idx = parts.index("cinemas")
        if idx + 1 < len(parts):
            result["region_slug"] = parts[idx + 1]

    return result


def resolve_region(slug: str) -> tuple[str, str, str, str, str]:
    """Resolve a city slug to (region_code, region_slug, lat, lon, geohash)."""
    key = (slug or "").lower().strip()
    if key in REGION_MAP:
        return REGION_MAP[key]
    return (key.upper()[:6], key, "0", "0", "")


def get_random_proxy():
    """Return a random proxy URL from BMS_PROXY_FILE if configured."""
    proxy_file = os.getenv("BMS_PROXY_FILE", "")
    if not proxy_file or not os.path.exists(proxy_file):
        return None
    try:
        with open(proxy_file, "r") as f:
            lines = [line.strip() for line in f.readlines() if line.strip()]
        if not lines:
            return None
        raw_proxy = random.choice(lines)
        parts = raw_proxy.split(":")
        if len(parts) == 4:
            ip, port, user, pw = parts
            return f"http://{user}:{pw}@{ip}:{port}"
        if len(parts) == 2:
            ip, port = parts
            return f"http://{ip}:{port}"
        return raw_proxy
    except Exception as e:
        print(f"  ⚠️ Failed to load proxies: {e}")
        return None


def fetch_bms(event_code, date_code, region_code, region_slug, lat, lon, geohash, venue_code=None):
    """Fetch showtime JSON for an event or venue from BookMyShow."""
    if not event_code and venue_code:
        api_url = "https://in.bookmyshow.com/api/movies-data/v4/showtimes-by-venue/primary-dynamic"
        params = {
            "venueCode": venue_code,
            "dateCode": date_code or "",
            "isDesktop": "true",
            "regionCode": region_code,
            "xLocationShared": "false",
            "memberId": "",
            "lsId": "",
            "subCode": "",
            "lat": lat,
            "lon": lon,
        }
        referer = f"https://in.bookmyshow.com/cinemas/{region_slug}/buytickets/{venue_code}/{date_code or ''}"
    else:
        api_url = "https://in.bookmyshow.com/api/movies-data/v4/showtimes-by-event/primary-dynamic"
        params = {
            "eventCode": event_code,
            "dateCode": date_code or "",
            "isDesktop": "true",
            "regionCode": region_code,
            "xLocationShared": "false",
            "memberId": "",
            "lsId": "",
            "subCode": "",
            "lat": lat,
            "lon": lon,
        }
        referer = f"https://in.bookmyshow.com/movies/{region_slug}/buytickets/{event_code or ''}/"

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/145.0.0.0 Safari/537.36"
        ),
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": referer,
        "sec-ch-ua": '"Chromium";v="145", "Not:A-Brand";v="99"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"macOS"',
        "x-app-code": "WEB",
        "x-region-code": region_code,
        "x-region-slug": region_slug,
        "x-geohash": geohash,
        "x-latitude": lat,
        "x-longitude": lon,
        "x-location-selection": "manual",
        "x-lsid": "",
    }
    proxy = get_random_proxy()
    proxies = {"http": proxy, "https": proxy} if proxy else None
    try:
        resp = requests.get(
            api_url,
            headers=headers,
            params=params,
            timeout=15,
            impersonate="chrome",
            proxies=proxies,
        )
        if resp.status_code == 200:
            return resp.json()
        print(f"  HTTP {resp.status_code}")
    except Exception as e:
        print(f"  Request failed: {e}")
    return None


def parse_movie_info(data: dict) -> dict:
    """Extract movie name and language metadata from showtimes API response."""
    info = {"name": "Unknown Movie", "language": ""}
    for w in data.get("data", {}).get("topStickyWidgets", []):
        if w.get("type") == "horizontal-text-list":
            for item in w.get("data", []):
                for row in item.get("leftText", {}).get("data", []):
                    for c in row.get("components", []):
                        if "•" in c.get("text", ""):
                            info["language"] = c["text"].strip()
    bs = data.get("data", {}).get("bottomSheetData", {})
    for w in bs.get("format-selector", {}).get("widgets", []):
        if w.get("type") == "vertical-text-list":
            for d in w.get("data", []):
                if d.get("styleId") == "bottomsheet-subtitle":
                    info["name"] = d.get("text", info["name"])
    return info


def parse_dates(data: dict) -> list[DateInfo]:
    """Extract available/bookable date entries from showtimes API response."""
    dates = []
    for w in data.get("data", {}).get("topStickyWidgets", []):
        if w.get("type") != "horizontal-block-list":
            continue
        for item in w.get("data", []):
            texts = item.get("data", [])
            if len(texts) >= 3:
                style = item.get("styleId", "")
                dates.append(
                    DateInfo(
                        date_code=item.get("id", ""),
                        status=DATE_STYLE_MAP.get(style, "UNKNOWN"),
                    )
                )
    return dates


def parse_shows(data: dict) -> list[ShowInfo]:
    """Extract ShowInfo objects from showtimes API response."""
    shows = []
    for w in data.get("data", {}).get("showtimeWidgets", []):
        if w.get("type") != "groupList":
            continue
        for g in w.get("data", []):
            if g.get("type") != "venueGroup":
                continue
            for card in g.get("data", []):
                if card.get("type") != "venue-card":
                    continue
                addl = card.get("additionalData", {})
                vname = addl.get("venueName", "Unknown")
                vcode = addl.get("venueCode", "")

                for st in card.get("showtimes", []):
                    sa = st.get("additionalData", {})
                    date_code = str(sa.get("showDateCode", "") or sa.get("dateCode", "")).strip()
                    if not date_code and re.match(r"^\d{8}", sa.get("cutOffDateTime", "")):
                        date_code = sa["cutOffDateTime"][:8]

                    show = ShowInfo(
                        venue_code=vcode,
                        venue_name=vname,
                        session_id=sa.get("sessionId", ""),
                        date_code=date_code,
                        time=st.get("title", ""),
                        time_code=sa.get("showTimeCode", ""),
                        screen_attr=(st.get("screenAttr", "") or sa.get("attributes", "")),
                    )
                    for cat in sa.get("categories", []):
                        ca = str(cat.get("availStatus", ""))
                        show.categories.append(
                            CatInfo(
                                name=cat.get("priceDesc", ""),
                                price=cat.get("curPrice", "0"),
                                status=ca,
                            )
                        )
                    shows.append(show)
    return shows


def filter_shows(shows, theatre_filter, time_periods, date_codes, screen_filter=None, venue_filter=None):
    """Filter shows by venue, theatre substring, screen attribute, date, and time period."""
    result = []
    kws = [k.strip().lower() for k in theatre_filter.split(",") if k.strip()] if theatre_filter else []
    periods = [p.strip().lower() for p in time_periods.split(",") if p.strip()] if time_periods else []
    dates_set = set(d.strip() for d in date_codes.split(",") if d.strip()) if date_codes else set()

    for s in shows:
        if venue_filter and s.venue_code.lower() != venue_filter.lower():
            continue

        if kws:
            name_lower = s.venue_name.lower()
            if not any(k in name_lower for k in kws):
                continue

        if screen_filter:
            screen_kws = [k.strip().lower() for k in screen_filter.split(",") if k.strip()]
            if screen_kws:
                screen_lower = getattr(s, "screen_attr", "").lower()
                if not any(k in screen_lower for k in screen_kws):
                    continue

        if dates_set and s.date_code and s.date_code not in dates_set:
            continue

        if periods:
            try:
                tc = int(s.time_code)
            except ValueError:
                tc = 0
            matched = False
            for p in periods:
                if p in TIME_PERIODS:
                    lo, hi = TIME_PERIODS[p]
                    if lo <= tc < hi:
                        matched = True
                        break
            if not matched:
                continue

        result.append(s)
    return result


def decrypt_seat_layout(encrypted_base64: str) -> str:
    """Decrypt BookMyShow AES-CBC seat-layout payload."""
    encrypted = base64.b64decode(encrypted_base64)
    cipher = Cipher(algorithms.AES(KEY), modes.CBC(IV), backend=default_backend())
    decryptor = cipher.decryptor()
    decrypted = decryptor.update(encrypted) + decryptor.finalize()
    pad_len = decrypted[-1]
    return decrypted[:-pad_len].decode("utf-8", errors="ignore")


def parse_seat_details(decrypted_layout: str) -> dict:
    """Parse decrypted seat-layout string into seat_map and structured_layout."""
    parts = decrypted_layout.split("||")
    if len(parts) < 2:
        return {"seat_map": {}, "structured_layout": {"categories": [], "rows": []}}

    categories_str = parts[0]
    rows_str = parts[1]

    categories_list = []
    for c in categories_str.split("|"):
        t = c.split(":")
        if t and t[0]:
            cat_name = t[0]
            cat_code = t[1] if len(t) > 1 else ""
            cat_price = t[2] if len(t) > 2 else ""
            categories_list.append({"name": cat_name, "code": cat_code, "price": cat_price})

    seat_map = {}
    structured_rows = []

    for r in rows_str.split("|"):
        tokens = r.split(":")
        if len(tokens) < 3:
            continue

        cat_token = tokens[0]
        row_name = tokens[1].strip()
        if not row_name:
            continue

        cat_idx = int(cat_token) if cat_token.isdigit() else 1
        cat_name = categories_list[cat_idx - 1]["name"] if 0 < cat_idx <= len(categories_list) else ""

        raw_tokens = tokens[2:]

        valid_count = 0
        for st in raw_tokens:
            if st and st not in ("A000", "B000", "D000") and not st.endswith("000"):
                valid_count += 1

        row_seats = []
        curr_seat = valid_count
        for st in raw_tokens:
            if not st or st in ("A000", "B000", "D000") or st.endswith("000"):
                row_seats.append({"type": "gap"})
            elif "+" in st:
                parts_t = st.split("+")
                base = parts_t[0]
                display = parts_t[1]
                status = base[1] if len(base) > 1 else "0"
                seat_id = f"{row_name}{display}"
                seat_map[seat_id] = (status, row_name, display)
                row_seats.append({"type": "seat", "seatId": seat_id, "status": status, "displayNum": display})
            elif len(st) >= 3:
                status = st[1]
                display_num = str(curr_seat)
                curr_seat -= 1
                seat_id = f"{row_name}{display_num}"
                seat_map[seat_id] = (status, row_name, display_num)
                row_seats.append({"type": "seat", "seatId": seat_id, "status": status, "displayNum": display_num})
            else:
                row_seats.append({"type": "gap"})

        structured_rows.append(
            {
                "rowName": row_name,
                "categoryName": cat_name,
                "seats": row_seats,
            }
        )

    return {
        "seat_map": seat_map,
        "structured_layout": {
            "categories": categories_list,
            "rows": structured_rows,
        },
    }


def fetch_seat_details(
    event_code: str,
    venue_code: str,
    session_id: str,
    date_code: str = "",
    return_full: bool = False,
    region_slug: str = "HYD",
):
    """Fetch and decrypt the seat layout for a specific show session."""
    referer_date = date_code if date_code else "20260808"
    layout_url = (
        f"https://in.bookmyshow.com/movies/{region_slug}/seat-layout/"
        f"{event_code}/{venue_code}/{session_id}/{referer_date}"
    )

    headers = {
        "User-Agent": random.choice(UA_POOL),
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
        "Origin": "https://in.bookmyshow.com",
        "Referer": layout_url,
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
    }
    form_data = {
        "strAppCode": "WEB",
        "lngTransactionIdentifier": "0",
        "strCommand": "GETSEATLAYOUT",
        "strVenueCode": venue_code,
        "strParam1": session_id,
        "strParam2": "WEB",
        "strParam3": "0",
        "strParam4": "0",
        "strParam5": "0",
        "strFormat": "json",
    }
    proxy = get_random_proxy()
    proxies = {"http": proxy, "https": proxy} if proxy else None
    max_retries = 3
    for attempt in range(1, max_retries + 1):
        try:
            session = requests.Session(impersonate="chrome")
            try:
                session.get(layout_url, headers=headers, timeout=10, proxies=proxies)
            except Exception:
                pass

            resp = session.post(API_URL, headers=headers, data=form_data, timeout=15, proxies=proxies)
            if resp.status_code == 200:
                data = resp.json()
                bms_data = data.get("BookMyShow", {})
                if not bms_data or not bms_data.get("strData"):
                    return "__SOLD_OUT__"
                decrypted = decrypt_seat_layout(bms_data["strData"])
                res = parse_seat_details(decrypted)
                return res if return_full else res["seat_map"]
            if resp.status_code in (429, 500, 502, 503, 504):
                print(
                    f"  ⚠️ Attempt {attempt}/{max_retries}: API returned HTTP {resp.status_code}. "
                    f"Retrying in {attempt * 1.5}s..."
                )
                time.sleep(attempt * 1.5)
            else:
                print(f"  ⚠️ API returned HTTP status {resp.status_code}")
                return None
        except Exception as e:
            print(f"  ⚠️ Attempt {attempt}/{max_retries} connection error: {e}")
            if attempt < max_retries:
                time.sleep(attempt * 1.5)
    return None

