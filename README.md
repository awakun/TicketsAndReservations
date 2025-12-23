# Crystal Mountain Parking Reservation Tools

This repository contains tools to automate the process of finding and reserving parking spots at Crystal Mountain Resort.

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

---

### 2. `crystal_parking_browser.py` (Experimental)
A browser-based automation tool using Playwright. 

> **🚧 UNDER CONSTRUCTION 🚧**
> This script is currently in development. It launches a real browser (headless or visible) to navigate the site. It is more robust against anti-bot measures but heavier to run.

#### Usage
```bash
python3 crystal_parking_browser.py --username "user" --password "pass" --loop
```

## Installation
1. Install Python 3.
2. Install dependencies:
   ```bash
   pip install requests playwright
   playwright install chromium
   ```
