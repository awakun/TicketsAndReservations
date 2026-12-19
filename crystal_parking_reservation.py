import requests
import time
import json
import argparse
import subprocess
import sys
import re
import os
import shutil
import threading
import configparser
import webbrowser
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
       
       python3 crystal_parking_reservation.py --op-item "crystal parking" --loop --loop-until-found

    3. Auto-Checkout Mode (--auto-checkout):
       Adds to cart, then checks out automatically ONLY for free ($0.00) spots.
       Payment guard: if the calendar price is paid, or the cart total is not
       exactly $0.00 (or can't be read), it ALWAYS stops and opens /cart/ in your
       browser. The script has no payment code. It identifies itself to the site
       as automated (X-CM-Automation: 1), so the site may refuse;
       you get the browser handoff then too.

       python3 crystal_parking_reservation.py --op-item "crystal parking" --loop --auto-checkout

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

# Alert configuration per kind of alert: notification title, how many times to
# play the sound, and the native sound name on each platform.
#   darwin: /System/Library/Sounds/<name>.aiff
#   linux:  /usr/share/sounds/freedesktop/stereo/<name>.oga
#   win32:  Windows sound alias for winsound.PlaySound
ALERTS = {
    'found':   {'title': 'Crystal Mountain parking found!', 'repeat': 5,
                'darwin': 'Hero', 'linux': 'complete', 'win32': 'SystemExclamation'},
    'success': {'title': 'Reservation complete!', 'repeat': 3,
                'darwin': 'Funk', 'linux': 'complete', 'win32': 'SystemAsterisk'},
    'action':  {'title': 'Finish checkout manually!', 'repeat': 3,
                'darwin': 'Sosumi', 'linux': 'dialog-warning', 'win32': 'SystemHand'},
}

def _platform():
    """Return 'darwin', 'linux', 'win32', or whatever else sys.platform says."""
    return 'linux' if sys.platform.startswith('linux') else sys.platform

def _run_quiet(cmd, env=None):
    """Run a helper command, hiding its output. Returns True if it succeeded."""
    try:
        result = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                env=env, timeout=30, check=False)
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False

def play_sound(kind):
    """Play the native sound for this alert kind once. Falls back to the terminal bell."""
    platform = _platform()
    name = ALERTS[kind].get(platform)
    played = False

    if platform == 'darwin':
        played = _run_quiet(['afplay', f'/System/Library/Sounds/{name}.aiff'])
    elif platform == 'win32':
        try:
            import winsound
            winsound.PlaySound(name, winsound.SND_ALIAS)
            played = True
        except Exception:
            played = False
    elif platform == 'linux':
        path = f'/usr/share/sounds/freedesktop/stereo/{name}.oga'
        for player in ('paplay', 'pw-play'):
            if os.path.exists(path) and shutil.which(player):
                played = _run_quiet([player, path])
                break

    if not played:
        print('\a', end='', flush=True)

def speak(text):
    """Speak text aloud with the platform's text-to-speech, if available."""
    platform = _platform()
    if platform == 'darwin':
        _run_quiet(['say', text])
    elif platform == 'win32':
        # Pass the text through an environment variable so quotes can't break the command.
        script = ("Add-Type -AssemblyName System.Speech; "
                  "(New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak($env:CM_SPEAK_TEXT)")
        _run_quiet(['powershell', '-NoProfile', '-Command', script],
                   env={**os.environ, 'CM_SPEAK_TEXT': text})
    elif platform == 'linux':
        if shutil.which('spd-say'):
            _run_quiet(['spd-say', '--wait', text])
        elif shutil.which('espeak'):
            _run_quiet(['espeak', text])

def desktop_notify(title, message):
    """Show a desktop notification (macOS and Linux; Windows gets sound and speech only)."""
    platform = _platform()
    if platform == 'darwin':
        # Title and message go in as argv, not pasted into the AppleScript source.
        _run_quiet(['osascript',
                    '-e', 'on run argv',
                    '-e', 'display notification (item 2 of argv) with title (item 1 of argv)',
                    '-e', 'end run',
                    title, message])
    elif platform == 'linux' and shutil.which('notify-send'):
        _run_quiet(['notify-send', '--urgency=critical', title, message])

