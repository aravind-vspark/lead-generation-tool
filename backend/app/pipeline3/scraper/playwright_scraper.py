"""
playwright_scraper.py — Fixed & Improved
=========================================
BUGS FIXED:
  1. scrape_commenters() only returned {"name": raw_inner_text} — no profile URL,
     no title, no comment text. Comment intent filtering in orchestrator was broken
     because c.get("text") was always empty.
  2. _extract_metric() split on "comment"/"like" keyword inside the full post text —
     this is extremely fragile (e.g. "1,234 likes • 56 comments" parses wrong).
     Replaced with regex that handles "1,234", "1K", "56" formats.
  3. search_url did not URL-encode the query — spaces and special chars broke the URL.
  4. author_location was always "" — now extracted from actor description if available.
  5. Fallback selector for posts was wrong: "div.update-components-actor" is the
     actor block inside a post, not the post container itself. Added proper fallbacks.
  6. scrape_posts() skipped posts with no /posts/ URL (reposts) — now also checks
     /activity/ links so reposts are captured.
  7. User-agent list was only 2 entries and missing Accept-Language / platform headers.
  8. Browser launched with headless=False always — added env-controlled headless flag.
  9. _safe_goto() did a mouse.click(300, 500) which can accidentally dismiss modals
     or click on elements. Changed to a safe neutral zone.
 10. No "Load more comments" expansion before scraping commenters — only first batch
     of comments was ever collected.
 11. No handling of LinkedIn login-wall detection (redirected to /login).
"""

import os
import re
import time
import random
import logging
from urllib.parse import quote_plus
from playwright.sync_api import sync_playwright

logger = logging.getLogger(__name__)

# ── Extra user agents (more realistic pool) ──────────────────────────────────
_USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_3_1) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 13_6_4) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
]

# ── CSS selectors (LinkedIn changes these — keep them in one place) ───────────
# Post container selectors (try in order)
POST_SELECTORS = [
    "div.feed-shared-update-v2",
    "div[data-urn*='activity']",
    "li.profile-creator-shared-feed-update__container",
]

# Author name inside a post
AUTHOR_NAME_SELECTORS = [
    "span.update-components-actor__name span[aria-hidden='true']",
    "span.update-components-actor__name",
    "a.app-aware-link span[aria-hidden='true']",
]

# Author title/headline inside a post
AUTHOR_TITLE_SELECTORS = [
    "span.update-components-actor__description span[aria-hidden='true']",
    "span.update-components-actor__description",
    "span.update-components-actor__sub-description",
]

# Author profile link
AUTHOR_PROFILE_SELECTORS = [
    "a.update-components-actor__meta-link",
    "a.update-components-actor__image-link",
    "a[href*='/in/']",
]

# Comment item container
COMMENT_SELECTORS = [
    "article.comments-comment-entity",
    "div.comments-comment-item",
    "div[data-urn*='comment']",
]


