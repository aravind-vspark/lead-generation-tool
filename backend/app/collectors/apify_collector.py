"""
Apify LinkedIn collector.

This implementation is intentionally actor-configurable because Apify users may
choose different LinkedIn search/comment actors. Set:

APIFY_API_TOKEN or APIFY_API_KEY
APIFY_LINKEDIN_POST_SEARCH_ACTOR or APIFY_LINKEDIN_POST_ACTOR_ID
APIFY_LINKEDIN_COMMENTERS_ACTOR or APIFY_LINKEDIN_COMMENT_ACTOR_ID
"""

import logging
import os
import re
import time
from pathlib import Path
from typing import Dict, List
from urllib.parse import quote

import requests
from dotenv import load_dotenv

from .linkedin_collector import LinkedInCollector

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[3]
load_dotenv(REPO_ROOT / ".env")
load_dotenv(REPO_ROOT / ".env.local")

DEFAULT_POST_ACTOR = "datadoping/linkedin-posts-search-scraper"
DEFAULT_COMMENT_ACTOR = "unseenuser/linkedin-post-comment-reaction-extractor-no-cookies"


class ApifyLinkedInCollector(LinkedInCollector):
    provider_name = "apify"

    def __init__(self):
        self.token = os.getenv("APIFY_API_TOKEN") or os.getenv("APIFY_API_KEY")
        self.post_actor = (
            os.getenv("APIFY_LINKEDIN_POST_SEARCH_ACTOR")
            or os.getenv("APIFY_LINKEDIN_POST_ACTOR_ID")
            or DEFAULT_POST_ACTOR
        )
        self.comment_actor = (
            os.getenv("APIFY_LINKEDIN_COMMENTERS_ACTOR")
            or os.getenv("APIFY_LINKEDIN_COMMENT_ACTOR_ID")
            or DEFAULT_COMMENT_ACTOR
        )
        if os.getenv("APIFY_ENABLE_COMMENTERS", "true").lower() not in {"1", "true", "yes"}:
            self.comment_actor = ""
        self._comment_actor_available = bool(self.comment_actor)
        self.base_url = "https://api.apify.com/v2"
        self.timeout_seconds = int(os.getenv("APIFY_RUN_TIMEOUT_SECONDS", "180"))

    def is_configured(self) -> bool:
        return bool(self.token)

    def collect_posts(self, queries: List[str], icp_inputs: Dict = None) -> List[Dict]:
        posts: List[Dict] = []
        for query in queries:
            limit = int(os.getenv("APIFY_MAX_POSTS_PER_QUERY", "10"))
            run_input = {
                # datadoping/linkedin-posts-search-scraper fields
                "keywords": [query],
                "limit": limit,
                # Common aliases for alternate actors
                "query": query,
                "search": query,
                "keyword": query,
                "maxItems": limit,
            }
            for item in self._run_actor(self.post_actor, run_input):
                post = self._normalize_post(item)
                if post.get("post_url") or post.get("post_text"):
                    post["commenters"] = self._collect_commenters(post)
                    posts.append(post)
        return posts

    def _collect_commenters(self, post: Dict) -> List[Dict]:
        if not self.comment_actor or not self._comment_actor_available or not post.get("post_url"):
            return []

        max_comments = int(os.getenv("APIFY_MAX_COMMENTS_PER_POST", "20"))
        run_input = {
            # unseenuser/linkedin-post-comment-reaction-extractor-no-cookies fields
            "posts": [post["post_url"]],
            "postUrls": [post["post_url"]],
            "post_urls": [post["post_url"]],
            "urls": [post["post_url"]],
            "maxComments": max_comments,
            # Common aliases for alternate actors
            "postUrl": post["post_url"],
            "url": post["post_url"],
            "maxItems": max_comments,
            "limit": max_comments,
        }
        comments = []
        try:
            items = self._run_actor(self.comment_actor, run_input)
        except Exception as exc:
            logger.warning("Apify commenter actor skipped for post %s: %s", post.get("post_url"), exc)
            return []

        for item in items:
            if item.get("data_type") and item.get("data_type") != "comment":
                continue
            comments.append(self._normalize_commenter(item))
        return comments

    def _run_actor(self, actor_id: str, run_input: Dict) -> List[Dict]:
        actor_path = quote(actor_id, safe="~")
        start_url = f"{self.base_url}/acts/{actor_path}/runs?token={self.token}"
        response = requests.post(start_url, json=run_input, timeout=30)
        _raise_for_status(response, actor_id, "start")
        run_id = response.json().get("data", {}).get("id")
        if not run_id:
            return []

        deadline = time.time() + self.timeout_seconds
        run_data = {}
        while time.time() < deadline:
            status_response = requests.get(f"{self.base_url}/actor-runs/{run_id}?token={self.token}", timeout=30)
            _raise_for_status(status_response, actor_id, "status")
            run_data = status_response.json().get("data", {})
            status = run_data.get("status")
            if status in {"SUCCEEDED", "FAILED", "ABORTED", "TIMED-OUT"}:
                break
            time.sleep(5)

        if run_data.get("status") != "SUCCEEDED":
            logger.warning("Apify actor %s ended with status %s", actor_id, run_data.get("status"))
            return []

        dataset_id = run_data.get("defaultDatasetId")
        if not dataset_id:
            return []

        items_response = requests.get(
            f"{self.base_url}/datasets/{dataset_id}/items?clean=true&token={self.token}",
            timeout=60,
        )
        _raise_for_status(items_response, actor_id, "dataset")
        items = items_response.json()
        return items if isinstance(items, list) else []

    def _normalize_post(self, item: Dict) -> Dict:
        author = item.get("author") if isinstance(item.get("author"), dict) else {}
        stats = item.get("stats") if isinstance(item.get("stats"), dict) else {}
        author_title = _first(item, "author_title", "authorTitle", "headline", "actorDescription") or _first(author, "headline", "title")
        company_name = (
            _first(item, "company", "companyName", "organizationName", "currentCompany")
            or _first(author, "company", "companyName", "organizationName", "currentCompany")
            or _company_from_headline(author_title)
        )
        return {
            "post_url": _first(item, "post_url", "postUrl", "url", "link"),
            "post_text": _first(item, "post_text", "text", "content", "description"),
            "author_name": _first(item, "author_name", "authorName", "name", "actorName") or _first(author, "name"),
            "author_title": author_title,
            "author_linkedin_url": _first(item, "author_linkedin_url", "authorProfileUrl", "profileUrl", "authorUrl") or _first(author, "profile_url", "profileUrl", "url"),
            "author_company": company_name,
            "author_company_linkedin_url": (
                _first(item, "companyLinkedinUrl", "companyLinkedInUrl", "organizationUrl", "companyUrl")
                or _first(author, "companyLinkedinUrl", "companyLinkedInUrl", "organizationUrl", "companyUrl")
            ),
            "author_company_domain": (
                _first(item, "companyDomain", "company_domain", "organizationDomain", "website")
                or _first(author, "companyDomain", "company_domain", "organizationDomain", "website")
            ),
            "likes": _int(_first(item, "likes", "numLikes", "likesCount", "total_reactions") or _first(stats, "total_reactions", "likes")),
            "comments": _int(_first(item, "comments", "numComments", "commentsCount") or _first(stats, "comments", "comments_count")),
            "posted_at": _first(item, "posted_at", "postedAt", "date", "time"),
            "source": "linkedin",
            "collector_provider": self.provider_name,
        }

    def _normalize_commenter(self, item: Dict) -> Dict:
        author = item.get("author") if isinstance(item.get("author"), dict) else {}
        title = _first(item, "title", "headline", "authorTitle") or _first(author, "headline", "title")
        company_name = (
            _first(item, "company", "companyName", "organizationName", "currentCompany")
            or _first(author, "company", "companyName", "organizationName", "currentCompany")
            or _company_from_headline(title)
        )
        return {
            "name": _first(item, "name", "authorName", "commenterName") or _first(author, "name"),
            "title": title,
            "linkedin_url": _first(item, "linkedin_url", "profileUrl", "authorProfileUrl", "url") or _first(author, "profile_url", "profileUrl", "url"),
            "company": company_name,
            "company_linkedin_url": (
                _first(item, "companyLinkedinUrl", "companyLinkedInUrl", "organizationUrl", "companyUrl")
                or _first(author, "companyLinkedinUrl", "companyLinkedInUrl", "organizationUrl", "companyUrl")
            ),
            "company_domain": (
                _first(item, "companyDomain", "company_domain", "organizationDomain", "website")
                or _first(author, "companyDomain", "company_domain", "organizationDomain", "website")
            ),
            "comment_text": _first(item, "comment_text", "commentText", "text", "content"),
            "engagement_type": "commenter",
            "collector_provider": self.provider_name,
        }


def _first(item: Dict, *keys: str):
    for key in keys:
        value = item.get(key)
        if value not in (None, ""):
            return value
    return ""


def _int(value) -> int:
    try:
        return int(str(value).replace(",", ""))
    except Exception:
        return 0


def _company_from_headline(headline: str) -> str:
    headline = str(headline or "")
    for pattern in [r"\bat\s+([^|,;/]+)", r"\b@\s*([^|,;/]+)", r"\bwith\s+([^|,;/]+)"]:
        match = re.search(pattern, headline, flags=re.IGNORECASE)
        if match:
            candidate = match.group(1).strip(" .-")
            if 2 <= len(candidate) <= 80 and candidate.lower() not in {"open to work", "student"}:
                return candidate
    return ""


def _raise_for_status(response: requests.Response, actor_id: str, stage: str):
    if response.ok:
        return
    body = (response.text or "").replace("\n", " ")[:240]
    raise RuntimeError(
        f"Apify actor {actor_id} {stage} failed with HTTP {response.status_code}: {body}"
    )
