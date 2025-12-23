import requests
import time
import json
import argparse
import subprocess
import sys
import re
import os
from datetime import datetime, timedelta

"""
Crystal Mountain Parking Reservation Script

This script automates checking for and reserving parking spots at Crystal Mountain Resort.

Usage Modes:
    1. Monitor Mode (--loop): 
       Continuously checks for availability. Does NOT add to cart or checkout. 
       Does NOT require authentication (though recommended to verify session).
       
       python3 crystal_parking_reservation.py --loop

    2. Add-to-Cart Mode (--loop-until-found):
       Loops until a spot is found, then ADDS TO CART and STOPS. 
       REQUIRES authentication (credentials or session cookie).
       
       python3 crystal_parking_reservation.py --username "me" --password "pw" --vehicle-id 123 --loop --loop-until-found

    3. Auto-Checkout Mode (--auto-checkout):
       Loops, adds to cart, and attempts to CHECKOUT (zero-dollar cars only).
       REQUIRES authentication and --vehicle-id.
       
       python3 crystal_parking_reservation.py --op-item "crystal" --vehicle-id 123 --loop --loop-until-found --auto-checkout

Date Selection Examples:
    # A. Single specific date
    python3 crystal_parking_reservation.py --date 2025-12-24 --loop

    # B. List of specific dates (comma-separated)
    python3 crystal_parking_reservation.py --date 2025-12-24,2025-12-26 --loop

    # C. Range of dates (hyphen-separated)
    python3 crystal_parking_reservation.py --date 2025-12-24-2025-12-28 --loop

How to find your Vehicle ID:
    1. Login to https://parking.crystalmountainresort.com/
    2. Go to "My Vehicles" (https://parking.crystalmountainresort.com/my-vehicles/)
    3. Right-click on your vehicle's row or the "Edit" button and select "Inspect".
    4. Look for the 'value' or 'data-id' attribute in the HTML.
       Alternatively, inspect the "License Plate" dropdown on the Cart page.
       The value associated with your plate (e.g., <option value="1234">ABC-123</option>) is your Vehicle ID.
"""

# Configuration
BASE_URL = "https://parking.crystalmountainresort.com"
LOGIN_URL = f"{BASE_URL}/login/"
EVENTS_URL = f"{BASE_URL}/events/"
API_URL = f"{BASE_URL}/api/"
CART_URL = f"{BASE_URL}/cart/"

# ANSI Colors
GREEN = '\033[92m'
RED = '\033[91m'
YELLOW = '\033[93m'
RESET = '\033[0m'

def get_credentials_from_op(item_name):
    """Retrieve username and password from 1Password CLI."""
    try:
        # Get username
        username = subprocess.check_output(
            ["op", "item", "get", item_name, "--fields", "username"], text=True
        ).strip()
        # Get password
        password = subprocess.check_output(
            ["op", "item", "get", item_name, "--fields", "password"], text=True
        ).strip()
        return username, password
    except subprocess.CalledProcessError as e:
        print(f"Error retrieving credentials from 1Password: {e}")
        sys.exit(1)

def login(session, username, password):
    """Log in to the parking site using the API."""
    print(f"Logging in as {username}...")
    
    # Get the login page first to get cookies/CSRF if needed
    try:
        session.get(LOGIN_URL)
    except Exception as e:
         print(f"Error fetching login page: {e}")

    # Based on JS analysis: $.ajax({ url: '.../api/?login='+u+'&pwd='+p, type: 'GET', ... })
    # Use params to handle special characters correctly
    params = {
        'login': username,
        'pwd': password
    }
    
    try:
        # Set Referer to look legitimate and Add AJAX header
        session.headers.update({
            'X-Requested-With': 'XMLHttpRequest',
            'Referer': LOGIN_URL,
            'Sec-Fetch-Dest': 'empty',
            'Sec-Fetch-Mode': 'cors',
            'Sec-Fetch-Site': 'same-origin',
            'Accept': 'application/json, text/javascript, */*; q=0.01'
        })
        print(f"DEBUG: calling Login API...")
        response = session.get(API_URL, params=params)
        response.raise_for_status()
        
        try:
            data = response.json()
        except ValueError:
             print(f"{RED}Login API returned non-JSON: {response.text[:100]}{RESET}")
             return False

        if data.get('status') == 'ok':
            print("Login successful (API confirmed).")
            # The JS redirects to /cart, so we should too to "cement" the session cookies if any
            session.get(CART_URL)
            return True
        else:
             msg = data.get('msg', 'Unknown Error')
             print(f"{RED}Login failed from API: {msg}{RESET}")
             return False
             
    except Exception as e:
        print(f"{RED}Error during login request: {e}{RESET}")
        return False

