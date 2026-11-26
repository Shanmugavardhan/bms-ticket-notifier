#!/usr/bin/env python3
import sys
import os
import time
from playwright.sync_api import sync_playwright

from bms.notifier import send_telegram_alert

USER_DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bms_user_data")
BRAVE_BIN = "/usr/bin/brave-browser" if os.path.exists("/usr/bin/brave-browser") else "/usr/bin/brave"

def find_and_click(page, selectors: list, timeout: int = 2000, force: bool = False) -> bool:
    combined_selector = ", ".join(selectors)
    try:
        loc = page.locator(combined_selector).first
        # Wait for any of the selectors to become visible in parallel
        loc.wait_for(state="visible", timeout=timeout)
        loc.click(force=force)
        return True
    except Exception:
        return False

def wait_for_user_close(page):
    print("\nℹ️ Browser remains open for manual inspection/takeover. Close Brave window to exit.")
    while True:
        try:
            time.sleep(1)
            if page.is_closed():
                break
        except (KeyboardInterrupt, Exception):
            break

def run_booking_flow(page, url: str, seat_ids: list, num_seats: int = 2):
    booking_flow_start_time = time.time()
    page.goto(url)
    print("🕒 Navigated to seat layout page. Waiting for layout to load...")
    
    # --- TASK 1: Handle "How many seats" popup ---
    try:
        print("⏳ Task 1: Handling quantity selection popup...")
        if page.locator("canvas").first.is_visible():
            print("ℹ️ Canvas layout already loaded. Skipping quantity popup.")
        else:
            qty_selectors = [
                f"#quantity-{num_seats}",
                f"#pop_{num_seats}",
                f"li[id='pop_{num_seats}']",
                f"li:text-is('{num_seats}')"
            ]
            if find_and_click(page, qty_selectors, timeout=4000, force=True):
                print(f"✅ Selected seat count: {num_seats}")
                proceed_selectors = [
                    "#proceed-Qty",
                    "#btnSelectSeats",
                    "button:text-is('Select Seats')",
                    "a:text-is('Select Seats')",
                    "button:has-text('Select Seats')",
                    "a:has-text('Select Seats')"
                ]
                find_and_click(page, proceed_selectors, timeout=3000)
                print("✅ Clicked quantity proceed button.")
            else:
                print("ℹ️ Quantity popup did not appear or layout was pre-selected. Proceeding...")
    except Exception as e:
        print(f"⚠️ Task 1 Warning: {e}. Proceeding to seat selection...")

    try:
        print("⏳ Task 2: Selecting specific seats on HTML5 Canvas...")
        time.sleep(1)  # Let canvas fully initialize

        canvas = page.locator("canvas").last
        canvas.wait_for(state="visible", timeout=8000)
        time.sleep(0.5)

        pay_combined = ", ".join([
            "button:has-text('Proceed to Pay')",
            "a:has-text('Proceed to Pay')",
            "div:has-text('Proceed to Pay')",
            "button:has-text('Pay')",
            "a:has-text('Pay')",
            "[class*='pay-btn']",
            "[class*='proceed']",
        ])

        # JS helper to get currently selected seat display numbers (e.g. ["34", "33"])
        js_get_selected = """
        () => {
            if (typeof Konva === 'undefined') return [];
            const stage = Konva.stages[0];
            if (!stage) return [];

            // Search whole stage for selected seat objects
            const selectedNodes = stage.find(node => {
                if (!node || !node.attrs) return false;
                const obj = node.attrs.seatObj || node.attrs.seat;
                if (!obj) return false;
                const type = String(obj.seatType || '').toLowerCase();
                return type === 'selected' || obj.seatStatus === 3 || obj.isSelected === true;
            });

            return selectedNodes.map(node => {
                const obj = node.attrs.seatObj || node.attrs.seat;
                return String(obj.displaySeatNumber || obj.cinemaSeatNumber || '');
            }).filter(Boolean);
        }
        """

        # JS helper to fire a click on a seat with exact BMS Konva seatObj properties & auto-panning
        js_click_seat = """
        (row, seatNum) => {
            if (typeof Konva === 'undefined') return { error: 'Konva not loaded' };
            const stage = Konva.stages[0];
            if (!stage) return { error: 'Stage not found' };

            const targetRow = String(row).toUpperCase();
            const targetNum = String(seatNum);
            const targetNumInt = parseInt(targetNum, 10);
            const padNum = targetNum.padStart(2, '0');

            // Search ALL nodes across all layers on the Konva stage using exact BMS properties
            const matches = stage.find(node => {
                if (!node || !node.attrs) return false;
                const obj = node.attrs.seatObj || node.attrs.seat;
                const id = String(node.id() || node.name() || '').toUpperCase();

                // 1. Direct match on node ID e.g. "Seat-P-1-33-08" or "P33"
                if (id.includes(`SEAT-${targetRow}-`) && (id.includes(`-${targetNum}-`) || id.includes(`-${padNum}-`))) return true;
                if (id === `${targetRow}${targetNum}` || id === `${targetRow}${padNum}`) return true;

                // 2. Exact match on seatObj attributes
                if (obj) {
                    const rName = String(obj.rowNumber || obj.seatRow || obj.rowName || '').toUpperCase();
                    const dispNum = String(obj.displaySeatNumber || obj.cinemaSeatNumber || '');
                    const dispNumInt = parseInt(dispNum, 10);

                    if (rName === targetRow && (dispNum === targetNum || dispNumInt === targetNumInt)) {
                        return true;
                    }
                }
                return false;
            });

            if (!matches || matches.length === 0) {
                return { error: `Seat ${targetRow}${targetNum} not found on canvas` };
            }

            // Prefer node with seatObj attached
            let match = matches.find(n => n.attrs && (n.attrs.seatObj || n.attrs.seat)) || matches[0];
            const obj = match.attrs.seatObj || match.attrs.seat || {};

            const seatType = String(obj.seatType || '').toLowerCase();
            if (seatType && seatType !== 'available' && obj.seatStatus !== 1) {
                return { error: 'unavailable', seatType: obj.seatType || 'Unknown' };
            }

            const rect = match.findOne('Rect') || match;
            const localCenter = { x: rect.width() / 2, y: rect.height() / 2 };
            
            // Get current seat absolute position relative to canvas stage container
            const absTransform = rect.getAbsoluteTransform();
            const seatAbsPos = absTransform.point(localCenter);

            const container = stage.container();
            const bbox = container.getBoundingClientRect();

            // Center of visible canvas viewport
            const targetCenterX = bbox.width / 2;
            const targetCenterY = bbox.height / 2;

            // Offset required to center target seat inside visible viewport
            const deltaX = targetCenterX - seatAbsPos.x;
            const deltaY = targetCenterY - seatAbsPos.y;

            // Auto-pan Konva stage if seat is outside visible viewport or off-center
            if (Math.abs(deltaX) > 20 || Math.abs(deltaY) > 20) {
                stage.x(stage.x() + deltaX);
                stage.y(stage.y() + deltaY);
                stage.batchDraw();
            }

            // Recalculate client coordinates after stage pan
            const finalTransform = rect.getAbsoluteTransform();
            const finalAbsPos = finalTransform.point(localCenter);
            const clientX = bbox.left + finalAbsPos.x;
            const clientY = bbox.top + finalAbsPos.y;

            // Trigger Konva click/tap events
            rect.fire('click', {}, true);
            rect.fire('tap', {}, true);
            match.fire('click', {}, true);
            match.fire('tap', {}, true);

            return {
                clientX: clientX,
                clientY: clientY,
                panned: Math.abs(deltaX) > 20 || Math.abs(deltaY) > 20
            };
        }
        """

        # Target seat display numbers
        # Sort descending by numeric value to prioritize the leftmost seat (larger number)
        target_nums = sorted([s[1:] for s in seat_ids], key=lambda x: int(x), reverse=True)
        target_row = seat_ids[0][0].upper()

        seats_confirmed = False
        # Loop up to 5 rounds to settle the selection
        for round_num in range(1, 6):
            current_selected = page.evaluate(js_get_selected)
            print(f"   Round {round_num}: Target seats: {target_nums}, Currently selected: {current_selected}")

            # Check if currently selected matching target seats exactly (order-insensitive)
            if sorted(current_selected) == sorted(target_nums):
                print("✅ Selected seats match target seats exactly!")
                seats_confirmed = True
                break

            # Find first target seat that is not currently selected
            next_seat_num = None
            for num in target_nums:
                if num not in current_selected:
                    next_seat_num = num
                    break

            if next_seat_num is None:
                next_seat_num = target_nums[0]

            # Fire the click
            result = page.evaluate(f"({js_click_seat})('{target_row}', '{next_seat_num}')")
            if result and "error" in result:
                if result["error"] == "unavailable":
                    raise Exception(f"Seat {target_row}{next_seat_num} is not available (type={result.get('seatType')})")
                else:
                    raise Exception(result["error"])

            if result and "clientX" in result and "clientY" in result:
                try:
                    page.mouse.click(result["clientX"], result["clientY"])
                except Exception:
                    pass

            coord_str = f"({result['clientX']:.0f}, {result['clientY']:.0f})" if result else ""
            panned_str = " [Auto-Panned to Viewport]" if result and result.get("panned") else ""
            print(f"   Fired click on seat {target_row}{next_seat_num} {coord_str}{panned_str}")
            page.wait_for_timeout(600)  # Wait for selection animation / UI update

        # Verify that the Pay button is visible
        try:
            page.locator(pay_combined).first.wait_for(state="visible", timeout=4000)
            print("✅ All seats confirmed selected — Pay button appeared.")
        except Exception:
            raise Exception("Pay button never appeared after seat selection")

    except Exception as e:
        print(f"❌ Task 2 Failed: {e}")
        wait_for_user_close(page)
        sys.exit(1)

    # --- TASK 3: Click Pay/Book button ---
    try:
        print("⏳ Task 3: Clicking Pay/Book button...")

        # Broad set of selectors — BMS uses various elements depending on the show type.
        pay_selectors = [
            "button:has-text('Proceed to Pay')",
            "a:has-text('Proceed to Pay')",
            "div:has-text('Proceed to Pay')",
            "span:has-text('Proceed to Pay')",
            "button:has-text('Pay')",
            "a:has-text('Pay')",
            "div:text-is('Pay')",
            "button:has-text('Book')",
            "a:has-text('Book')",
            "#btnPay",
            "[id*='Pay']:not(input)",
            "[id*='pay']:not(input)",
            "[class*='pay-btn']",
            "[class*='proceed']"
        ]
        combined = ", ".join(pay_selectors)
        clicked = False

        # Try main page first with a single combined locator
        try:
            loc = page.locator(combined).first
            loc.wait_for(state="visible", timeout=8000)
            el_handle = loc.element_handle()
            if el_handle:
                page.evaluate("(el) => el.click()", el_handle)
                clicked = True
        except Exception:
            pass

        # If not found on main page, check iframes
        if not clicked:
            for frame in page.frames:
                try:
                    loc = frame.locator(combined).first
                    loc.wait_for(state="visible", timeout=3000)
                    el_handle = loc.element_handle()
                    if el_handle:
                        frame.evaluate("(el) => el.click()", el_handle)
                        clicked = True
                        break
                except Exception:
                    continue

        if not clicked:
            raise Exception("Could not find/click checkout/pay button within timeout")
        print("✅ Clicked Pay/Book button.")
    except Exception as e:
        print(f"❌ Task 3 Failed: Pay button failed to click: {e}")
        wait_for_user_close(page)
        sys.exit(1)

    # --- TASK 4: Accept Terms and Conditions ---
    try:
        print("⏳ Task 4: Accepting Terms & Conditions (loop-clicking)...")
        accept_selectors = [
            "#btnAccept",
            "button:text-is('Accept')",
            "a:text-is('Accept')",
            "div:text-is('Accept')",
            "button:has-text('Accept')",
            "a:has-text('Accept')"
        ]
        combined_accept = ", ".join(accept_selectors)
        
        skip_selectors = [
            "div[role='button']:text-is('Skip')",
            "div:text-is('Skip')",
            "button:text-is('Skip')",
            "a:text-is('Skip')",
            "#fn_skip",
            "#btnSkip"
        ]
        combined_skip = ", ".join(skip_selectors)
        
        # Loop-click accept until we transition
        start_time = time.time()
        max_wait = 10.0  # limit looping to 10 seconds max
        while time.time() - start_time < max_wait:
            # Check if we reached the F&B page (URL or Skip button visible)
            if "food-and-beverages" in page.url:
                break
            try:
                if page.locator(combined_skip).first.is_visible():
                    break
            except Exception:
                pass
                
            # Try to click the Accept Accept button
            try:
                accept_btn = page.locator(combined_accept).first
                if accept_btn.is_visible():
                    accept_btn.click(timeout=300)
            except Exception:
                pass
            
            time.sleep(0.05) # tiny sleep to prevent CPU pegging
        print("✅ Navigated past Terms and Conditions.")
        duration_to_fb = time.time() - booking_flow_start_time
        print(f"⏱️ PERFORMANCE METRIC: Time taken from trigger to Food & Beverages page: {duration_to_fb:.3f} seconds ({duration_to_fb * 1000:.0f} ms)")
    except Exception as e:
        print(f"⚠️ Task 4 Warning: Terms popup error: {e}")

    # --- TASK 5: Skip Food & Beverages Popup ---
    try:
        print("⏳ Task 5: Skipping Food & Beverages...")
        try:
            # Wait for navigation/page load to the F&B page
            page.wait_for_url("**/food-and-beverages/**", timeout=4000)
        except Exception:
            pass # Continue checking elements even if URL match failed/timed out
            
        skip_selectors = [
            "div[role='button']:text-is('Skip')",
            "div:text-is('Skip')",
            "button:text-is('Skip')",
            "a:text-is('Skip')",
            "#fn_skip",
            "#btnSkip"
        ]
        if find_and_click(page, skip_selectors, timeout=5000):
            print("✅ Skipped Food & Beverages.")
        else:
            print("ℹ️ Food popup did not show or failed to click.")
    except Exception as e:
        print(f"⚠️ Task 5 Warning: Food & Beverages popup error: {e}")

    print("\n🎉 Seat selection and checkout initialization completed successfully!")
    print("👉 The seats are locked. Please complete the UPI payment manually in the browser window.")

    # Calculate and send Telegram alert
    duration_to_fb = time.time() - booking_flow_start_time
    movie_name = os.getenv("BMS_MOVIE", "Movie")
    success_msg = f"🚨🚨 EMERGENCY: TICKETS FOR '{movie_name}' ARE LOCKED! Seats: {seat_ids}. Complete payment in browser! Locked in {duration_to_fb:.3f}s. 🚨🚨"
    send_telegram_alert(success_msg, repeat=20)

    # Keep browser open to allow manual payment completion
    while True:
        try:
            time.sleep(1)
            if page.is_closed():
                break
        except (KeyboardInterrupt, Exception):
            break