def _alert_sequence(kind, message):
    """Notification, repeated sound, then spoken message."""
    desktop_notify(ALERTS[kind]['title'], message)
    for i in range(ALERTS[kind]['repeat']):
        play_sound(kind)
        if i < ALERTS[kind]['repeat'] - 1:
            time.sleep(0.3)
    speak(message)

def alert(kind, message, sound_enabled, wait=False):
    """Print a banner, then fire desktop/sound/speech alerts.

    Alerts run in a background (non-daemon) thread so a found spot goes to the
    cart immediately instead of waiting for the sounds to finish. The script
    still waits for the thread before exiting.
    """
    color = YELLOW if kind == 'action' else GREEN
    print(f"\n{'=' * 60}\n{color}{ALERTS[kind]['title'].upper()}  {message}{RESET}\n{'=' * 60}\n")
    if not sound_enabled:
        return
    worker = threading.Thread(target=_alert_sequence, args=(kind, message))
    worker.start()
    if wait:
        worker.join()

def test_sound():
    """Play every alert kind once so the user can confirm sound works on this machine."""
    print(f"Testing alerts on platform '{_platform()}'...")
    alert('found', "Parking found! Spot available for 2026-01-15", True, wait=True)
    alert('success', "Checkout complete! Parking reserved for 2026-01-15", True, wait=True)
    alert('action', "Action needed! Complete checkout manually!", True, wait=True)
    print("Sound test complete. If you heard nothing but beeps, see the README for optional Linux packages.")

def get_credentials_from_op(item_name):
    """Retrieve username and password from the 1Password CLI.

    One op call for both fields, so 1Password asks for approval once.
    op 2.x returns a placeholder for concealed fields unless --reveal is passed.
    """
    try:
        output = subprocess.check_output(
            ["op", "item", "get", item_name, "--fields", "username,password", "--reveal", "--format", "json"],
            text=True)
        fields = {field.get('id'): field.get('value') for field in json.loads(output)}
        username, password = fields.get('username'), fields.get('password')
    except (subprocess.CalledProcessError, FileNotFoundError, ValueError, AttributeError) as e:
        print(f"{RED}Error retrieving credentials from 1Password: {e}{RESET}")
        print(f"{RED}If you dismissed the 1Password approval prompt, just run the script again.{RESET}")
        sys.exit(1)
    if not username or not password:
        print(f"{RED}1Password item '{item_name}' is missing a username or password field.{RESET}")
        sys.exit(1)
    return username, password

def resolve_credentials(args):
    """Pick credentials from the first source that's set. Returns (username, password) or (None, None).

    1. --op-item                         (1Password item name)
    2. --username and --password
    3. CRYSTAL_OP_ITEM                   (1Password item name from the environment)
    4. CRYSTAL_USERNAME and CRYSTAL_PASSWORD
    """
    if args.op_item:
        print(f"Using credentials from 1Password item '{args.op_item}' (--op-item).")
        return get_credentials_from_op(args.op_item)
    if args.username and args.password:
        print("Using credentials from --username/--password.")
        return args.username, args.password

    env_item = os.environ.get('CRYSTAL_OP_ITEM')
    if env_item:
        print(f"Using credentials from 1Password item '{env_item}' (CRYSTAL_OP_ITEM).")
        return get_credentials_from_op(env_item)
    env_user, env_pass = os.environ.get('CRYSTAL_USERNAME'), os.environ.get('CRYSTAL_PASSWORD')
    if env_user and env_pass:
        print("Using credentials from CRYSTAL_USERNAME/CRYSTAL_PASSWORD.")
        return env_user, env_pass

    if args.username or args.password or env_user or env_pass:
        print(f"{YELLOW}Warning: only one of username/password was provided; ignoring it.{RESET}")
    return None, None

def _xhr_headers(referer):
    """Headers the site's own jQuery calls send. The API rejects requests without them."""
    return {
        'Referer': referer,
        'Origin': BASE_URL,
        'X-Requested-With': 'XMLHttpRequest',
        'Accept': 'application/json, text/javascript, */*; q=0.01',
    }

