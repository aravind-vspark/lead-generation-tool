"""
planner.py — Fixed & Improved
===============================
BUGS FIXED / IMPROVEMENTS:
  1. filter_posts() only matched a hardcoded list of 6 keywords AND required
     comments >= 3.  Many high-intent posts use different phrasing or are brand
     new (0 comments).  Added:
       - Expanded intent keyword list (30+ patterns)
       - Configurable min_comments threshold (default 1, not 3)
       - Score-based filtering so multi-signal posts always pass
       - Separate vendor-post exclusion (we should skip vendor posts before
         sending to the scoring engine — was completely missing)

  2. should_continue() was a fixed threshold of 30 with no context.
     Now accepts current stats so the pipeline can make smarter stop decisions.

  3. adjust_strategy() only lowered min_comments but never reset it, meaning
     after one low-post query ALL future queries ran with relaxed settings.
     Now resets after each query batch.

  4. No sorting — posts were processed in DOM order.  Now sorted by comment
     count descending so highest-engagement posts are processed first.
"""

import re
import logging
from typing import List, Dict

logger = logging.getLogger(__name__)

# ── Intent signal keywords (expanded from original 6) ────────────────────────
_BUYER_INTENT_KEYWORDS = [
    # Solution seeking
    "recommend", "recommendation", "suggestions", "suggest",
    "looking for", "searching for", "anyone using", "which tool",
    "best tool", "best software", "best platform", "best solution",
    "any tool", "any platform", "any recommendations",
    # Pain / frustration
    "struggling with", "frustrated", "pain point", "hate my current",
    "doesn't work", "wasting time", "inefficient", "manual process",
    "can't keep up", "overwhelmed",
    # Change trigger
    "switching from", "evaluating", "comparing", "replacing",
    "migrating", "moving away from", "alternatives to",
    "contract ending", "renewal", "budget approved",
    # Direct questions
    "help me find", "help us find", "any thoughts on",
    "what do you use", "what does everyone use",
    "better way to", "how do you handle",
    "open to ideas", "advice needed",
]

# ── Vendor signals — posts matching these should be skipped (not scored) ─────
_VENDOR_SIGNALS = [
    "we help", "our product", "our platform", "our solution",
    "check out", "book a demo", "free trial", "sign up",
    "link in bio", "link in comments", "dm me", "proud to announce",
    "excited to share", "excited to announce", "launched", "introducing",
]


class AdaptivePlanner:

    def __init__(self, min_comments: int = 1):
        # FIX 1: default is 1 (was 3) — brand-new posts have 0-2 comments
        self.min_comments = min_comments
        self._default_min_comments = min_comments

    # =========================================================
    # FILTER POSTS
    # =========================================================
    def filter_posts(self, posts: List[Dict]) -> List[Dict]:
        """
        Returns posts that look like buyer intent content.
        Excludes vendor/promotional posts.
        Sorts by comment count descending (FIX 4).
        """
        results = []

        for p in posts:
            text = (p.get("text") or "").lower()
            comment_count = p.get("comments", 0)

            # Skip vendor posts before anything else
            if self._is_vendor_post(text):
                logger.debug("Vendor post skipped: %.60s", text)
                continue

            # Score the post by counting intent signals
            score = sum(1 for kw in _BUYER_INTENT_KEYWORDS if kw in text)

            # Pass if: has any intent keyword AND meets comment threshold
            # OR if it has 3+ signals (strong intent even without comments)
            if (score >= 1 and comment_count >= self.min_comments) or score >= 3:
                p["_intent_score"] = score
                results.append(p)

        # FIX 4: highest engagement first
        results.sort(key=lambda p: (p.get("_intent_score", 0), p.get("comments", 0)), reverse=True)

        logger.info(
            "Post filter: %d/%d passed (min_comments=%d)",
            len(results), len(posts), self.min_comments,
        )
        return results

    # =========================================================
    # VENDOR POST CHECK
    # =========================================================
    def _is_vendor_post(self, text_lower: str) -> bool:
        return any(sig in text_lower for sig in _VENDOR_SIGNALS)

    # =========================================================
    # CONTINUE SIGNAL
    # =========================================================
    def should_continue(self, current_leads: int, target: int = 30) -> bool:
        """Stop early once we have enough qualified leads."""
        return current_leads < target

    # =========================================================
    # ADAPTIVE STRATEGY — FIX 3
    # =========================================================
    def relax_for_query(self):
        """
        Call this when a query returned too few posts.
        Temporarily relax filters for the NEXT query only.
        """
        self.min_comments = 0
        logger.info("Strategy relaxed: min_comments=0 for next query")

    def reset_strategy(self):
        """Reset to defaults after each query."""
        self.min_comments = self._default_min_comments

    def adjust_strategy(self, posts: List[Dict]):
        """
        Kept for backward compatibility with orchestrator calls.
        Now delegates to relax_for_query when posts are very few.
        """
        if len(posts) < 2:
            self.relax_for_query()
        else:
            self.reset_strategy()