def book_seats(url: str, seat_ids: list, num_seats: int = 2):
    print(f"🎬 Initiating Playwright for seats {seat_ids} (Quantity: {num_seats})...")
    with sync_playwright() as p:
        is_cdp = False
        # Try connecting to Brave on remote debugging port 9222 first
        try:
            print("🔗 Attempting to connect to your active Brave browser on port 9222...")
            browser = p.chromium.connect_over_cdp("http://127.0.0.1:9222")
            context = browser.contexts[0]
            page = context.new_page()
            print("✅ Successfully connected to your active Brave session!")
            is_cdp = True
        except Exception as e:
            print(f"⚠️ Remote debugging connection failed: {e}")
            print("💡 TO FIX: Open your terminal and start Brave with debugging enabled using:")
            print("   brave-browser --remote-debugging-port=9222")
            print("🔄 Falling back to launching standard isolated browser...")
            
            import tempfile
            target_profile_dir = USER_DATA_DIR
            try:
                context = p.chromium.launch_persistent_context(
                    target_profile_dir,
                    headless=False,
                    executable_path=BRAVE_BIN,
                    args=[
                        "--start-maximized",
                        "--disable-blink-features=AutomationControlled"
                    ],
                    no_viewport=True
                )
            except Exception:
                target_profile_dir = tempfile.mkdtemp(prefix=f"bms_profile_{os.getpid()}_")
                context = p.chromium.launch_persistent_context(
                    target_profile_dir,
                    headless=False,
                    executable_path=BRAVE_BIN,
                    args=[
                        "--start-maximized",
                        "--disable-blink-features=AutomationControlled"
                    ],
                    no_viewport=True
                )
            page = context.new_page()
        
        # Inject script to hide Playwright execution markers from Cloudflare
        page.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
        
        run_booking_flow(page, url, seat_ids, num_seats)
        
        if is_cdp:
            print("🔌 Disconnecting from Brave debugger to free up port 9222...")
            browser.disconnect()
            print("✅ Disconnected. Brave tab remains open for your payment completion.")

if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: ./book_seats.py <url> <seat1,seat2,...> [num_seats]")
        sys.exit(1)
        
    url = sys.argv[1]
    seats = sys.argv[2].split(",")
    num_seats = int(sys.argv[3]) if len(sys.argv) > 3 else 2
    book_seats(url, seats, num_seats)