def login(session, username, password):
    """Log in the way the site's login form does: POST login/pwd to /api/."""
    print(f"Logging in as {username}...")
    try:
        session.get(LOGIN_URL)  # picks up the PHPSESSID cookie
        response = session.post(API_URL, data={'login': username, 'pwd': password},
                                headers=_xhr_headers(LOGIN_URL))
        data = response.json()
    except ValueError:
        print(f"{RED}Login API returned non-JSON (HTTP {response.status_code}): {response.text[:100]}{RESET}")
        return False
    except requests.RequestException as e:
        print(f"{RED}Error during login request: {e}{RESET}")
        return False

    if data.get('status') == 'ok':
        print(f"{GREEN}Login successful.{RESET}")
        return True
    print(f"{RED}Login failed: {data.get('msg') or data.get('status') or 'Unknown error'}{RESET}")
    return False

def cart_count(session):
    """Number of items in the cart, per the site's own cart badge API (None if unknown)."""
    try:
        data = session.get(f"{API_URL}?cart-cnt=1", headers=_xhr_headers(CART_URL)).json()
        return int(data.get('cnt', data.get('count', 0)))
    except (requests.RequestException, ValueError, TypeError, AttributeError):
        return None

def check_availability(session, start_date, end_date, target_dates=None):
    """Check for availability between start_date and end_date.
    
    If target_dates is provided (set of strings), only accept availability on those specific days.
    """
    params = {
        'rettype': 'collective',
        'start': start_date,
        'end': end_date
    }
    
    # Since the 2026 site update, /events/ only answers requests that look like
    # the calendar page's own AJAX call. Without these it returns 403 "blocked".
    headers = {
        'Referer': BASE_URL + '/',
        'X-Requested-With': 'XMLHttpRequest',
        'Accept': 'application/json, text/javascript, */*; q=0.01',
    }

    try:
        response = session.get(EVENTS_URL, params=params, headers=headers)

        # Stop with a clear message instead of looping on silent 403s.
        if response.status_code == 403:
            try:
                body = response.json()
            except ValueError:
                body = {}
            if body.get('status') == 'blocked':
                print(f"{RED}Blocked by the parking site: {body.get('msg', '')}{RESET}")
                print(f"{RED}Automated checks are being refused. Book manually at {BASE_URL}{RESET}")
                sys.exit(2)

        response.raise_for_status()
        events = response.json()

        if not events:
            print(f"{YELLOW}No parking dates returned for {start_date} to {end_date} (not yet released?).{RESET}")

        for event in events:
            # event['start'] is like "2025-12-23T00:00:00-08:00"
            event_date = event['start'][:10]
            
            # Filter if specific targets requested
            if target_dates and event_date not in target_dates:
                continue

            if event['id']: # Ensure valid event
                if event.get('className') == 'fc-available':
                    print(f"{GREEN}FOUND AVAILABILITY for {event_date}: {event['title']}{RESET}")
                    return event['id'], event_date, event.get('title', 'Parking'), event.get('amountDisplay', '')
                else:
                    # Optional: Verify if we want to print every single unavailable date in the range
                    # It might be spammy for a whole week. Let's just print it.
                    print(f"{RED}Date {event_date} status: {event.get('className')} ({event['title']}){RESET}")
    
    except Exception as e:
        print(f"Error fetching events: {e}")
        return None, None, None, None

    return None, None, None, None

def add_to_cart(session, event_id):
    """Add the event to the cart. Returns 'ok', 'captcha' or 'failed'."""
    print(f"Adding event {event_id} to cart...")
    try:
        response = session.get(API_URL, params={'add2cart': event_id, 'type': 'car'},
                               headers=_xhr_headers(BASE_URL + '/'))
        data = response.json()
    except ValueError:
        print(f"{RED}Add-to-cart returned non-JSON (HTTP {response.status_code}): {response.text[:200]}{RESET}")
        return 'failed'
    except requests.RequestException as e:
        print(f"{RED}Error adding to cart: {e}{RESET}")
        return 'failed'

    status = data.get('status')
    if status == 'ok':
        print(f"{GREEN}Added to cart (cart now has {data.get('cnt', '?')} item(s)).{RESET}")
        return 'ok'
    if status == 'captcha':
        # The site wants a human to solve a CAPTCHA. Don't try to get around it.
        print(f"{YELLOW}The site asked for a CAPTCHA before adding to cart.{RESET}")
        return 'captcha'
    print(f"{RED}Add-to-cart failed: {data.get('msg') or status}{RESET}")
    return 'failed'

