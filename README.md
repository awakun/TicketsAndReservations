# Crystal Mountain Parking Reservation Tools

This repository contains tools to automate the process of finding and reserving parking spots at Crystal Mountain Resort: a Python script that works over plain HTTP, and a Tampermonkey userscript that runs in your browser.

## Scripts

### 1. `crystal_parking_reservation.py` (Recommended)
This is the primary, lightweight script that uses direct HTTP requests to check for availability and reserve spots.

#### Features
- **Monitor Mode**: Watch for opening spots without needing to log in.
- **Add-to-Cart Mode**: Automatically add a spot to your cart when found.
- **Auto-Checkout**: Attempt to complete the reservation automatically (Free/Zero-dollar reservations only).
- **Flexible Auth**: Supports 1Password CLI, direct credentials, or session cookie fallback.

#### Usage

**1. Monitor Mode (Default)**
Checks for availability. No authentication required (though recommended).
```bash
python3 crystal_parking_reservation.py --loop
```
*Safe to run 24/7. Will print Found Availability in GREEN when a spot opens.*

**2. Add-to-Cart Mode**
Stops looping once a spot is found and adds it to your cart. **Requires Authentication.**
```bash
python3 crystal_parking_reservation.py --username "me" --password "pw" --vehicle-id 1234 --loop --loop-until-found
```
*Your spot will be reserved in the cart for ~10 minutes. 


**3. Auto-Checkout Mode**
Attempts to fully complete the reservation. **Requires Authentication & Vehicle ID.**
```bash
python3 crystal_parking_reservation.py --op-item "crystal" --vehicle-id 1234 --loop --loop-until-found --auto-checkout
```
*Note: This only works for free parking reservations that do not require payment processing.*

#### Authentication Options
- **Direct**: `--username "user" --password "pass"`
- **1Password**: `--op-item "Item Name"` (Requires `op` CLI installed and signed in)
- **Cookies**: The script will look for `session_cookies.json`. If missing and you are in a mode that needs auth, it will prompt you to paste your `PHPSESSID` cookie.

#### Date Selection
- **Next 7 Days (Default)**: `python3 crystal_parking_reservation.py --loop`
- **Specific Date**: `python3 crystal_parking_reservation.py --date 2025-12-24 --loop`
- **Multiple Dates**: `python3 crystal_parking_reservation.py --date 2025-12-24,2025-12-25 --loop`
- **Range**: `python3 crystal_parking_reservation.py --date 2025-12-24-2025-12-30 --loop`

A date past today+7 gets a warning rather than an error, since the furthest-out day is often the one that was just released.

#### Sound Alerts
When a spot opens up, the script shows a desktop notification, plays a sound and speaks the date. It does the same (with different sounds) when checkout completes or when a spot is in your cart and you need to finish checkout. Alerts are on by default and run in the background, so add-to-cart doesn't wait for them.

- **Disable**: `--no-sound`
- **Test on your machine**: `python3 crystal_parking_reservation.py --test-sound`

| Platform | Notification | Sound | Speech |
|---|---|---|---|
| macOS | `osascript` (built in) | `afplay` (built in) | `say` (built in) |
| Windows | Not supported | `winsound` (built in) | PowerShell `System.Speech` (built in) |
| Linux | `notify-send` (`libnotify-bin`) | `paplay` or `pw-play` with freedesktop sounds (`sound-theme-freedesktop`) | `spd-say` (`speech-dispatcher`) or `espeak` |

Anything that's missing is skipped, and sound falls back to the terminal bell.

#### Troubleshooting
- **`Blocked by the parking site: This request did not come from the parking website...`** (exit code 2): the site tightened its anti-automation checks again. Book manually at https://parking.crystalmountainresort.com/ and open an issue.
- **`/login/` returns "Access not allowed from this network"**: the site blocks some networks (corporate VPNs, for example). Run it from a home connection.

---

### 2. `crystal_parking.user.js` (Tampermonkey, experimental)
A userscript that runs entirely in your own logged-in browser, so there's no login to hand over and nothing to install beyond a browser extension. It saves you from refreshing the calendar all day:

- **Watches** your dates by calling the same availability feed the calendar uses, every 30 seconds. The page itself doesn't refresh while it waits.
- **Adds to cart** when a spot opens. It reloads the calendar once and clicks the day and the spot through the site's own buttons, so your browser solves the site's CAPTCHA as normal.
- **Checks out $0.00 carts** with the vehicle you picked. The checkout identifies itself as automated (`X-CM-Automation: 1`), so the site may refuse it. If it does, or the cart isn't free, the script highlights **Checkout** and alerts you to click it. Paid spots always go to you.

#### Prerequisites
1. A desktop browser: Firefox, Chrome, Edge or Safari.
2. The Tampermonkey extension:
   - **Firefox**: https://addons.mozilla.org/firefox/addon/tampermonkey/
   - **Chrome / Edge**: https://www.tampermonkey.net/ (pick your browser). On Chrome 138 and later, also open `chrome://extensions`, click **Details** on Tampermonkey and turn on **Allow User Scripts**. Older Chrome versions need **Developer mode** turned on (top right of `chrome://extensions`) instead.
   - **Safari**: Tampermonkey from the Mac App Store.
