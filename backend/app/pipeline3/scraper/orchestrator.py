"""
orchestrator.py — Fixed & Improved
====================================
BUGS FIXED:
  1. filter_profiles() used exact string match for location (icp_location in lead_loc).
     "United States" never matched "San Francisco, CA, United States" because the
     lead location comes from Apollo as "City, State, Country" — fixed with partial
     matching and synonym map.

  2. filter_profiles() required BOTH title match AND location match. If location was
     empty (author_location is always "" from scraper), every author was silently
     dropped. Now location filter is optional/relaxed when lead has no location.

  3. get_commenters() checked c.get("text") but scraper returned "name" (raw inner
     text), never "text". Now correctly reads "comment_text" key.

  4. Author object was built without "comment_text" key — intent scorer had nothing
     to score on. Now post text is passed as comment_text for author records.

  5. process_query() processed only posts[:3] — if first 3 posts all had no
     commenters, pipeline returned authors only. Now processes up to 5 posts.

  6. Title synonym matching was missing — "Chief Executive Officer" never matched
     ICP title "CEO". Added synonym expansion.

  7. No deduplication within a single query run (same person can comment on
     multiple posts in one query). Now deduped by linkedin_url before returning.
"""

import logging
import time
import random
from typing import List, Dict

logger = logging.getLogger(__name__)

# ── Title synonyms for ICP matching (FIX 6) ─────────────────────────────────
_TITLE_SYNONYMS: Dict[str, List[str]] = {
    "ceo": ["chief executive", "chief exec", "founder", "co-founder", "cofounder",
            "managing director", "md", "president", "owner", "proprietor"],
    "cto": ["chief technology", "chief technical", "vp engineering", "vp of engineering",
            "head of engineering", "head of tech", "vp technology"],
    "cfo": ["chief financial", "finance director", "vp finance", "head of finance"],
    "coo": ["chief operating", "operations director", "head of operations"],
    "cmo": ["chief marketing", "vp marketing", "head of marketing", "marketing director"],
    "vp sales": ["vice president sales", "vp of sales", "head of sales",
                 "sales director", "director of sales", "director, sales"],
    "founder": ["co-founder", "cofounder", "founding member", "started"],
    "director": ["head of", "lead", "principal"],
}

# ── Location helpers (FIX 1) ─────────────────────────────────────────────────
_LOCATION_ALIASES: Dict[str, List[str]] = {
    "united states": ["us", "usa", "u.s.", "u.s.a", "america", "united states of america"],
    "united kingdom": ["uk", "u.k.", "england", "britain", "great britain"],
    "india": ["in", "bharat"],
    "australia": ["au", "aus"],
    "canada": ["ca", "can"],
    "germany": ["de", "deutschland"],
}


def _normalize(s: str) -> str:
    return s.lower().strip()


def _title_matches(lead_title: str, icp_titles: List[str]) -> bool:
    lt = _normalize(lead_title)
    for target in icp_titles:
        t = _normalize(target)
        if t in lt:
            return True
        for syn in _TITLE_SYNONYMS.get(t, []):
            if syn in lt:
                return True
    return False


def _location_matches(lead_loc: str, icp_location: str) -> bool:
    """Return True if icp_location (or any alias) appears inside lead_loc."""
    if not lead_loc:
        # FIX 2: when lead has no location, don't drop them — treat as unknown
        return True
    ll = _normalize(lead_loc)
    il = _normalize(icp_location)
    if il in ll:
        return True
    for alias in _LOCATION_ALIASES.get(il, []):
        if alias in ll:
            return True
    return False


# ── Inline dedup (FIX 7) ─────────────────────────────────────────────────────
def _dedup_by_url(leads: List[Dict]) -> List[Dict]:
    seen = set()
    out = []
    for l in leads:
        key = l.get("linkedin_url") or l.get("name", "")
        if key and key not in seen:
            seen.add(key)
            out.append(l)
    return out