def price_label_is_paid(price_label):
    """True when the calendar price plainly requires payment ("$10.00"), False when it
    is free or could be free ("FREE", "FREE/$10.00"). Unknown (empty) counts as paid."""
    label = (price_label or '').upper()
    return 'FREE' not in label

def read_cart(session):
    """Return (total, extra_fields) from the cart page, or (None, None) if it can't be read.

    total: sum of each cart row's data-amt (what the site's updateCartTotal() adds up).
    extra_fields: {(cart_id, field): value} for any additional-info inputs the cart asks for.
    """
    try:
        html = session.get(CART_URL).text
    except requests.RequestException as e:
        print(f"{RED}Could not load cart: {e}{RESET}")
        return None, None
    row_tags = re.findall(r'<[^>]*\bremove-pass\b[^>]*>', html)
    amounts = []
    for tag in row_tags:
        match = re.search(r'data-amt="([^"]*)"', tag)
        try:
            amounts.append(float(match.group(1)))
        except (AttributeError, ValueError):
            print(f"{RED}A cart row has no readable price.{RESET}")
            return None, None
    if not amounts:
        print(f"{RED}Cart has no items (or its layout changed).{RESET}")
        return None, None
    extra = {}
    for tag in re.findall(r'<[^>]*\baddnlinfo\b[^>]*>', html):
        cart_id = re.search(r'data-id="([^"]*)"', tag)
        field = re.search(r'data-fld="([^"]*)"', tag)
        value = re.search(r'value="([^"]*)"', tag)
        if cart_id and field:
            extra[(cart_id.group(1), field.group(1))] = value.group(1) if value else ''
    return sum(amounts), extra

def pick_vehicle(session, vehicle_id):
    """Use --vehicle-id if given, else the account's only vehicle. Returns an id string or None."""
    if vehicle_id:
        return str(vehicle_id)
    try:
        vehicles = session.get(f"{API_URL}?vehicles=1", headers=_xhr_headers(CART_URL)).json().get('data') or []
    except (requests.RequestException, ValueError, AttributeError):
        vehicles = []
    if len(vehicles) == 1:
        vehicle = vehicles[0]
        print(f"Using your only vehicle: {vehicle.get('year')} {vehicle.get('make')} {vehicle.get('model')} (ID {vehicle.get('id')})")
        return str(vehicle.get('id'))
    print(f"{YELLOW}Found {len(vehicles)} vehicles on the account; pass --vehicle-id to choose one.{RESET}")
    return None

def checkout_free(session, vehicle_id, debug=False):
    """Check out a $0.00 cart the way the cart page's Checkout button does.

    Only the zero-total endpoint is ever called; this script has no payment code.
    Returns the confirmation URL on success, None otherwise. X-CM-Automation is sent
    as '1', the value the site's own page sends for automated (webdriver) browsers.
    """
    try:
        start = session.get(f"{CART_URL}?start_tran=1", headers=_xhr_headers(CART_URL)).json()
    except (requests.RequestException, ValueError) as e:
        print(f"{RED}Could not start the checkout transaction: {e}{RESET}")
        return None
    if start.get('status') == 'failed':
        print(f"{RED}Checkout start refused: {start.get('msg')}{RESET}")
        return None

    params = {'checkout': 'zero-total', 'plate': vehicle_id}
    headers = {**_xhr_headers(CART_URL),
               'X-CM-Checkout': start.get('freeTicket') or '',
               'X-CM-Automation': '1'}
    try:
        response = session.get(API_URL, params=params, headers=headers)
        if debug:
            with open("debug_checkout_response.txt", "w") as f:
                f.write(f"Status: {response.status_code}\nContent:\n{response.text}")
        data = response.json()
    except ValueError:
        print(f"{RED}Checkout returned non-JSON (HTTP {response.status_code}): {response.text[:200]}{RESET}")
        return None
    except requests.RequestException as e:
        print(f"{RED}Error submitting checkout: {e}{RESET}")
        return None

    if data.get('status') != 'ok':
        print(f"{RED}Checkout refused (HTTP {response.status_code}): {data.get('msg') or data.get('status')}{RESET}")
        return None
    return f"{BASE_URL}/purchases/?complete={start.get('willcomplete', '')}"