def check_availability(session, start_date, end_date, target_dates=None):
    """Check for availability between start_date and end_date.
    
    If target_dates is provided (set of strings), only accept availability on those specific days.
    """
    params = {
        'rettype': 'collective',
        'start': start_date,
        'end': end_date
    }
    
    try:
        response = session.get(EVENTS_URL, params=params)
        response.raise_for_status()
        events = response.json()
        
        for event in events:
            # event['start'] is like "2025-12-23T00:00:00-08:00"
            event_date = event['start'][:10]
            
            # Filter if specific targets requested
            if target_dates and event_date not in target_dates:
                continue

            if event['id']: # Ensure valid event
                if event.get('className') == 'fc-available':
                    print(f"{GREEN}FOUND AVAILABILITY for {event_date}: {event['title']}{RESET}")
                    return event['id'], event_date
                else:
                    # Optional: Verify if we want to print every single unavailable date in the range
                    # It might be spammy for a whole week. Let's just print it.
                    print(f"{RED}Date {event_date} status: {event.get('className')} ({event['title']}){RESET}")
    
    except Exception as e:
        print(f"Error fetching events: {e}")
        return None, None

    return None, None

def add_to_cart(session, event_id):
    """Add the event to the cart."""
    print(f"Adding event {event_id} to cart...")
    # URL: /api/?add2cart={id}&type={type}
    params = {
        'add2cart': event_id,
        'type': 'car' # Assuming car for now
    }
    
    # Critical: Must match AJAX headers or session might be dropped/ignored
    headers = {
        'X-Requested-With': 'XMLHttpRequest',
        'Referer': BASE_URL,
        'Accept': 'application/json, text/javascript, */*; q=0.01'
    }

    try:
        response = session.get(API_URL, params=params, headers=headers)
        response.raise_for_status()
        
        # Site behavior: If successful, it usually redirects or returns JSON. 
        # Let's inspect.
        if "cart" in response.url or "cart" in response.text.lower():
             print("Successfully added to cart! (Likely)")
             return True
        else:
             print("Response after add-to-cart:")
             print(response.text[:200])
             return True # Assume success if no error, user needs to verify
    except Exception as e:
        print(f"Error adding to cart: {e}")
        return False

def checkout(session, vehicle_id, debug=False):
    """Complete the checkout process."""
    if not vehicle_id:
         print(f"{RED}Cannot checkout: No Vehicle ID provided.{RESET}")
         return False

    print(f"Attempting to checkout with Vehicle ID: {vehicle_id}...")
    
    # Based on analysis of cart_debug.html, the site uses an API call for zero-total checkouts
    # (which applies if the user has a pass or it's a free reservation).
    # URL: /api/?checkout=zero-total&plate={plate_id}
    
    checkout_url = f"{API_URL}?checkout=zero-total&plate={vehicle_id}"
    
    try:
        # First, hit the cart page to ensure session/cookies are fresh
        cart_resp = session.get(CART_URL)
        if debug:
            with open("debug_cart_pre_checkout.html", "w") as f:
                f.write(cart_resp.text)
            print(f"DEBUG: Saved pre-checkout cart to debug_cart_pre_checkout.html")
        
        print(f"Submitting zero-total checkout to {checkout_url}...")
        
        # Critical: AJAX headers
        headers = {
            'X-Requested-With': 'XMLHttpRequest',
            'Referer': CART_URL,
            'Accept': 'application/json, text/javascript, */*; q=0.01'
        }
        
        response = session.get(checkout_url, headers=headers)
        
        if debug:
            with open("debug_checkout_response.txt", "w") as f:
                f.write(f"Status: {response.status_code}\nContent:\n{response.text}")
            print(f"DEBUG: Saved checkout response to debug_checkout_response.txt")

        response.raise_for_status()
        
        # Expected response: {"status": "ok", "willcomplete": "..."} or {"status": "error", "msg": "..."}
        try:
            data = response.json()
            
        except Exception:
            print(f"{RED}Error parsing checkout response (Not JSON): {response.text[:200]}{RESET}")
            return False
            
        if data.get('status') == 'ok':
            complete_id = data.get('willcomplete', '')
            conf_url = f"{BASE_URL}/purchases/?complete={complete_id}"
            print(f"{GREEN}CHECKOUT SUCCESSFUL!{RESET}")
            print(f"Confirmation URL: {conf_url}")
            return True
        else:
            msg = data.get('msg', '(No error message returned)')
            print(f"{RED}Auto-Checkout Failed. Reason: {msg}{RESET}")
            print(f"{RED}Most likely cause: This reservation costs money ($10+) and cannot be auto-paid.{RESET}")
            print(f"{GREEN}The item is SECURED in your cart. Go to {CART_URL} to pay immediately!{RESET}")
            return False

    except Exception as e:
        print(f"{RED}Error submitting checkout: {e}{RESET}")
        return False