3. An account at https://parking.crystalmountainresort.com/ with at least one vehicle under **My Vehicles**.

#### Install
- **From GitHub (easiest)**: open https://raw.githubusercontent.com/awakun/TicketsAndReservations/main/crystal_parking.user.js. Tampermonkey recognizes the `.user.js` file and shows an install page. Click **Install**.
- **From a local copy**: Tampermonkey dashboard → **Utilities** → **Import from file** → `crystal_parking.user.js`. Or **Create a new script**, paste the file's contents and save.

To update, repeat either step and click **Update**. The version number is in the script's `@version` line.

#### Use
1. Log in at https://parking.crystalmountainresort.com/ and stay on the calendar page (Buy Parking).
2. In the **Parking helper** panel (bottom right):
   - Pick a date and click **Add**. Repeat for more dates, or type them as `2026-12-19,2026-12-20`.
   - Pick your **Vehicle**. The list loads from your account.
   - Leave **Check out $0.00 spots for me** on to auto-checkout, or turn it off to finish checkout yourself.
   - Click **Arm**, and allow notifications when the browser asks.
3. Leave the tab open. The panel's status line shows the last check time. When a spot opens, it beeps, shows a notification, adds the spot to your cart and checks out.
4. If it alerts you instead, click **Checkout** yourself. Cart holds expire after about 10 minutes.

After a successful add to cart the script disarms itself, so it won't book twice. Click **Arm** again to watch for more dates.

#### Troubleshooting
- **Vehicle list says "Log in to load your vehicles"**: you're signed out. Log in and reload the page.
- **"went out of stock before checkout"**: someone else got the spot, or the cart hold lapsed. The script goes back to watching.
- **The status line stops updating**: the tab was closed or the computer slept. Reopen the calendar page; the panel remembers your dates and armed state.
- **You get signed out overnight**: the availability checks don't need a login, so the panel keeps looking healthy. Check that you're still signed in before relying on it.
- **Changing the check interval**: edit `POLL_SECONDS` near the top of the script. Please don't go below 30.

### 3. `stevens_pass_parking.user.js` (Tampermonkey, Stevens Pass — experimental)
A userscript for Stevens Pass's **Inflow Parking** reservation portal (`https://reserve.inflowparking.com/qr/parkstevenspass/welcome`, linked from `parkstevenspass.com`).

#### How Stevens Pass Parking Works
- **Peak weekends & holidays**: Reservations are required before 10:00 AM (free and first-come after 10:00 AM and on non-peak weekdays).
- **Reservation types**: Free carpool (4+ people or 1 adult + 2 kids 12 & under), weekly Tuesday free general releases (noon & 7:00 PM PT), and paid advance reservations (~$20). Canceled spots return to inventory up until 7:00 AM the morning of the visit.
- **Platform**: `reserve.inflowparking.com` (React SPA backed by `reserve.prod.inflowservice.com`, AWS Cognito login, and Stripe checkout).

#### Features
- **Watches** your dates via Inflow's `/calendar-availability` and `/calendar-rates` endpoints every 30 seconds, automatically refreshing your browser's Cognito ID token so overnight watching doesn't expire after 1 hour.
- **Filters by spot type** (`Free general only`, `Free carpool`, `Any free ($0.00)`, or `Any available (incl. paid)`) plus an optional rate-name filter so you don't accidentally grab a carpool-only or paid spot you didn't want.
- **Holds & attaches your vehicle**: Calls `/select-rate` to place a timed hold and `/plate` with your chosen saved vehicle plate.
- **Completes $0.00 spots or hands off**: If the cart totals `$0.00`, needs no card/no-show authorization, and **Check out $0.00 spots for me** is on, it navigates to Inflow's `/checkout` route so the site completes the free reservation. Paid spots or spots requiring a card always stop at `/cart/` with an alert so you finish payment in Stripe.

#### Use
1. Install `stevens_pass_parking.user.js` in Tampermonkey.
2. Open https://reserve.inflowparking.com/qr/parkstevenspass/welcome and sign in to your Park Stevens Pass account.
3. In the **Stevens Pass Parking Helper** panel (bottom right), add your dates, pick your **Vehicle** and **Spot type**, and click **Arm**.

---

### 4. `crystal_parking_browser.py` (Experimental)
A browser-based automation tool using Playwright. 

> **🚧 UNDER CONSTRUCTION 🚧**
> This script is currently in development. It launches a real browser (headless or visible) to navigate the site. It is more robust against anti-bot measures but heavier to run.

#### Usage
```bash
python3 crystal_parking_browser.py --username "user" --password "pass" --loop
```

## Installation

### With mise (recommended)
The repo's `mise.toml` pins Python and creates a virtual environment in `.venv` that activates automatically when you `cd` into the repo.
```bash
mise trust
mise install
uv pip install requests
python3 crystal_parking_reservation.py --loop
```

### Without mise
1. Install Python 3.
2. Install dependencies:
   ```bash
   pip install requests playwright
   playwright install chromium
   ```
