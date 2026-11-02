"""
Collector abstraction for LinkedIn intent collection.

Pipeline 3 should depend on this module, not a specific scraper. Providers can
return normalized post and person/commenter records while the pipeline keeps the
same scoring/enrichment flow.
"""

import logging
import os
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

DISABLED_PROVIDERS = {"playwright"}
QUERIES_PER_CATEGORY = max(1, int(os.getenv("LINKEDIN_QUERIES_PER_CATEGORY", "2")))


class LinkedInCollector:
    provider_name = "base"

    def collect_posts(self, queries: List[str], icp_inputs: Optional[Dict] = None) -> List[Dict]:
        raise NotImplementedError

    def collect_people(
        self,
        query_packs: Dict[str, List[str]],
        icp_inputs: Dict,
        clean_query: Optional[Callable[[str], str]] = None,
    ) -> Dict[str, Any]:
        people: List[Dict] = []
        posts_scanned = 0

        for category, queries in query_packs.items():
            cleaned_queries = []
            for query in queries[:QUERIES_PER_CATEGORY]:
                q = clean_query(query) if clean_query else query
                if q:
                    cleaned_queries.append(q)

            posts = self.collect_posts(cleaned_queries, icp_inputs=icp_inputs)
            posts_scanned += len(posts)
            for post in posts:
                author = {
                    "name": post.get("author_name", ""),
                    "title": post.get("author_title", ""),
                    "company": post.get("author_company", ""),
                    "company_linkedin_url": post.get("author_company_linkedin_url", ""),
                    "company_domain": post.get("author_company_domain", ""),
                    "location": post.get("author_location", ""),
                    "linkedin_url": post.get("author_linkedin_url", ""),
                    "linkedin_url_inferred": bool(post.get("author_profile_inferred")),
                    "comment_text": post.get("post_text", ""),
                    "engagement_type": "author",
                    "source_post": post.get("post_url", ""),
                    "intent_source": category,
                    "collector_provider": self.provider_name,
                    "post_context": post.get("post_text", ""),
                    "posted_at": post.get("posted_at", ""),
                }
                if author["name"] or author["linkedin_url"]:
                    people.append(author)

                for commenter in post.get("commenters", []):
                    commenter["source_post"] = post.get("post_url", "")
                    commenter["post_context"] = post.get("post_text", "")
                    commenter["intent_source"] = category
                    commenter["collector_provider"] = self.provider_name
                    people.append(commenter)

        return {
            "people": _dedupe_people(people),
            "posts_scanned": posts_scanned,
            "provider": self.provider_name,
        }


def get_linkedin_collector(provider: Optional[str] = None, fallback_provider: Optional[str] = None) -> LinkedInCollector:
    provider = (provider or os.getenv("LINKEDIN_COLLECTOR_PROVIDER") or "apify").lower()
    if fallback_provider is None:
        fallback_provider = os.getenv("LINKEDIN_COLLECTOR_FALLBACK") or "serpapi"
    fallback_provider = fallback_provider.lower()

    collector = _build_collector(provider)
    if collector:
        return collector

    fallback_chain = _fallback_chain(fallback_provider, provider)
    for fallback_provider_name in fallback_chain:
        logger.warning(
            "LinkedIn collector provider %s unavailable; trying fallback %s",
            provider,
            fallback_provider_name,
        )
        fallback = _build_collector(fallback_provider_name)
        if fallback:
            return fallback

    raise RuntimeError(
        f"No LinkedIn collector available. Tried provider={provider!r}, fallbacks={fallback_chain!r}."
    )


def _build_collector(provider: str) -> Optional[LinkedInCollector]:
    if provider in DISABLED_PROVIDERS:
        logger.warning("LinkedIn collector provider %s is disabled for Pipeline 3", provider)
        return None

    if provider == "apify":
        try:
            from .apify_collector import ApifyLinkedInCollector
        except ImportError as exc:
            logger.warning("Apify collector unavailable; missing dependency: %s", exc)
            return None

        collector = ApifyLinkedInCollector()
        return collector if collector.is_configured() else None

    if provider in {"serper", "google_serper"}:
        from .serper_collector import SerperLinkedInCollector

        collector = SerperLinkedInCollector()
        return collector if collector.is_configured() else None

    if provider in {"serpapi", "google", "google_serp"}:
        from .serpapi_collector import SerpApiLinkedInCollector

        collector = SerpApiLinkedInCollector()
        return collector if collector.is_configured() else None

    if provider == "brightdata":
        from .brightdata_collector import BrightDataLinkedInCollector

        collector = BrightDataLinkedInCollector()
        return collector if collector.is_configured() else None

    logger.warning("Unknown LinkedIn collector provider: %s", provider)
    return None


def _fallback_chain(fallback_provider: str, provider: str) -> List[str]:
    chain = []
    for item in fallback_provider.split(","):
        fallback = item.strip()
        if not fallback or fallback == provider:
            continue
        if fallback in DISABLED_PROVIDERS:
            logger.warning("Ignoring disabled LinkedIn fallback provider: %s", fallback)
            continue
        chain.append(fallback)

    if provider != "serper" and "serper" not in chain:
        chain.append("serper")
    if provider != "serpapi" and "serpapi" not in chain:
        chain.append("serpapi")

    return chain


def _dedupe_people(people: List[Dict]) -> List[Dict]:
    seen = set()
    output = []
    for person in people:
        key = person.get("linkedin_url") or f"{person.get('name','')}|{person.get('source_post','')}"
        if not key or key in seen:
            continue
        seen.add(key)
        output.append(person)
    return output