def try_free_checkout(session, found_date, price_label, vehicle_id, sound_enabled, debug=False):
    """Check out automatically ONLY when every free-check passes. Returns True if booked.

    Payment guard (any doubt -> stop and open the cart in the browser):
      1. The calendar price must be free or possibly free ("FREE", "FREE/$10.00").
      2. The cart, read right before checkout, must total exactly $0.00.
      3. Only the zero-total endpoint is called; there is no payment code path.
    """
    if price_label_is_paid(price_label):
        print(f"{YELLOW}PAYMENT GUARD: calendar price is '{price_label}'. Not checking out.{RESET}")
        hand_off_checkout(found_date, sound_enabled)
        return False
    total, extra = read_cart(session)
    if total is None or total != 0:
        shown = 'unreadable' if total is None else f"${total:.2f}"
        print(f"{YELLOW}PAYMENT GUARD: cart total is {shown}, not exactly $0.00. Not checking out.{RESET}")
        hand_off_checkout(found_date, sound_enabled)
        return False
    if extra:
        print(f"{YELLOW}The cart asks for extra details ({', '.join(f for _, f in extra)}). Leaving checkout to you.{RESET}")
        hand_off_checkout(found_date, sound_enabled)
        return False
    vehicle = pick_vehicle(session, vehicle_id)
    if not vehicle:
        hand_off_checkout(found_date, sound_enabled)
        return False

    print(f"Cart total is $0.00. Checking out with vehicle {vehicle}...")
    confirmation = checkout_free(session, vehicle, debug)
    if not confirmation:
        hand_off_checkout(found_date, sound_enabled)
        return False
    print(f"{GREEN}RESERVATION COMPLETE for {found_date}!{RESET}\nConfirmation: {confirmation}")
    alert('success', f"Checkout complete! Parking reserved for {found_date}", sound_enabled)
    return True

def open_in_browser(url):
    """Open url in the user's default browser; always print it too, in case nothing opens."""
    print(f"Opening in your browser: {url}")
    try:
        webbrowser.open(url)
    except Exception:
        pass

def prepare_browser_login():
    """Open the login page in the user's browser at startup.

    The script's own login can't be shared with the browser, and the site always sends
    you to /cart after logging in. Logging in now, while the script polls, means the
    later handoffs (calendar or cart) open already signed in.
    """
    print(f"{YELLOW}Log in to the parking site in the browser window that just opened (once is enough). "
          f"Later handoffs will then open already signed in.{RESET}")
    # #signin makes the page open the Returning Users form directly (skips the Welcome screen).
    open_in_browser(LOGIN_URL + '#signin')

# --- Firefox session sharing ---------------------------------------------------
# Firefox keeps the site's PHPSESSID (a session cookie) only in memory and in its
# session-restore file, sessionstore-backups/recovery.jsonlz4 (rewritten every ~15s).
# Reading it lets the script share the browser's login, so handoffs open signed in
# and the script's polling keeps that login from idling out.
FIREFOX_SESSION_HOST = 'parking.crystalmountainresort.com'

def _firefox_roots():
    home = os.path.expanduser('~')
    roots = [os.path.join(home, '.mozilla', 'firefox'),
             os.path.join(home, 'snap', 'firefox', 'common', '.mozilla', 'firefox'),
             os.path.join(home, '.var', 'app', 'org.mozilla.firefox', '.mozilla', 'firefox'),
             os.path.join(home, 'Library', 'Application Support', 'Firefox')]
    if os.environ.get('APPDATA'):
        roots.append(os.path.join(os.environ['APPDATA'], 'Mozilla', 'Firefox'))
    return roots

def find_firefox_profile():
    """Return the profile Firefox launches by default (or CRYSTAL_FIREFOX_PROFILE), or None."""
    override = os.environ.get('CRYSTAL_FIREFOX_PROFILE')
    if override:
        return override if os.path.isdir(override) else None
    for root in _firefox_roots():
        ini_path = os.path.join(root, 'profiles.ini')
        if not os.path.exists(ini_path):
            continue
        ini = configparser.ConfigParser()
        ini.read(ini_path)
        # [Install...] Default= is the profile this Firefox install actually uses.
        candidates = [ini[s].get('Default') for s in ini.sections() if s.startswith('Install')]
        candidates += [ini[s].get('Path') for s in ini.sections()
                       if s.startswith('Profile') and ini[s].get('Default') == '1']
        for path in candidates:
            if path:
                full = path if os.path.isabs(path) else os.path.join(root, path)
                if os.path.isdir(full):
                    return full
    return None