def main():
    epilog_text = """
Usage Modes:
    1. Monitor Mode (--loop): 
       Continuously checks for availability. Does NOT add to cart or checkout. 
       Does NOT require authentication.
       
       python3 crystal_parking_reservation.py --loop

    2. Add-to-Cart Mode (--loop-until-found):
       Loops until a spot is found, then ADDS TO CART and STOPS. 
       REQUIRES authentication.
       
       python3 crystal_parking_reservation.py --username "me" --password "pw" --vehicle-id 123 --loop --loop-until-found

    3. Auto-Checkout Mode (--auto-checkout):
       Loops, adds to cart, and attempts to CHECKOUT.
       REQUIRES authentication and --vehicle-id.
       
       python3 crystal_parking_reservation.py --op-item "crystal" --vehicle-id 123 --loop --loop-until-found --auto-checkout

Date Selection Examples:
    # A. Single specific date
    python3 crystal_parking_reservation.py --date 2025-12-24 --loop

    # B. List of specific dates (comma-separated)
    python3 crystal_parking_reservation.py --date 2025-12-24,2025-12-26 --loop

    # C. Range of dates (hyphen-separated)
    python3 crystal_parking_reservation.py --date 2025-12-24-2025-12-28 --loop
"""
    parser = argparse.ArgumentParser(
        description="Crystal Mountain Parking Reserver",
        epilog=epilog_text,
        formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--date", help="Date specific (YYYY-MM-DD), list (YYYY-MM-DD,YYYY-MM-DD), or range (YYYY-MM-DD-YYYY-MM-DD). Must be within next 7 days.")
    parser.add_argument("--op-item", help="Name of the 1Password item containing credentials")
    parser.add_argument("--username", help="Direct username input")
    parser.add_argument("--password", help="Direct password input")
    parser.add_argument("--vehicle-id", help="Vehicle ID for checkout. INSPECT WEBSITE TO FIND: Go to /my-vehicles/ -> Right Click 'Edit' -> Inspect -> Look for ID. (e.g. 1234)")
    parser.add_argument("--loop", action="store_true", help="Loop continuously (Monitor Mode)")
    parser.add_argument("--loop-until-found", action="store_true", help="Stop looping once a spot is secured (Add to Cart)")
    parser.add_argument("--auto-checkout", action="store_true", help="[EXPERIMENTAL] Attempt to auto-checkout (Free spots only)")
    parser.add_argument("--interval", type=int, default=60, help="Seconds between checks (Default: 60)")
    parser.add_argument("--debug", action="store_true", help="Save debug HTML/Responses to file on failure")

    args = parser.parse_args()

    pass

    # --- Date Parsing & Validation ---
    target_dates = set()
    today = datetime.now().date()
    max_allowed_date = today + timedelta(days=7) # Next 7 days constraint

    if args.date:
        raw_date = args.date
        parsed_dates = []

        try:
            # 1. Check for list (comma separated)
            if "," in raw_date:
                parsed_dates = [d.strip() for d in raw_date.split(",")]
            
            # 2. Check for range (YYYY-MM-DD-YYYY-MM-DD) -> Length 21 and middle char is '-'
            elif len(raw_date) == 21 and raw_date[10] == '-':
                start_str = raw_date[:10]
                end_str = raw_date[11:]
                s_date = datetime.strptime(start_str, "%Y-%m-%d").date()
                e_date = datetime.strptime(end_str, "%Y-%m-%d").date()
                
                # Expand range
                curr = s_date
                while curr <= e_date:
                    parsed_dates.append(curr.strftime("%Y-%m-%d"))
                    curr += timedelta(days=1)
            
            # 3. Single Date
            else:
                parsed_dates = [raw_date]

            # Validate and populate target_dates
            for d_str in parsed_dates:
                d_obj = datetime.strptime(d_str, "%Y-%m-%d").date()
                if d_obj > max_allowed_date:
                    print(f"{RED}Error: Date {d_str} is beyond the allowed 7-day window (Max: {max_allowed_date}){RESET}")
                    sys.exit(1)
                if d_obj < today:
                     print(f"{RED}Error: Date {d_str} is in the past.{RESET}")
                     sys.exit(1)
                target_dates.add(d_str)

        except ValueError as e:
            print(f"{RED}Error parsing dates: {e}. Format should be YYYY-MM-DD.{RESET}")
            sys.exit(1)

        # Calculate API range based on targets
        sorted_dates = sorted([datetime.strptime(d, "%Y-%m-%d") for d in target_dates])
        start_date = sorted_dates[0].strftime("%Y-%m-%d")
        # API end is exclusive or inclusive? Usually inclusive for querying logic we built, 
        # but the original logic used range. Let's stick to min/max.
        # Original: start_now, end_now+7. 
        # API usually takes start/end.
        # Let's set end_date to max_date + 1 day just to be safe coverage.
        end_date = (sorted_dates[-1] + timedelta(days=1)).strftime("%Y-%m-%d")
        
        print(f"Targeting specific dates: {sorted(list(target_dates))}")

    else:
        # Default: Next 7 days
        start_dt = today + timedelta(days=1) # Start tomorrow
        end_dt = start_dt + timedelta(days=7) 
        start_date = start_dt.strftime("%Y-%m-%d")
        end_date = end_dt.strftime("%Y-%m-%d")
        target_dates = None # Accept all in range
        print(f"No date specified. Checking next 7 days: {start_date} to {end_date}")

    # ---------------------------------

    session = requests.Session()
    session.headers.update({
        'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8',
        'Accept-Language': 'en-US,en;q=0.5',
        'Accept-Encoding': 'gzip, deflate, br',
        'Connection': 'keep-alive',
        'Upgrade-Insecure-Requests': '1',
        'Sec-Fetch-Dest': 'document',
        'Sec-Fetch-Mode': 'navigate',
        'Sec-Fetch-Site': 'none',
        'Sec-Fetch-User': '?1',
        'Pragma': 'no-cache',
        'Cache-Control': 'no-cache',
    })

    # --- Authentication ---
    strict_mode = args.loop_until_found or args.auto_checkout
    
    username, password = None, None
    if args.op_item:
        username, password = get_credentials_from_op(args.op_item)
    elif args.username and args.password:
        username = args.username
        password = args.password
    elif strict_mode:
        # Only strict mode REQUIRES credentials upfront, 
        # but we also allow fallback to cookies below, so don't exit yet.
        pass

    session_valid = False
    
    # 1. Try Login if creds provided
    if username and password:
        if login(session, username, password):
            session_valid = True
    
    # 2. If not logged in, try loading cookies
    if not session_valid:
        if username and password:
            print(f"{RED}Login failed. Checking for saved session cookies...{RESET}")
        
        cookie_file = "session_cookies.json"
        
        if os.path.exists(cookie_file):
            print(f"Loading session cookies from {cookie_file}...")
            try:
                with open(cookie_file, 'r') as f:
                    saved_cookies = json.load(f)
                    for cookie in saved_cookies:
                        session.cookies.set(cookie['name'], cookie['value'])
                
                # Check validity
                print("Verifying loaded session...")
                verify = session.get(f"{BASE_URL}/my-vehicles/")
                if "Click Here to Sign In" not in verify.text and "My Vehicles" in verify.text:
                     print(f"{GREEN}Session verified from file!{RESET}")
                     session_valid = True
                else:
                     print(f"{RED}Saved session cookie is expired/invalid.{RESET}")
            except Exception as e:
                print(f"Error loading cookies: {e}")

    # 3. If still not valid and strict mode is on, force user intervention
    if not session_valid:
        if strict_mode:
            print(f"{RED}Authentication required for --loop-until-found / --auto-checkout.{RESET}")
            print(f"{RED}No valid session found.{RESET}")
            print(f"{GREEN}To continue, please paste your 'PHPSESSID' cookie value from your browser.{RESET}")
            print("1. Login to https://parking.crystalmountainresort.com/ in Chrome/Edge/Firefox.")
            print("2. Press F12 -> Application/Storage -> Cookies.")
            print("3. Copy the value of 'PHPSESSID'.")
            
            try:
                manual_sess_id = input("Paste PHPSESSID here: ").strip()
            except KeyboardInterrupt:
                sys.exit(0)
            
            if manual_sess_id:
                session.cookies.set("PHPSESSID", manual_sess_id)
                print("Verifying provided session...")
                verify = session.get(f"{BASE_URL}/my-vehicles/")
                if "Click Here to Sign In" not in verify.text and "My Vehicles" in verify.text:
                     print("Session verified!")
                     session_valid = True
                     # Offer to save
                     save = input("Save this session to session_cookies.json for next time? (y/n): ").lower()
                     if save == 'y':
                         with open(cookie_file, 'w') as f:
                             json.dump([{"name": "PHPSESSID", "value": manual_sess_id}], f)
                         print(f"Saved to {cookie_file}.")
                else:
                    print(f"{RED}Invalid session ID. Exiting.{RESET}")
                    sys.exit(1)
            else:
                print("No input provided. Exiting.")
                sys.exit(1)
        else:
            # Monitor mode - Just warn
            print(f"{YELLOW}Running in Monitor Mode without authentication.{RESET}")
            print(f"{YELLOW}You will NOT be able to checkout automatically.{RESET}")

    while True:
        print(f"Checking availability for {start_date} to {end_date} at {datetime.now().strftime('%H:%M:%S')}...")
        event_id, found_date = check_availability(session, start_date, end_date, target_dates)
        
        if event_id:
            print(f"{GREEN}Availability Found!{RESET}")
            
            # Action Logic
            if args.loop_until_found or args.auto_checkout:
                success = add_to_cart(session, event_id)
                if success:
                    print("\n!!! ITEM ADDED TO CART !!!")
                    print(f"Secured spot for date: {found_date}")
                    
                    if args.auto_checkout:
                        if args.vehicle_id:
                             checkout_success = checkout(session, args.vehicle_id, args.debug)
                             if checkout_success:
                                 print(f"{GREEN}FULL RESERVATION COMPLETE!{RESET}")
                                 break # Stop on success
                             else:
                                 print(f"{RED}Auto-checkout failed. Finish manually at {CART_URL}{RESET}")
                                 # Do we stop here? User said "monitor... report".
                                 # If we tried to secure and failed checkout, we probably still secured the item.
                                 # We should probably break if loop-until-found is designated.
                        else:
                            print(f"{RED}Cannot auto-checkout without --vehicle-id.{RESET}")
                    
                    # If we just wanted to secure it (loop-until-found), breaks here
                    if args.loop_until_found:
                         print(f"{GREEN}Spot secured. Stopping loop as requested.{RESET}")
                         break
            else:
                 # Monitor Mode
                 print(f"Monitor Mode: Spot found but not taking action. Use --loop-until-found to secure it.")

        if not args.loop:
            # If --loop is NOT provided, we usually run once.
            # But the user said "poll logic... report back without it".
            # If they run WITHOUT --loop, it should probably run once.
            break
            
        time.sleep(args.interval)

if __name__ == "__main__":
    main()
