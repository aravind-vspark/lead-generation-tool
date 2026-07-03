import os
from playwright.sync_api import sync_playwright

def connect_linkedin_and_save_session(session_path=None):
    """
    Opens a Playwright browser for the user to log in to LinkedIn.
    After successful login, saves the session (cookies, local storage) to the given path.
    """
    if session_path is None:
        base_dir = os.path.dirname(os.path.dirname(__file__))
        session_path = os.path.join(base_dir, "linkedin_state.json")

    print("\nLaunching browser for LinkedIn login...")
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context()
        page = context.new_page()
        page.goto("https://www.linkedin.com/login")
        print("\nPlease log in to LinkedIn in the opened browser window.")
        print("After login, close the browser window to continue.")
        page.wait_for_url("https://www.linkedin.com/feed/*", timeout=0)  # Wait until user lands on feed
        print("\nLogin detected. Saving session...")
        context.storage_state(path=session_path)
        browser.close()
    print(f"Session saved to {session_path}\n")

if __name__ == "__main__":
    connect_linkedin_and_save_session()
