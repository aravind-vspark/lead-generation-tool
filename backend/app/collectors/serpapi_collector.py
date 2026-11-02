"""SerpAPI Google-search fallback for LinkedIn post discovery.

This collector does not require a browser or LinkedIn session. It finds public
LinkedIn post URLs via Google and normalizes post-level author signals. It is a
fallback for Apify, not a full replacement for Apify comment extraction.
"""

import logging
import os
import re
from typing import Dict, List, Tuple
from urllib.parse import urlparse

import requests

from .linkedin_collector import LinkedInCollector
from dotenv import load_dotenv
load_dotenv()

logger = logging.getLogger(__name__)

SERPAPI_ENDPOINT = "https://serpapi.com/search.json"


class SerpApiLinkedInCollector(LinkedInCollector):
    provider_name = "serpapi"

    def __init__(self):
        self.api_key = os.getenv("SERPAPI_API_KEY") or os.getenv("SERPAPI_KEY")
        self.max_results = int(os.getenv("SERPAPI_MAX_POSTS_PER_QUERY", "10"))

    def is_configured(self) -> bool:
        return bool(self.api_key)

    def collect_posts(self, queries: List[str], icp_inputs: Dict = None) -> List[Dict]:
        # Google results expose public post URLs/snippets. Comment extraction needs
        # Apify or another LinkedIn-capable provider, so commenters stay empty here.
        posts: List[Dict] = []
        icp_inputs = icp_inputs or {}

        for query in queries:
            for google_query in self._build_google_queries(query, icp_inputs):
                logger.info("SerpAPI LinkedIn post search: %s", google_query)
                try:
                    results = self._search(google_query)
                except Exception as exc:
                    logger.warning("SerpAPI LinkedIn post search failed: %s", exc)
                    continue

                for item in results:
                    post = self._normalize_result(item, query)
                    if post.get("post_url"):
                        posts.append(post)

                if len(posts) >= self.max_results * 2:
                    break

        return _dedupe_posts(posts)

    def _build_google_queries(self, query: str, icp_inputs: Dict) -> List[str]:
        strict = self._build_google_query(query, icp_inputs)
        relaxed_posts = self._build_relaxed_google_query(query, icp_inputs, "site:linkedin.com/posts")
        relaxed_feed = self._build_relaxed_google_query(query, icp_inputs, "site:linkedin.com/feed/update")

        output = []
        seen = set()
        for candidate in [strict, relaxed_posts, relaxed_feed]:
            candidate = re.sub(r"\s+", " ", candidate or "").strip()
            key = candidate.lower()
            if candidate and key not in seen:
                seen.add(key)
                output.append(candidate)
        return output

    def _build_google_query(self, query: str, icp_inputs: Dict) -> str:
        if "site:linkedin.com/posts" in query.lower() or "site:linkedin.com/feed/update" in query.lower():
            return query

        topic = icp_inputs.get("topic", "")
        domains = icp_inputs.get("domains") or icp_inputs.get("industries") or ""
        locations = icp_inputs.get("locations", "")

        topic_group = _or_group([topic, _core_topic_phrase(topic), query])
        domain_group = _or_group(_split_csv(domains))
        location_group = _or_group(_split_csv(locations))

        parts = [
            "site:linkedin.com/posts",
            topic_group,
            domain_group,
            location_group,
            '("looking for" OR "recommendations" OR "struggling" OR "frustrated" OR "manual" OR "evaluating" OR "switching" OR "broken" OR "integration issue")',
            "-jobs -hiring -course -webinar",
        ]
        return " ".join(part for part in parts if part).strip()

    def _build_relaxed_google_query(self, query: str, icp_inputs: Dict, site_filter: str) -> str:
        topic = icp_inputs.get("topic", "")
        domains = icp_inputs.get("domains") or icp_inputs.get("industries") or ""
        locations = icp_inputs.get("locations", "")

        terms = _important_terms(topic, query, domains)
        domain_group = _or_group(_split_csv(domains)[:4])
        term_group = _or_group(terms[:8])
        location_group = _or_group(_split_csv(locations)[:3])
        intent_group = '("AI" OR automation OR scheduling OR dispatch OR "field service" OR facilities OR HVAC)'

        parts = [
            site_filter,
            term_group or domain_group,
            domain_group if term_group else "",
            location_group,
            intent_group,
            "-jobs -hiring -course -webinar",
        ]
        return " ".join(part for part in parts if part).strip()

    def _search(self, query: str) -> List[Dict]:
        response = requests.get(
            SERPAPI_ENDPOINT,
            params={
                "engine": "google",
                "q": query,
                "num": self.max_results,
                "tbs": "qdr:m3",
                "api_key": self.api_key,
            },
            timeout=20,
        )
        response.raise_for_status()
        data = response.json()
        return data.get("organic_results", []) or []

    def _normalize_result(self, item: Dict, source_query: str) -> Dict:
        link = item.get("link", "")
        title = item.get("title", "")
        snippet = item.get("snippet", "")

        post_url = _clean_linkedin_post_url(link)
        inferred_name, inferred_url = _infer_author_from_post_url(post_url)
        # Post titles often describe the topic, not the author. The profile slug
        # embedded in /posts/{author-slug}_activity URLs is more reliable.
        author_name = inferred_name or _extract_author_name(title)

        return {
            "post_url": post_url,
            "post_text": _combine_result_text(title, snippet),
            "author_name": author_name,
            "author_title": "",
            "author_linkedin_url": inferred_url,
            "author_profile_inferred": bool(inferred_url),
            "likes": 0,
            "comments": 0,
            "posted_at": item.get("date", ""),
            "source": "linkedin_google_search",
            "collector_provider": self.provider_name,
            "search_query": source_query,
            "commenters": [],
        }