def _lz4_block_decompress(src, size):
    """Minimal LZ4 block decoder (Firefox's mozlz4 files are one LZ4 block)."""
    dst, i = bytearray(), 0
    while i < len(src):
        token = src[i]; i += 1
        literal_len = token >> 4
        if literal_len == 15:
            while True:
                extra = src[i]; i += 1; literal_len += extra
                if extra != 255:
                    break
        dst += src[i:i + literal_len]; i += literal_len
        if i >= len(src):
            break
        offset = src[i] | (src[i + 1] << 8); i += 2
        match_len = token & 15
        if match_len == 15:
            while True:
                extra = src[i]; i += 1; match_len += extra
                if extra != 255:
                    break
        match_len += 4
        start = len(dst) - offset
        for k in range(match_len):
            dst.append(dst[start + k])
    return bytes(dst[:size])

def read_firefox_session_id(profile):
    """Return (PHPSESSID or None, reason). Only this site's cookie is extracted."""
    store = os.path.join(profile, 'sessionstore-backups', 'recovery.jsonlz4')
    if not os.path.exists(store):
        return None, "Firefox's session file wasn't found (is Firefox running?)"
    try:
        with open(store, 'rb') as f:
            data = f.read()
        if data[:8] != b'mozLz40\0':
            return None, "Firefox's session file is in an unexpected format"
        session = json.loads(_lz4_block_decompress(data[12:], int.from_bytes(data[8:12], 'little')))
    except (OSError, ValueError, IndexError) as e:
        return None, f"couldn't read Firefox's session file ({e.__class__.__name__})"
    for cookie in session.get('cookies', []):
        if cookie.get('host', '').lstrip('.') == FIREFOX_SESSION_HOST and cookie.get('name') == 'PHPSESSID':
            return cookie.get('value'), 'ok'
    return None, 'Firefox has no session cookie for the parking site (not signed in there?)'

def session_logged_in(session):
    """True when the site's vehicles API answers 'ok' (it answers 'Unknown' when logged out)."""
    try:
        data = session.get(f"{API_URL}?vehicles=1", headers=_xhr_headers(BASE_URL + '/my-vehicles/')).json()
        return data.get('status') == 'ok'
    except (requests.RequestException, ValueError, AttributeError):
        return False

def adopt_firefox_session(session):
    """Point the script's session at Firefox's login if it's logged in. Returns (ok, reason)."""
    profile = find_firefox_profile()
    if not profile:
        return False, 'no Firefox profile found (set CRYSTAL_FIREFOX_PROFILE to its folder)'
    session_id, reason = read_firefox_session_id(profile)
    if not session_id:
        return False, reason
    trial = requests.Session()
    trial.headers.update(session.headers)
    trial.cookies.set('PHPSESSID', session_id, domain=FIREFOX_SESSION_HOST)
    if not session_logged_in(trial):
        return False, "Firefox's parking-site session isn't logged in (signed out or expired)"
    session.cookies.clear()
    session.cookies.set('PHPSESSID', session_id, domain=FIREFOX_SESSION_HOST)
    return True, 'ok'

def firefox_login_banner(detected, reason=''):
    """Loud, unmistakable status line for the Firefox login."""
    line = '!' * 70
    if detected:
        print(f"\n{GREEN}{'=' * 70}\nFIREFOX LOGIN DETECTED - sharing your browser's session.\n"
              f"Handoffs will open in Firefox already signed in.\n{'=' * 70}{RESET}\n")
    else:
        print(f"\n{RED}{line}\nFIREFOX LOGIN NOT DETECTED: {reason}\n"
              f"Sign in at {LOGIN_URL}#signin in Firefox. The script keeps checking and\n"
              f"switches to your Firefox login as soon as it appears.\n{line}{RESET}\n")

