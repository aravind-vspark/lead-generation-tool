"""Serper (google.serper.dev) fast Google-search collector for LinkedIn intent discovery.

Provides an ultra-fast ~200ms fallback when Apify container spin-up takes too long
or when SerpAPI is exhausted. Uses Google dorking on site:linkedin.com/posts with
a 90-day freshness window (tbs: qdr:m3).
"""

import logging
import os
import re
from typing import Dict, List, Optional
from urllib.parse import urlparse

import requests
from dotenv import load_dotenv

from .serpapi_collector import (
    SerpApiLinkedInCollector,
    _clean_linkedin_post_url,
    _combine_result_text,
    _extract_author_name,
    _infer_author_from_post_url,
)

load_dotenv()
logger = logging.getLogger(__name__)

SERPER_ENDPOINT = "https://google.serper.dev/search"


class SerperLinkedInCollector(SerpApiLinkedInCollector):
    provider_name = "serper"

    def __init__(self):
        super().__init__()
        self.api_key = os.getenv("SERPER_API_KEY")
        self.max_results = int(os.getenv("SERPER_MAX_POSTS_PER_QUERY", "10"))

    def is_configured(self) -> bool:
        return bool(self.api_key)

    def _search(self, query: str) -> List[Dict]:
        headers = {
            "X-API-KEY": self.api_key,
            "Content-Type": "application/json",
        }
        payload = {
            "q": query,
            "num": self.max_results,
            "tbs": "qdr:m3",  # Past 3 months freshness window
        }
        try:
            response = requests.post(
                SERPER_ENDPOINT,
                headers=headers,
                json=payload,
                timeout=10,
            )
            response.raise_for_status()
            data = response.json()
            return data.get("organic", []) or []
        except Exception as exc:
            logger.warning("Serper search failed for query %r: %s", query[:60], exc)
            return []

    def _normalize_result(self, item: Dict, source_query: str) -> Dict:
        link = item.get("link", "")
        title = item.get("title", "")
        snippet = item.get("snippet", "")
        date = item.get("date", "")

        post_url = _clean_linkedin_post_url(link)
        inferred_name, inferred_url = _infer_author_from_post_url(post_url)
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
            "posted_at": date,
            "source": "linkedin_google_serper",
            "collector_provider": self.provider_name,
            "search_query": source_query,
            "commenters": [],
        }