def _clean_linkedin_post_url(url: str) -> str:
    if not url:
        return ""
    parsed = urlparse(url)
    if "linkedin.com" not in parsed.netloc:
        return ""
    if "/posts/" not in parsed.path and "/feed/update/" not in parsed.path:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}".rstrip("/")


def _extract_author_name(title: str) -> str:
    if not title:
        return ""
    title = re.sub(r"\s*\|\s*LinkedIn.*$", "", title, flags=re.IGNORECASE).strip()
    title = title.replace("LinkedIn", "").strip(" -|")

    post_match = re.match(r"(?P<name>.+?)'s\s+post\b", title, flags=re.IGNORECASE)
    if post_match:
        candidate = post_match.group("name").strip(" -|:")
        if _looks_like_person_name(candidate):
            return candidate[:120]

    linkedin_match = re.match(r"(?P<name>.+?)\s+on\s+linkedin\b", title, flags=re.IGNORECASE)
    if linkedin_match:
        candidate = linkedin_match.group("name").strip(" -|:")
        if _looks_like_person_name(candidate):
            return candidate[:120]

    if "|" in title:
        for candidate in reversed([part.strip(" -|:") for part in title.split("|")]):
            if _looks_like_person_name(candidate):
                return candidate[:120]

    if ":" in title:
        candidate = title.split(":", 1)[0].strip()
        if _looks_like_person_name(candidate):
            return candidate[:120]

    return title[:120] if _looks_like_person_name(title) else ""


def _infer_author_from_post_url(post_url: str) -> Tuple[str, str]:
    """Infer a public profile URL from /posts/{author-slug}_activity URLs."""
    if not post_url:
        return "", ""

    parsed = urlparse(post_url)
    match = re.search(r"/posts/([^/?#]+)", parsed.path)
    if not match:
        return "", ""

    slug = match.group(1).split("_", 1)[0].strip("-")
    if not _looks_like_person_slug(slug):
        return "", ""

    display_parts = [
        part for part in slug.split("-")
        if part and not part.isdigit() and not re.search(r"\d", part)
    ]
    display_name = " ".join(part.capitalize() for part in display_parts[:5])
    if not _looks_like_person_name(display_name):
        return "", ""
    return display_name, f"https://www.linkedin.com/in/{slug}"