def hand_off_add_to_cart(found_date, sound_enabled):
    """The site wants a CAPTCHA: alert the user and open the calendar so they can grab the spot."""
    alert('action', f"Parking for {found_date} is open but needs a CAPTCHA. Add it to your cart at {BASE_URL}/",
          sound_enabled)
    open_in_browser(BASE_URL + '/')

def hand_off_checkout(found_date, sound_enabled):
    """Open the cart in the user's browser so they can finish checkout.

    The site's checkout sends an X-CM-Automation header so it can detect automated
    checkouts, and paid spots go through Square's card form. Checkout is left to a person.
    """
    message = f"Parking for {found_date} is in your cart. Complete checkout at {CART_URL}"
    alert('action', message, sound_enabled)
    print(f"{YELLOW}Sign in as the same account in your browser if prompted, select your "
          f"vehicle, and check out. Cart holds expire after about 10 minutes.{RESET}")
    open_in_browser(CART_URL)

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
       
       python3 crystal_parking_reservation.py --op-item "crystal parking" --loop --loop-until-found

    3. Auto-Checkout Mode (--auto-checkout):
       Adds to cart, then checks out automatically ONLY for free ($0.00) spots.
       Payment guard: if the calendar price is paid, or the cart total is not
       exactly $0.00 (or can't be read), it ALWAYS stops and opens /cart/ in your
       browser. The script has no payment code. It identifies itself to the site
       as automated (X-CM-Automation: 1), so the site may refuse; you get the
       handoff then too.

       python3 crystal_parking_reservation.py --op-item "crystal parking" --loop --auto-checkout

Date Selection Examples:
    # A. Single specific date
    python3 crystal_parking_reservation.py --date 2025-12-24 --loop

    # B. List of specific dates (comma-separated)
    python3 crystal_parking_reservation.py --date 2025-12-24,2025-12-26 --loop

    # C. Range of dates (hyphen-separated)
    python3 crystal_parking_reservation.py --date 2025-12-24-2025-12-28 --loop

Sound Alerts (macOS, Windows, Linux):
    --sound / --no-sound    Desktop notification, sound and speech when a spot opens (default: on)
    --test-sound            Play every alert once and exit
"""
    parser = argparse.ArgumentParser(
        description="Crystal Mountain Parking Reserver",
        epilog=epilog_text,
        formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--date", help="Date specific (YYYY-MM-DD), list (YYYY-MM-DD,YYYY-MM-DD), or range (YYYY-MM-DD-YYYY-MM-DD). Must be within next 7 days.")
    parser.add_argument("--op-item", help="Name of the 1Password item containing credentials (or set CRYSTAL_OP_ITEM)")
    parser.add_argument("--username", help="Direct username input (or set CRYSTAL_USERNAME)")
    parser.add_argument("--password", help="Direct password input; visible in ps/shell history, prefer CRYSTAL_PASSWORD")
    parser.add_argument("--vehicle-id", help="Vehicle ID for --auto-checkout (default: your only vehicle)")
    parser.add_argument("--loop", action="store_true", help="Loop continuously (Monitor Mode)")
    parser.add_argument("--loop-until-found", action="store_true", help="Stop looping once a spot is secured (Add to Cart)")
    parser.add_argument("--auto-checkout", action="store_true", help="Check out automatically ONLY for $0.00 spots; paid spots always open in your browser (implies --loop-until-found)")
    parser.add_argument("--interval", type=int, default=60, help="Seconds between checks (Default: 60)")
    parser.add_argument("--debug", action="store_true", help="Save debug HTML/Responses to file on failure")
    parser.add_argument("--sound", action=argparse.BooleanOptionalAction, default=True,
                        help="Desktop notification, sound and speech alerts (default: on; disable with --no-sound)")
    parser.add_argument("--test-sound", action="store_true", help="Play every alert once and exit")
    parser.add_argument("--firefox-session", action=argparse.BooleanOptionalAction, default=True,
                        help="With --loop-until-found/--auto-checkout, share your logged-in Firefox session "
                             "(default: on; disable with --no-firefox-session)")
    parser.add_argument("--browser-login", action=argparse.BooleanOptionalAction, default=True,
                        help="With --loop-until-found/--auto-checkout, open the login page in your browser at startup "
                             "so later handoffs open signed in (default: on; disable with --no-browser-login)")

    args = parser.parse_args()

    if args.test_sound:
        test_sound()
        sys.exit(0)

    if args.auto_checkout:
        print("Auto-checkout: ON for $0.00 spots only. Paid spots always stop and open in your browser.")
        args.loop_until_found = True

    print(f"Sound alerts: {'ON' if args.sound else 'OFF'} (platform: {_platform()})")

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
                    # The site's booking window edge moves (the default range below already
                    # reaches today+8), so warn and keep polling instead of refusing the date.
                    print(f"{YELLOW}Warning: {d_str} is past today+7 ({max_allowed_date}). "
                          f"It may not be released yet; checking anyway.{RESET}")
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
    strict_mode = args.loop_until_found
    
    session_valid = False
    using_firefox = False

    # 0. Share the logged-in Firefox session, so handoffs open signed in.
    if strict_mode and args.firefox_session:
        using_firefox, reason = adopt_firefox_session(session)
        firefox_login_banner(using_firefox, reason)
        if using_firefox:
            session_valid = True
        elif args.browser_login:
            prepare_browser_login()
    elif strict_mode and args.browser_login:
        prepare_browser_login()

    # No credentials is fine here: the saved-cookie / PHPSESSID fallback below still applies.
    username, password = (None, None) if session_valid else resolve_credentials(args)
    
    # 1. Try Login if creds provided
    if username and password:
        if login(session, username, password):
            session_valid = True
    
    # 2. If not logged in, try loading cookies
    if not session_valid and not (strict_mode and args.firefox_session):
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
    #    (unless we're waiting for a Firefox login, which the loop below picks up).
    if not session_valid:
        if strict_mode and args.firefox_session:
            print(f"{YELLOW}No script login either. Polling continues; it will use your Firefox "
                  f"login as soon as you sign in.{RESET}")
        elif strict_mode:
            print(f"{RED}Authentication required for --loop-until-found.{RESET}")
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

    check_count = 0
    while True:
        check_count += 1
        if strict_mode and args.firefox_session:
            if not using_firefox:
                adopted, _ = adopt_firefox_session(session)
                if adopted:
                    using_firefox = session_valid = True
                    firefox_login_banner(True)
            elif check_count % 15 == 0 and not session_logged_in(session):
                using_firefox = False
                firefox_login_banner(False, "Firefox's login was lost (signed out or expired)")
                adopted, reason = adopt_firefox_session(session)
                if adopted:
                    using_firefox = True
                    firefox_login_banner(True)
        print(f"\n[Check #{check_count}] Checking availability for {start_date} to {end_date} at {datetime.now().strftime('%H:%M:%S')}...")
        event_id, found_date, event_title, price_label = check_availability(session, start_date, end_date, target_dates)
        
        if event_id:
            print(f"{GREEN}Availability Found!{RESET}")
            alert('found', f"Parking found! Spot available for {found_date} ({event_title})", args.sound)
            
            # Action Logic
            if args.loop_until_found and not session_valid:
                print(f"{RED}Not logged in (no Firefox or script login), so the script can't add it to your cart.{RESET}")
                hand_off_add_to_cart(found_date, args.sound)
                sys.exit(3)
            if args.loop_until_found:
                result = add_to_cart(session, event_id)
                if result == 'ok':
                    print(f"\n!!! ITEM ADDED TO CART !!!\nHeld spot for date: {found_date}")
                    if args.auto_checkout and try_free_checkout(session, found_date, price_label,
                                                                args.vehicle_id, args.sound, args.debug):
                        break
                    if not args.auto_checkout:
                        hand_off_checkout(found_date, args.sound)
                    print(f"{GREEN}Spot held. Stopping loop; finish checkout in your browser.{RESET}")
                    break
                if result == 'captcha':
                    hand_off_add_to_cart(found_date, args.sound)
                    sys.exit(3)
                # 'failed' (e.g. it sold out between the check and the add): keep looping.
            else:
                 # Monitor Mode
                 print(f"Monitor Mode: Spot found but not taking action. Use --loop-until-found to secure it.")

        if not args.loop:
            break
            
        time.sleep(args.interval)

if __name__ == "__main__":
    main()
