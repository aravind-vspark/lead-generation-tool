"""Playwright LinkedIn collector fallback."""

from typing import Any, Callable, Dict, List, Optional

from .linkedin_collector import LinkedInCollector
from backend.app.pipeline3.planner import AdaptivePlanner
from backend.app.pipeline3.scraper.orchestrator import ScraperOrchestrator
from backend.app.pipeline3.scraper.playwright_scraper import PlaywrightScraper


class PlaywrightLinkedInCollector(LinkedInCollector):
    provider_name = "playwright"

    def collect_posts(self, queries: List[str], icp_inputs: Optional[Dict] = None) -> List[Dict]:
        scraper = PlaywrightScraper()
        posts: List[Dict] = []
        try:
            scraper.start_browser()
            for query in queries:
                for post in scraper.scrape_posts(query):
                    posts.append({
                        "post_url": post.get("post_url", ""),
                        "post_text": post.get("text", ""),
                        "author_name": post.get("author_name", ""),
                        "author_title": post.get("author_title", ""),
                        "author_linkedin_url": post.get("author_profile", ""),
                        "likes": post.get("likes", 0),
                        "comments": post.get("comments", 0),
                        "posted_at": post.get("posted_at", ""),
                        "source": "linkedin",
                        "collector_provider": self.provider_name,
                    })
        finally:
            scraper.close_browser()
        return posts

    def collect_people(
        self,
        query_packs: Dict[str, List[str]],
        icp_inputs: Dict,
        clean_query: Optional[Callable[[str], str]] = None,
    ) -> Dict[str, Any]:
        scraper = PlaywrightScraper()
        planner = AdaptivePlanner(min_comments=1)
        people: List[Dict] = []
        posts_scanned = 0

        try:
            scraper.start_browser()
            orchestrator = ScraperOrchestrator(scraper, planner)
            for category, queries in query_packs.items():
                for query in queries[:1]:
                    q = clean_query(query) if clean_query else query
                    if not q:
                        continue
                    leads = orchestrator.process_query(q, icp_inputs)
                    posts_scanned += 1
                    for lead in leads:
                        lead["intent_source"] = category
                        lead["collector_provider"] = self.provider_name
                        people.append(lead)
                    if not planner.should_continue(len(people)):
                        break
                    planner.reset_strategy()
        finally:
            scraper.close_browser()

        return {
            "people": people,
            "posts_scanned": posts_scanned,
            "provider": self.provider_name,
        }