def _looks_like_person_slug(slug: str) -> bool:
    if not slug or len(slug) > 80:
        return False
    lowered = slug.lower()
    blocked = {
        "activity", "company", "jobs", "school", "showcase", "pulse",
        "feed", "groups", "learning", "newsletter",
    }
    if any(term in lowered.split("-") for term in blocked):
        return False
    if "_" in slug or not re.fullmatch(r"[a-zA-Z0-9-]+", slug):
        return False
    parts = [part for part in slug.split("-") if part]
    corporate_parts = {
        "inc", "llc", "ltd", "corp", "co", "company", "technologies",
        "technology", "tech", "systems", "solutions", "ai",
    }
    if parts and parts[-1].lower() in corporate_parts:
        return False
    if any(part.lower() in {"inc", "llc", "ltd", "corp", "company"} for part in parts):
        return False
    alpha_parts = [part for part in parts if re.search(r"[a-zA-Z]", part)]
    return len(alpha_parts) >= 2


def _looks_like_person_name(value: str) -> bool:
    if not value:
        return False
    value = re.sub(r"\s+", " ", value).strip()
    if len(value) > 80:
        return False
    lowered = value.lower()
    blocked_terms = [
        "looking for", "recommendation", "crm", "integration", "automation",
        "sales", "marketing", "software", "platform", "challenge",
        "problem", "manual", "best ", "how to", "what is",
        "facility management", "field service", "predictive maintenance",
        "workplace", "technology", "business process", "ai in ",
    ]
    if any(term in lowered for term in blocked_terms):
        return False
    words = value.split()
    if not 2 <= len(words) <= 5:
        return False
    corporate_last_words = {
        "inc", "llc", "ltd", "corp", "company", "technologies",
        "technology", "tech", "systems", "solutions", "ai",
    }
    if words[-1].strip(".,").lower() in corporate_last_words:
        return False
    return all(re.search(r"[a-zA-Z]", word) for word in words)


def _combine_result_text(title: str, snippet: str) -> str:
    parts = []
    for value in (title, snippet):
        value = (value or "").strip()
        if value and value not in parts:
            parts.append(value)
    return " ".join(parts)


def _split_csv(value: str) -> List[str]:
    return [part.strip() for part in (value or "").split(",") if part.strip()]


def _core_topic_phrase(topic: str) -> str:
    phrase = (topic or "").strip()
    for prefix in [
        "frustrated with", "frustrated by", "struggling with", "looking for",
        "need", "needs", "recommendations for", "recommendation for",
    ]:
        if phrase.lower().startswith(prefix):
            return phrase[len(prefix):].strip()
    return phrase


def _or_group(values: List[str]) -> str:
    cleaned = []
    seen = set()
    for value in values:
        value = re.sub(r"\s+", " ", (value or "").strip())
        if not value or value.lower() in seen:
            continue
        seen.add(value.lower())
        if " " in value:
            cleaned.append(f'"{value}"')
        else:
            cleaned.append(value)
    if not cleaned:
        return ""
    if len(cleaned) == 1:
        return cleaned[0]
    return "(" + " OR ".join(cleaned) + ")"


def _important_terms(*values: str) -> List[str]:
    text = " ".join(str(value or "") for value in values).lower()
    phrase_catalog = [
        "field service scheduling",
        "dispatch optimization",
        "field service",
        "facilities management",
        "facility management",
        "hvac services",
        "hvac",
        "predictive maintenance",
        "email marketing",
        "sales prospecting",
        "revenue operations",
        "marketing automation",
    ]
    output = [phrase for phrase in phrase_catalog if phrase in text]
    stop = {
        "with", "from", "that", "this", "into", "your", "their", "and",
        "for", "the", "service", "services", "management", "automation",
        "optimization", "solution", "solutions", "platform", "software",
    }
    for token in re.findall(r"[a-z0-9]+", text):
        if len(token) >= 4 and token not in stop and token not in output:
            output.append(token)
        if len(output) >= 10:
            break
    return output


def _dedupe_posts(posts: List[Dict]) -> List[Dict]:
    seen = set()
    output = []
    for post in posts:
        key = post.get("post_url")
        if not key or key in seen:
            continue
        seen.add(key)
        output.append(post)
    return output
