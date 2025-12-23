import asyncio
import argparse
import subprocess
import sys
import json
from datetime import datetime, timedelta
from playwright.async_api import async_playwright

# Constants
BASE_URL = "https://parking.crystalmountainresort.com"
LOGIN_URL = f"{BASE_URL}/login/"
EVENTS_URL = f"{BASE_URL}/events/"
CART_URL = f"{BASE_URL}/cart/"

# ANSI Colors
GREEN = '\033[92m'
RED = '\033[91m'
RESET = '\033[0m'

def get_credentials_from_op(item_name):
    """Retrieve username and password from 1Password CLI."""
    try:
        username = subprocess.check_output(
            ["op", "item", "get", item_name, "--fields", "username"], text=True
        ).strip()
        password = subprocess.check_output(
            ["op", "item", "get", item_name, "--fields", "password", "--reveal"], text=True
        ).strip()
        return username, password
    except subprocess.CalledProcessError as e:
        print(f"Error retrieving credentials from 1Password: {e}")
        sys.exit(1)

async def check_availability(context, start_date, end_date):
    """Check availability using the browser context's API fetch."""
    params = {
        'rettype': 'collective',
        'start': start_date,
        'end': end_date
    }
    
    try:
        # Use the browser context to make the request (inherits cookies automatically)
        page = await context.new_page()
        response = await page.request.get(EVENTS_URL, params=params)
        
        if response.status != 200:
            print(f"Error fetching events: {response.status}")
            await page.close()
            return None, None
            
        data = await response.json()
        await page.close()
        
        for event in data:
            if event.get('className') == 'fc-available':
                event_date = event['start'][:10]
                print(f"{GREEN}FOUND AVAILABILITY for {event_date}: {event['title']}{RESET}")
                return event['id'], event_date
            else:
                # Debug print
                pass 
                
        print(f"[{datetime.now().strftime('%H:%M:%S')}] No spots for {start_date} yet...")
        return None, None
        
    except Exception as e:
        print(f"Error checking availability: {e}")
        return None, None

async def main():
    parser = argparse.ArgumentParser(description="Crystal Parking Browser Automation")
    parser.add_argument("--op-item", help="1Password Item")
    parser.add_argument("--date", help="Date (YYYY-MM-DD)")
    parser.add_argument("--vehicle-id", help="Vehicle ID")
    parser.add_argument("--loop", action="store_true")
    parser.add_argument("--interval", type=int, default=15)
    parser.add_argument("--headless", action="store_true", help="Run headless")
    
    args = parser.parse_args()
    
    # Credentials
    if args.op_item:
        username, password = get_credentials_from_op(args.op_item)
    else:
        username = input("Username: ")
        password = input("Password: ")

    async with async_playwright() as p:
        # Launch Browser
        # headless=False by default so user can see it working? Or args.headless?
        # User asked for a mechanism that WORKS. Headless is usually preferred for bots, 
        # but headed is better for debugging. Let's default to Headless=False (Visible) 
        # unless specified, so they can trust it.
        # Actually, let's reverse that. Default to Visible so they see it login.
        browser = await p.chromium.launch(headless=args.headless)
        context = await browser.new_context()
        page = await context.new_page()
        
        # 1. Login
        print("Navigating to login...")
        await page.goto(LOGIN_URL)
        
        # Fill login form
        # Selectors based on site analysis
        try:
            await page.fill('input[name="login"]', username)
            await page.fill('input[name="pwd"]', password)
            await page.click('button:has-text("Sign In")') # Or generic submit
        except:
             # Try finding by placeholder or just tab order
             await page.get_by_placeholder("Username").fill(username)
             await page.get_by_placeholder("Password").fill(password)
             await page.get_by_role("button", name="Sign In").click()
        
        # Wait for login success
        # Check for 'My Account' or 'Sign Out'
        try:
            await page.wait_for_url("**/my-account**", timeout=10000)
            print("Login successful!")
        except:
            # Maybe it redirected to Home?
            if "login" not in page.url:
                print("Login likely successful (URL changed)")
            else:
                print("Login might have failed. Checking...")
        
        # 2. Main Loop
        start_date = args.date if args.date else datetime.now().strftime("%Y-%m-%d")
        end_date = (datetime.strptime(start_date, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
        
        while True:
            event_id, event_date = await check_availability(context, start_date, end_date)
            
            if event_id:
                print("Adding to cart...")
                # We can use the API via the page request OR navigate.
                # Navigate is safer (mimics user).
                # But API is faster. 
                # Let's use API to add, then Go to Cart.
                
                # /api/?add2cart=34&type=car
                add_resp = await page.request.get(f"{BASE_URL}/api/?add2cart={event_id}&type=car")
                
                print("Navigating to Cart...")
                await page.goto(CART_URL)
                
                # Check for "Free" vs "Paid"
                content = await page.content()
                if "$0.00" in content or "0.00" in content:
                    print("Price is Free. Attempting Auto-Checkout...")
                    if args.vehicle_id:
                        # Find checkout button or use API
                        api_checkout = await page.request.get(f"{BASE_URL}/api/?checkout=zero-total&plate={args.vehicle_id}")
                        res_json = await api_checkout.json()
                        if res_json.get('status') == 'ok':
                            print(f"{GREEN}RESERVATION COMPLETE!{RESET}")
                            break
                        else:
                            print(f"{RED}Checkout API failed: {res_json}{RESET}")
                
                else:
                    print(f"{RED}Item costs money. Taking you to the cart page to pay.{RESET}")
                    # If headless, we can't show them.
                    if args.headless:
                        print("Script is headless. Go to the website manually!")
                    else:
                        print("Please finish payment in the browser window.")
                        await asyncio.sleep(300) # Give them time
                
                break
            
            if not args.loop:
                break
                
            await asyncio.sleep(args.interval)
            
        await browser.close()

if __name__ == "__main__":
    asyncio.run(main())