class PlaywrightScraper:

    def __init__(self):
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.storage_path = os.path.join(base_dir, "linkedin_state.json")
        # FIX 8: respect env flag so CI/prod can run headless
        self.headless = os.getenv("PLAYWRIGHT_HEADLESS", "false").lower() == "true"

        self.p = None
        self.browser = None
        self.context = None
        self.page = None

    # =========================================================
    # BROWSER LIFECYCLE
    # =========================================================
    def start_browser(self):
        self.p = sync_playwright().start()
        logger.info("Using session file: %s", self.storage_path)

        if not os.path.exists(self.storage_path):
            raise FileNotFoundError(
                f"LinkedIn session file not found: {self.storage_path}\n"
                "Run generate_session.py first to create it."
            )

        self.browser = self.p.chromium.launch(
            headless=self.headless,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--disable-infobars",
                "--no-sandbox",
            ],
        )

        self.context = self.browser.new_context(
            storage_state=self.storage_path,
            user_agent=self._random_user_agent(),
            viewport={"width": 1280, "height": 800},
            locale="en-US",
            timezone_id="America/New_York",
            extra_http_headers={
                "Accept-Language": "en-US,en;q=0.9",
            },
        )

        # Stealth: mask navigator.webdriver
        self.context.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
        )

        self.page = self.context.new_page()

        # Warm up + check we're logged in
        self.page.goto("https://www.linkedin.com/feed/", wait_until="domcontentloaded")
        self._random_delay(4, 7)
        self._assert_logged_in()

    def close_browser(self):
        try:
            if self.browser:
                self.browser.close()
        except Exception:
            pass
        try:
            if self.p:
                self.p.stop()
        except Exception:
            pass

    # =========================================================
    # UTILITIES
    # =========================================================
    def _random_delay(self, a: float = 2, b: float = 5):
        delay = random.uniform(a, b)
        logger.debug("Sleeping %.2fs", delay)
        time.sleep(delay)

    def _random_user_agent(self) -> str:
        return random.choice(_USER_AGENTS)

    def _assert_logged_in(self):
        """Raise immediately if LinkedIn redirected us to the login page."""
        current = self.page.url
        if "/login" in current or "/authwall" in current:
            raise RuntimeError(
                "LinkedIn session expired or invalid. "
                "Re-run generate_session.py to refresh linkedin_state.json."
            )

    def _first_text(self, locator_parent, selectors: list, timeout: int = 3000) -> str:
        """Try selectors in order; return first non-empty text found."""
        for sel in selectors:
            try:
                el = locator_parent.locator(sel).first
                txt = el.inner_text(timeout=timeout).strip()
                if txt:
                    return txt
            except Exception:
                pass
        return ""

    # =========================================================
    # SAFE NAVIGATION
    # =========================================================
    def _safe_goto(self, url: str) -> bool:
        for attempt in range(3):
            try:
                self.page.wait_for_timeout(random.randint(2000, 4000))
                self.page.goto(url, wait_until="domcontentloaded", timeout=60_000)
                self._random_delay(3, 5)

                # FIX 9: safe mouse movement — never click on content
                self.page.mouse.move(
                    random.randint(600, 900), random.randint(200, 300)
                )
                self._random_delay(0.5, 1.2)

                # Scroll to force lazy-loaded content
                for _ in range(5):
                    self.page.mouse.wheel(0, random.randint(800, 1800))
                    self._random_delay(1.5, 2.5)

                # FIX 11: check for login-wall after navigation
                self._assert_logged_in()
                return True

            except RuntimeError:
                raise  # re-raise login errors
            except Exception as exc:
                logger.warning("Navigation attempt %d failed: %s", attempt + 1, exc)
                time.sleep(random.uniform(5, 9))

        return False

    # =========================================================
    # SCRAPE POSTS
    # =========================================================
    def scrape_posts(self, query: str, max_posts: int = 10) -> list:
        # FIX 3: URL-encode the query
        search_url = (
            f"https://www.linkedin.com/search/results/content/"
            f"?keywords={quote_plus(query)}&sortBy=date_posted"
        )

        if not self._safe_goto(search_url):
            logger.warning("Failed to navigate to search URL")
            return []

        # FIX 5: try post container selectors in correct priority order
        post_container = None
        for sel in POST_SELECTORS:
            try:
                self.page.wait_for_selector(sel, timeout=12_000)
                post_container = sel
                break
            except Exception:
                continue

        if not post_container:
            logger.warning("No post containers detected on page")
            return []

        posts_els = self.page.locator(post_container).all()
        logger.info("Raw post elements found: %d", len(posts_els))

        results = []
        for post_el in posts_els[:max_posts]:
            try:
                result = self._extract_post(post_el)
                if result:
                    results.append(result)
            except Exception as exc:
                logger.debug("Post extraction error: %s", exc)

        logger.info("Extracted posts: %d", len(results))
        return results

    def _extract_post(self, post_el) -> dict | None:
        text = post_el.inner_text().strip()

        author_name  = self._first_text(post_el, AUTHOR_NAME_SELECTORS)
        author_title = self._first_text(post_el, AUTHOR_TITLE_SELECTORS)

        # Profile URL
        profile_url = ""
        for sel in AUTHOR_PROFILE_SELECTORS:
            try:
                href = post_el.locator(sel).first.get_attribute("href", timeout=2000)
                if href and "/in/" in href:
                    profile_url = href.split("?")[0]
                    break
            except Exception:
                pass

        # FIX 4: try to get location from sub-description (sometimes present)
        author_location = self._first_text(
            post_el,
            ["span.update-components-actor__sub-description"],
        )
        # Sub-description sometimes shows "1st" / "2nd" connection degree — skip those
        if author_location and len(author_location) <= 4:
            author_location = ""

        # Post URL — FIX 6: also capture /activity/ links (reposts)
        post_url = None
        for link in post_el.locator("a").all():
            try:
                href = link.get_attribute("href", timeout=1000) or ""
                if "/posts/" in href or "/activity/" in href:
                    post_url = href.split("?")[0]
                    break
            except Exception:
                pass

        if not post_url:
            return None  # skip posts we can't re-navigate to for comments

        return {
            "text": text[:1500],
            "post_url": post_url,
            # FIX 2: proper metric extraction
            "comments": self._extract_metric(text, r"(\d[\d,]*(?:\.\d+)?[KkMm]?)\s*comment"),
            "likes": self._extract_metric(text, r"(\d[\d,]*(?:\.\d+)?[KkMm]?)\s*(?:like|reaction)"),
            "author_name": author_name,
            "author_title": author_title,
            "author_location": author_location,
            "author_profile": profile_url,
        }

    # =========================================================
    # SCRAPE COMMENTERS  ← FIX 1 (biggest bug)
    # =========================================================
    def scrape_commenters(self, post_url: str, max_comments: int = 20) -> list:
        """
        Returns a list of dicts with keys:
            name, title, linkedin_url, comment_text, location
        Previously this only returned {"name": raw_inner_text} which broke
        everything downstream (intent scoring, ICP filtering, enrichment).
        """
        if not self._safe_goto(post_url):
            return []

        self._random_delay(2, 4)

        # FIX 10: expand "Load more comments" up to 3 times
        for _ in range(3):
            try:
                btn = self.page.locator(
                    "button.comments-comments-list__load-more-comments-button"
                ).first
                if btn.is_visible(timeout=3000):
                    btn.click()
                    self._random_delay(1.5, 3)
                else:
                    break
            except Exception:
                break

        # Find comment containers using multiple selectors (FIX 5 style)
        comment_els = []
        for sel in COMMENT_SELECTORS:
            comment_els = self.page.locator(sel).all()
            if comment_els:
                break

        commenters = []
        for c_el in comment_els[:max_comments]:
            try:
                rec = self._extract_comment(c_el)
                if rec:
                    commenters.append(rec)
            except Exception as exc:
                logger.debug("Comment extraction error: %s", exc)

        logger.info("Extracted commenters: %d", len(commenters))
        return commenters

    def _extract_comment(self, c_el) -> dict | None:
        """Extract structured data from a single comment element."""

        # Commenter name
        name = self._first_text(c_el, [
            "span.comments-post-meta__name-text",
            "span.comments-comment-meta__description-title",
            "a.comments-post-meta__actor-link span[aria-hidden='true']",
        ])
        if not name:
            return None

        # Commenter title/headline
        title = self._first_text(c_el, [
            "span.comments-post-meta__headline",
            "div.comments-comment-meta__description-subtitle",
        ])

        # Profile URL
        profile_url = ""
        for sel in [
            "a.comments-post-meta__actor-link",
            "a[href*='/in/']",
        ]:
            try:
                href = c_el.locator(sel).first.get_attribute("href", timeout=2000)
                if href and "/in/" in href:
                    profile_url = href.split("?")[0]
                    break
            except Exception:
                pass

        # Comment text — this is what was MISSING before (only name was saved)
        comment_text = self._first_text(c_el, [
            "span.comments-comment-item__main-content",
            "div.comments-comment-item__content-body",
            "div.update-components-text",
        ])

        return {
            "name": name,
            "title": title,
            "linkedin_url": profile_url,
            "comment_text": comment_text,
            "location": "",         # Not available on comment — filled by Apollo
            "engagement_type": "commenter",
        }

    # =========================================================
    # METRIC EXTRACTION  ← FIX 2
    # =========================================================
    @staticmethod
    def _extract_metric(text: str, pattern: str) -> int:
        """
        Extract engagement count using regex.
        Handles formats: 1,234 | 1K | 2.3K | 12M
        """
        m = re.search(pattern, text, re.IGNORECASE)
        if not m:
            return 0
        raw = m.group(1).replace(",", "")
        try:
            if raw[-1].upper() == "K":
                return int(float(raw[:-1]) * 1_000)
            if raw[-1].upper() == "M":
                return int(float(raw[:-1]) * 1_000_000)
            return int(float(raw))
        except (ValueError, IndexError):
            return 0
