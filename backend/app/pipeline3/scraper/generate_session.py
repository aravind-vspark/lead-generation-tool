from playwright.sync_api import sync_playwright
import time
import os
BASE_DIR = os.path.dirname(os.path.dirname(__file__))  # pipeline3 folder
session_path = os.path.join(BASE_DIR, "linkedin_state.json")

with sync_playwright() as p:
    browser = p.chromium.launch(headless=False)

    context = browser.new_context()
    page = context.new_page()

    page.goto("https://www.linkedin.com/login")

    print("\n👉 Login to LinkedIn")
    print("👉 Wait until feed loads completely\n")

    input("Press ENTER only AFTER feed is visible...")

    # 🔥 DO NOT navigate again — LinkedIn already did it
    print("⏳ Stabilizing session...")

    page.wait_for_timeout(8000)

    for _ in range(2):
        page.mouse.wheel(0, 800)
        time.sleep(2)

    context.storage_state(path=session_path)

    print(f"Session saved at: {session_path}")

    browser.close()