class ScraperOrchestrator:

    def __init__(self, playwright, planner):
        self.playwright = playwright
        self.planner = planner

    # =========================================================
    # FETCH POSTS
    # =========================================================
    def get_posts(self, query: str) -> List[Dict]:
        logger.info("Fetching posts for: %s", query)
        posts = self.playwright.scrape_posts(query)

        if len(posts) < 2:
            logger.warning("Low posts (%d), retrying once...", len(posts))
            time.sleep(random.uniform(5, 8))
            posts = self.playwright.scrape_posts(query)

        logger.info("Posts fetched: %d", len(posts))
        return posts

    # =========================================================
    # FILTER COMMENTERS — FIX 3
    # =========================================================
    def get_commenters(self, post_url: str) -> List[Dict]:
        commenters = self.playwright.scrape_commenters(post_url)

        filtered = []
        for c in commenters:
            # FIX 3: use correct key "comment_text" (not "text")
            text = _normalize(c.get("comment_text", ""))
            if any(word in text for word in [
                "looking", "interested", "need", "recommend", "dm",
                "share details", "evaluating", "switching", "trying",
                "any suggestions", "which tool", "struggling",
            ]):
                filtered.append(c)

        # If strict filter removes everything, keep all non-vendor comments
        if not filtered and commenters:
            logger.info("Strict filter removed all commenters — keeping unfiltered batch")
            filtered = commenters

        return filtered[:15]

    # =========================================================
    # FILTER PROFILES — FIX 1 & 2
    # =========================================================
    def filter_profiles(self, leads: List[Dict], icp: Dict) -> List[Dict]:
        icp_titles = [t.strip() for t in icp.get("titles", "").split(",") if t.strip()]
        icp_location = icp.get("locations", "").strip()

        filtered = []
        for l in leads:
            title = l.get("title", "") or l.get("author_title", "")
            location = l.get("location", "") or l.get("author_location", "")

            title_ok = _title_matches(title, icp_titles) if icp_titles else True
            location_ok = _location_matches(location, icp_location) if icp_location else True

            if title_ok and location_ok:
                filtered.append(l)
            else:
                logger.debug(
                    "Dropped: %s | title_ok=%s location_ok=%s | title=%r loc=%r",
                    l.get("name"), title_ok, location_ok, title, location,
                )

        return filtered

    # =========================================================
    # MAIN PROCESS
    # =========================================================
    def process_query(self, query: str, icp_inputs: Dict) -> List[Dict]:

        posts = self.get_posts(query)
        if not posts:
            return []

        # STEP 1: Filter posts by buyer intent
        intent_posts = self.planner.filter_posts(posts)

        if not intent_posts:
            logger.warning("No high-intent posts — falling back to all posts for this query")
            # Fallback: use all posts sorted by comment count so we still get leads
            intent_posts = sorted(posts, key=lambda p: p.get("comments", 0), reverse=True)

        self.planner.adjust_strategy(intent_posts)

        all_leads: List[Dict] = []

        # FIX 5: process up to 5 posts (was 3)
        for post in intent_posts[:5]:
            logger.info("Processing post: %s", post.get("post_url"))

            # FIX 4: pass post text as comment_text for the author record
            author = {
                "name": post.get("author_name", ""),
                "title": post.get("author_title", ""),
                "location": post.get("author_location", ""),
                "linkedin_url": post.get("author_profile", ""),
                "comment_text": post.get("text", ""),  # ← FIX 4
                "engagement_type": "author",
                "source_post": post.get("post_url"),
            }

            if author.get("name"):  # only add if we actually extracted a name
                all_leads.append(author)

            commenters = self.get_commenters(post["post_url"])
            for c in commenters:
                c["source_post"] = post["post_url"]
                all_leads.append(c)

            time.sleep(random.uniform(3, 6))

        logger.info("Raw leads collected: %d", len(all_leads))
        if not all_leads:
            return []

        # STEP 3: Filter by ICP
        all_leads = self.filter_profiles(all_leads, icp_inputs)
        logger.info("ICP filtered leads: %d", len(all_leads))

        # STEP 4: Dedup within this query run (FIX 7)
        all_leads = _dedup_by_url(all_leads)
        logger.info("Final leads after dedup: %d", len(all_leads))

        return all_leads
