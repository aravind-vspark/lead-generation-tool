"""
Intent Scoring Engine for Pipeline 3
Analyzes LinkedIn post content to score buying intent with vendor filtering.

Key fixes applied:
- Commenters now start at a baseline score of 30 (engagement on a qualifying post
  is itself a signal; they should NOT be penalized for short/neutral comment text).
- Vendor detection is separated so it only auto-drops at the POST level; commenter
  vendor language reduces score instead of instant-dropping.
- Score range documented clearly:
    80-100 : HOT  - Enrich immediately
    65-79  : HIGH - Enrich
    45-64  : MEDIUM - Enrich if >= min_score
    0-44   : LOW  - Skip
    DROP   : Vendor/promotional post (Phase 1 only)
"""

import re
import logging
from typing import Dict, List

logger = logging.getLogger(__name__)


class IntentScoringEngine:
    """
    Scores LinkedIn posts/comments for buying intent with vendor detection.
    """

    # Pain expression patterns (+20 each)
    PAIN_PATTERNS = [
        r"struggling with",
        r"frustrated (with|by)",
        r"hate (my|our) current",
        r"pain point",
        r"nightmare",
        r"broken",
        r"doesn't work",
        r"failing",
        r"manual process",
        r"manual data entry",
        r"too much manual",
        r"wasting (time|money)",
        r"can't keep up",
        r"overwhelmed",
        r"fed up",
        r"inefficient",
        r"problem(s)? with",
        r"challenge(s)? with",
        r"integration (issue|issues|problem|problems|challenge|challenges)",
        r"crm (sync|integration|data) (issue|issues|problem|problems|challenge|challenges)",
        r"(not|isn't|aren't) syncing",
        r"doesn't sync",
        r"duplicate (record|records|data)",
    ]

    # Solution-seeking patterns (+25 each)
    SOLUTION_PATTERNS = [
        r"looking for",
        r"searching for",
        r"recommend(ations)?",
        r"anyone using",
        r"suggestions\?",
        r"what (do you|does everyone) use",
        r"best (tool|platform|solution|software)",
        r"alternatives? to",
        r"better way",
        r"help (me|us) find",
        r"any thoughts on",
        r"which (tool|platform|software)",
        r"need a (tool|platform|solution|software)",
        r"recommend a (tool|platform|solution|software)",
        r"how are you solving",
    ]

    # Change-trigger patterns (+15 each)
    CHANGE_PATTERNS = [
        r"switching from",
        r"evaluating",
        r"comparing",
        r"replacing",
        r"migrat(e|ing|ion)",
        r"mov(ing)? away from",
        r"ditch(ing)?",
        r"upgrade",
        r"considering",
        r"contract (ending|expires)",
        r"renewal coming",
        r"budget approved",
        r"looking to integrate",
        r"planning to integrate",
    ]

    # Vendor / promotional signals.
    # For POSTS  → instant DROP (score = 0, priority = DROP).
    # For COMMENTERS → score penalty only (-15 each), never a hard drop.
    VENDOR_PATTERNS = [
        r"we help",
        r"our (product|solution|platform|service|tool)",
        r"check out (my|our)",
        r"announcing",
        r"launched",
        r"introducing",
        r"proud to (announce|share)",
        r"excited to (share|announce)",
        r"(agency|consultant|freelancer) specializing",
        r"try (our|my)",
        r"sign up",
        r"free trial",
        r"book a demo",
        r"learn more at",
        r"dm me for",
        r"link in (bio|comments)",
    ]

    # Engagement-type multipliers applied to the base score
    MULTIPLIER = {
        "commenter": 2.2,        # Highest intent — actively discussing
        "author": 1.6,           # Medium intent — posted about it
        "author_fallback": 1.5,  # Fallback when commenter agent not configured
        "liker": 1.2,            # Passive engagement
    }

    # Baseline scores per engagement type BEFORE keyword matching.
    # This ensures commenters are never penalised for neutral text.
    # Authors get a small baseline because they were found via intent queries.
    ENGAGEMENT_BASELINE = {
        "commenter": 30,        # Commenting on an intent post is itself strong
        "author": 15,           # Authors were found via intent search query
        "author_fallback": 15,  # Same as author — they posted intent content
        "liker": 5,             # Likers showed passive interest
    }

    def __init__(self, min_score_for_enrichment: int = 45):
        self.min_score = min_score_for_enrichment

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def score(self, text: str, engagement_type: str = "author",
              is_post_level: bool = True) -> Dict:
        """
        Score a single piece of text for buying intent.

        Args:
            text:             Post content or comment text.
            engagement_type:  "commenter", "author", "liker", "author_fallback".
            is_post_level:    True when scoring the *post* itself (enables hard vendor
                              DROP).  False when scoring a commenter's text (vendor
                              signals become score penalties only).

        Returns:
            Dict with intent_score, priority, should_enrich, and debug fields.
        """
        if not text:
            # Empty text: commenters still get their baseline; others get 0.
            baseline = self.ENGAGEMENT_BASELINE.get(engagement_type, 0)
            if baseline == 0:
                return {
                    "intent_score": 0,
                    "priority": "LOW",
                    "should_enrich": False,
                    "reason": "No content",
                }
            # Commenter with no text: apply baseline + multiplier
            multiplier = self.MULTIPLIER.get(engagement_type, 1.0)
            final_score = min(int(baseline * multiplier), 100)
            return self._build_result(
                final_score, baseline, multiplier, engagement_type,
                signals_found=["engagement_only"],
            )

        text_lower = text.lower()

        # ── Step 1: Vendor detection ──────────────────────────────────
        vendor_penalty = 0
        for pattern in self.VENDOR_PATTERNS:
            if re.search(pattern, text_lower, re.IGNORECASE):
                if is_post_level:
                    # Hard drop for promotional posts
                    return {
                        "intent_score": 0,
                        "priority": "DROP",
                        "should_enrich": False,
                        "reason": f"Vendor/promotional post: matched '{pattern}'",
                    }
                else:
                    # For commenter text, penalise but do not hard-drop
                    vendor_penalty += 15

        # ── Step 2: Keyword scoring ───────────────────────────────────
        base_score = self.ENGAGEMENT_BASELINE.get(engagement_type, 0)
        signals_found: List[str] = []

        for pattern in self.PAIN_PATTERNS:
            if re.search(pattern, text_lower, re.IGNORECASE):
                base_score += 20
                signals_found.append(f"pain:{pattern}")

        for pattern in self.SOLUTION_PATTERNS:
            if re.search(pattern, text_lower, re.IGNORECASE):
                base_score += 25
                signals_found.append(f"solution:{pattern}")

        for pattern in self.CHANGE_PATTERNS:
            if re.search(pattern, text_lower, re.IGNORECASE):
                base_score += 15
                signals_found.append(f"change:{pattern}")

        # Apply vendor penalty (commenter path only)
        base_score = max(0, base_score - vendor_penalty)

        # ── Step 3: Engagement multiplier ────────────────────────────
        multiplier = self.MULTIPLIER.get(engagement_type, 1.0)
        final_score = min(int(base_score * multiplier), 100)

        return self._build_result(
            final_score, base_score, multiplier, engagement_type,
            signals_found=signals_found[:5] if signals_found else ["engagement_only"],
        )

    def score_batch(self, posts: List[Dict]) -> Dict:
        """
        Score a list of post/commenter records.

        Each record should contain:
          - "comment_text" or "post_content" or "content"  (text to score)
          - "engagement_type"  ("commenter", "author", "liker")

        Returns:
            Dict with qualified_leads, dropped_vendors, stats.
        """
        qualified: List[Dict] = []
        dropped: List[Dict] = []
        stats = {
            "total": len(posts),
            "hot": 0,
            "high": 0,
            "medium": 0,
            "low": 0,
            "vendors_dropped": 0,
            "to_enrich": 0,
        }

        for post in posts:
            # Use ACTUAL post/comment text for scoring — NOT the person's
            # LinkedIn bio/about (which contains generic keywords like
            # "looking for opportunities" that trigger false intent signals).
            text = post.get("comment_text") or ""

            if not text:
                # Only use post_content if it looks like actual post text,
                # not a LinkedIn headline/bio (which would be short and generic).
                raw_content = post.get("post_content") or post.get("content") or ""
                # LinkedIn bios are typically < 200 chars and don't have
                # newlines. Actual posts tend to be longer and structured.
                if raw_content and (len(raw_content) > 200 or "\n" in raw_content):
                    text = raw_content
                # If we only have short text (likely a bio/headline), don't use
                # it for intent scoring — let the engagement baseline handle it.

            engagement_type = post.get("engagement_type", "author")

            # Commenters score against their own comment text (not a post)
            is_post_level = engagement_type not in ("commenter", "liker")

            result = self.score(text, engagement_type, is_post_level=is_post_level)

            # ── ICP title relevance adjustment ──────────────────────────
            # If ICP filters specify target titles (e.g. CEO, CTO), boost
            # profiles that match and penalise those that clearly don't.
            icp_ctx = post.get("icp_context") or {}
            target_titles_raw = icp_ctx.get("titles", "")
            if target_titles_raw and result["intent_score"] > 0:
                person_title = (post.get("title") or "").lower()
                target_titles_list = [
                    t.strip().lower() for t in target_titles_raw.split(",") if t.strip()
                ]

                # Seniority synonyms
                _TITLE_SYNONYMS = {
                    "ceo": ["chief executive", "founder", "co-founder",
                            "managing director", "president", "owner"],
                    "cto": ["chief technology", "chief technical",
                            "vp engineering", "head of engineering",
                            "vp technology", "head of technology"],
                    "cfo": ["chief financial", "finance director",
                            "vp finance", "head of finance"],
                    "coo": ["chief operating", "operations director"],
                    "vp sales": ["vice president sales", "head of sales",
                                 "sales director", "director of sales"],
                    "vp": ["vice president", "head of", "director"],
                }

                title_matched = False
                for target in target_titles_list:
                    if target in person_title:
                        title_matched = True
                        break
                    for syn in _TITLE_SYNONYMS.get(target, []):
                        if syn in person_title:
                            title_matched = True
                            break
                    if title_matched:
                        break

                if not person_title:
                    # SerpAPI and post-level collectors often do not expose a
                    # headline. Do not treat unknown title as a mismatch; Apollo
                    # enrichment can fill this after intent is proven.
                    result["signals_found"] = result.get("signals_found", []) + ["title_unknown"]
                elif title_matched:
                    # Boost: this person matches the ICP title
                    result["intent_score"] = min(result["intent_score"] + 15, 100)
                    result["signals_found"] = result.get("signals_found", []) + ["icp_title_match"]
                else:
                    # Penalty: title doesn't match ICP targets at all
                    # Heavier penalty for clearly irrelevant titles
                    _IRRELEVANT_TITLES = [
                        "student", "undergrad", "intern", "fresher",
                        "freelance", "seeking", "looking for",
                        "open to work", "aspiring",
                    ]
                    if any(irr in person_title for irr in _IRRELEVANT_TITLES):
                        result["intent_score"] = max(result["intent_score"] - 40, 0)
                        result["signals_found"] = result.get("signals_found", []) + ["irrelevant_title"]
                    else:
                        result["intent_score"] = max(result["intent_score"] - 20, 0)
                        result["signals_found"] = result.get("signals_found", []) + ["no_icp_title_match"]

                # Recalculate priority after adjustment
                result = self._build_result(
                    result["intent_score"],
                    result.get("base_score", 0),
                    result.get("multiplier", 1.0),
                    result.get("engagement_type", engagement_type),
                    signals_found=result.get("signals_found", []),
                )

            post["intent_analysis"] = result

            priority = result["priority"]
            if priority == "DROP":
                dropped.append(post)
                stats["vendors_dropped"] += 1
            elif priority == "HOT":
                qualified.append(post)
                stats["hot"] += 1
                stats["to_enrich"] += 1
            elif priority == "HIGH":
                qualified.append(post)
                stats["high"] += 1
                stats["to_enrich"] += 1
            elif priority == "MEDIUM" and result["should_enrich"]:
                qualified.append(post)
                stats["medium"] += 1
                stats["to_enrich"] += 1
            else:
                stats["low"] += 1

        total = stats["total"]
        if total > 0:
            stats["enrichment_rate"] = round(stats["to_enrich"] / total * 100, 1)
            stats["savings_rate"] = round(100 - stats["enrichment_rate"], 1)
        else:
            stats["enrichment_rate"] = 0
            stats["savings_rate"] = 100

        return {
            "qualified_leads": qualified,
            "dropped_vendors": dropped,
            "stats": stats,
        }

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _build_result(
        self,
        final_score: int,
        base_score: int,
        multiplier: float,
        engagement_type: str,
        signals_found: List[str],
    ) -> Dict:
        if final_score >= 80:
            priority = "HOT"
            should_enrich = True
        elif final_score >= 65:
            priority = "HIGH"
            should_enrich = True
        elif final_score >= 45:
            priority = "MEDIUM"
            should_enrich = final_score >= self.min_score
        else:
            priority = "LOW"
            should_enrich = False

        return {
            "intent_score": final_score,
            "priority": priority,
            "should_enrich": should_enrich,
            "base_score": base_score,
            "multiplier": multiplier,
            "engagement_type": engagement_type,
            "signals_found": signals_found,
        }
