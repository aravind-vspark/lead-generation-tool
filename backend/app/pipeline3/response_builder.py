"""
Response Builder for Pipeline 3 Intent-Based Discovery
=======================================================
Builds structured responses when no buying intent is detected in LinkedIn posts.

This module provides standardized response formats for Pipeline 3 scenarios:
- No intent signals detected
- Low-quality posts filtered out
- Actionable next steps for users

Usage:
    from response_builder import build_no_intent_response
    
    response = build_no_intent_response(
        icp_inputs=icp_config,
        intent_queries=queries,
        scan_stats=stats,
        filter_stats=filters
    )
"""

from datetime import datetime
import uuid
from typing import Dict, List


def build_no_intent_response(
    icp_inputs: dict,
    intent_queries: dict,
    scan_stats: dict,
    filter_stats: dict
) -> dict:
    """
    Build a structured response when no buying intent is detected.
    
    Args:
        icp_inputs: ICP configuration (industry, titles, pain points)
        intent_queries: Search queries executed (by category)
        scan_stats: Statistics about posts scanned
        filter_stats: Statistics about posts filtered out
        
    Returns:
        Dict with structured "no intent" response including:
        - Status and summary
        - Search coverage details
        - Analysis of why posts were filtered
        - Actionable next steps
        - System metadata
        
    Example:
        response = build_no_intent_response(
            icp_inputs={
                "industry": "Healthcare",
                "pain_points": "Patient data management"
            },
            intent_queries={
                "pain": ["healthcare data management challenges"],
                "solution": ["looking for patient data software"]
            },
            scan_stats={
                "posts_scanned": 50,
                "time_window_days": 30
            },
            filter_stats={
                "vendor_posts": 15,
                "thought_leadership": 20,
                "low_engagement": 10,
                "no_intent_keywords": 5
            }
        )
    """
    return {
        "pipeline": "pipeline3_intent",
        "status": "NO_INTENT_SIGNAL",

        "summary": {
            "message": "No high-intent LinkedIn buying signals detected for the given ICP.",
            "confidence": "high",
            "interpretation": (
                "Market conversations are currently promotional or opinion-based "
                "rather than buyer-driven."
            )
        },

        "icp": icp_inputs,

        "search_coverage": {
            "queries_executed": sum(len(v) for v in intent_queries.values()),
            "posts_scanned": scan_stats.get("posts_scanned", 0),
            "time_window_days": scan_stats.get("time_window_days", 30)
        },

        "analysis": {
            "posts_filtered_out": filter_stats,
            "reasoning": (
                "Filtered posts did not meet minimum buying-intent thresholds "
                "after vendor, thought-leadership, and low-intent filtering."
            )
        },

        "next_actions": [
            {
                "action": "monitor",
                "label": "Monitor & Alert",
                "description": (
                    "Continuously monitor LinkedIn and notify when new buying intent appears."
                ),
                "default": True
            },
            {
                "action": "switch_to_pipeline2",
                "label": "Switch to Volume Outreach",
                "description": (
                    "Run Apollo-based volume outreach to reach similar ICPs proactively."
                ),
                "warning": "Cold outreach with lower reply rates."
            },
            {
                "action": "broaden_intent",
                "label": "Broaden Intent Criteria",
                "description": (
                    "Lower intent thresholds and include weaker engagement signals."
                ),
                "warning": "May reduce lead quality."
            }
        ],

        "system_metadata": {
            "run_id": f"p3_{uuid.uuid4().hex[:8]}",
            "timestamp": datetime.utcnow().isoformat() + "Z",
            "retriable": True
        }
    }


def build_low_quality_response(
    icp_inputs: dict,
    intent_queries: dict,
    posts_found: int,
    qualified_posts: int,
    filter_reasons: dict,
    posts_data: list = None,
    commenters_data: list = None
) -> dict:
    """
    Build response when posts are found but quality is too low.
    
    Args:
        icp_inputs: ICP configuration
        intent_queries: Search queries executed
        posts_found: Total posts found
        qualified_posts: Posts that passed quality threshold
        filter_reasons: Breakdown of why posts were filtered
        posts_data: Actual posts from Phase 1 (optional)
        commenters_data: Actual commenters from Phase 2 (optional)
        
    Returns:
        Dict with structured response including raw data
    """
    response = {
        "pipeline": "pipeline3_intent",
        "status": "LOW_QUALITY_POSTS",

        "summary": {
            "message": f"Found {posts_found} posts but only {qualified_posts} met quality criteria.",
            "confidence": "medium",
            "interpretation": (
                "Intent signals exist but engagement levels are too low "
                "to justify enrichment costs."
            )
        },

        "icp": icp_inputs,

        "search_coverage": {
            "queries_executed": sum(len(v) for v in intent_queries.values()),
            "posts_found": posts_found,
            "qualified_posts": qualified_posts,
            "qualification_rate": round(qualified_posts / posts_found * 100, 1) if posts_found > 0 else 0
        },

        "analysis": {
            "filter_reasons": filter_reasons,
            "reasoning": (
                "Posts had buying intent but insufficient engagement "
                "(likes, comments, shares) to indicate strong interest."
            )
        },

        "next_actions": [
            {
                "action": "lower_threshold",
                "label": "Lower Quality Threshold",
                "description": (
                    "Reduce minimum engagement requirements to include more posts."
                ),
                "warning": "May include lower-quality leads."
            },
            {
                "action": "wait_and_retry",
                "label": "Wait & Retry",
                "description": (
                    "Wait 7 days for posts to accumulate more engagement."
                ),
                "default": True
            },
            {
                "action": "switch_to_pipeline1",
                "label": "Switch to Quality Outreach",
                "description": (
                    "Run Pipeline 1 Verified for high-quality company-based discovery."
                )
            }
        ],

        "system_metadata": {
            "run_id": f"p3_{uuid.uuid4().hex[:8]}",
            "timestamp": datetime.utcnow().isoformat() + "Z",
            "retriable": True
        }
    }
    
    # Add raw data from Phase 1 and Phase 2 if available
    if posts_data:
        response["phase1_posts"] = posts_data
        response["phase1_posts_count"] = len(posts_data)
    
    if commenters_data is not None:  # Could be empty list []
        response["phase2_commenters"] = commenters_data
        response["phase2_commenters_count"] = len(commenters_data)
    
    return response


def build_success_response(
    icp_inputs: dict,
    intent_queries: dict,
    qualified_leads: list,
    scan_stats: dict,
    engagement_breakdown: dict
) -> dict:
    """
    Build response when high-intent leads are successfully found.
    
    Args:
        icp_inputs: ICP configuration
        intent_queries: Search queries executed
        qualified_leads: List of qualified leads with emails
        scan_stats: Statistics about posts scanned
        engagement_breakdown: Breakdown by engagement type (commenters, authors, likers)
        
    Returns:
        Dict with structured success response
    """
    return {
        "pipeline": "pipeline3_intent",
        "status": "SUCCESS",

        "summary": {
            "message": f"Found {len(qualified_leads)} high-intent leads ready for warm outreach.",
            "confidence": "high",
            "interpretation": (
                "Strong buying signals detected with qualified decision makers "
                "actively engaging with relevant topics."
            )
        },

        "icp": icp_inputs,

        "search_coverage": {
            "queries_executed": sum(len(v) for v in intent_queries.values()),
            "posts_scanned": scan_stats.get("posts_scanned", 0),
            "qualified_posts": scan_stats.get("qualified_posts", 0),
            "time_window_days": scan_stats.get("time_window_days", 30)
        },

        "results": {
            "total_leads": len(qualified_leads),
            "with_email": sum(1 for lead in qualified_leads if lead.get("email")),
            "engagement_breakdown": engagement_breakdown,
            "leads": qualified_leads
        },

        "quality_indicators": {
            "avg_intent_score": round(
                sum(lead.get("intent_score", 0) for lead in qualified_leads) / len(qualified_leads), 1
            ) if qualified_leads else 0,
            "engagement_types": engagement_breakdown,
            "decision_maker_rate": round(
                sum(1 for lead in qualified_leads if lead.get("is_decision_maker")) / len(qualified_leads) * 100, 1
            ) if qualified_leads else 0
        },

        "next_actions": [
            {
                "action": "send_warm_outreach",
                "label": "Send Warm Outreach",
                "description": (
                    "Immediately reach out referencing their LinkedIn activity."
                ),
                "default": True
            },
            {
                "action": "enrich_more",
                "label": "Enrich More Posts",
                "description": (
                    "Continue scanning for additional high-intent leads."
                )
            }
        ],

        "system_metadata": {
            "run_id": f"p3_{uuid.uuid4().hex[:8]}",
            "timestamp": datetime.utcnow().isoformat() + "Z",
            "retriable": False
        }
    }


# Global convenience functions
def no_intent_found(icp_inputs: dict, intent_queries: dict, scan_stats: dict, filter_stats: dict) -> dict:
    """Convenience wrapper for build_no_intent_response"""
    return build_no_intent_response(icp_inputs, intent_queries, scan_stats, filter_stats)


def low_quality_posts(icp_inputs: dict, intent_queries: dict, posts_found: int, qualified_posts: int, filter_reasons: dict) -> dict:
    """Convenience wrapper for build_low_quality_response"""
    return build_low_quality_response(icp_inputs, intent_queries, posts_found, qualified_posts, filter_reasons)


def success_with_leads(icp_inputs: dict, intent_queries: dict, qualified_leads: list, scan_stats: dict, engagement_breakdown: dict) -> dict:
    """Convenience wrapper for build_success_response"""
    return build_success_response(icp_inputs, intent_queries, qualified_leads, scan_stats, engagement_breakdown)


# Test function
if __name__ == "__main__":
    print("Response Builder - Pipeline 3 Intent-Based Discovery")
    print("=" * 60)
    
    # Test no intent response
    test_response = build_no_intent_response(
        icp_inputs={
            "industry": "Healthcare",
            "pain_points": "Patient data management",
            "titles": "CTO, VP IT"
        },
        intent_queries={
            "pain": ["healthcare data management challenges"],
            "solution": ["looking for patient data software"],
            "change": ["switching from legacy EMR"]
        },
        scan_stats={
            "posts_scanned": 50,
            "time_window_days": 30
        },
        filter_stats={
            "vendor_posts": 15,
            "thought_leadership": 20,
            "low_engagement": 10,
            "no_intent_keywords": 5
        }
    )
    
    print("\n📋 No Intent Response Example:")
    print(f"Status: {test_response['status']}")
    print(f"Message: {test_response['summary']['message']}")
    print(f"Queries Executed: {test_response['search_coverage']['queries_executed']}")
    print(f"Posts Scanned: {test_response['search_coverage']['posts_scanned']}")
    print(f"\nNext Actions:")
    for action in test_response['next_actions']:
        default = " (DEFAULT)" if action.get('default') else ""
        print(f"  - {action['label']}{default}: {action['description']}")
    
    print("\n✅ Response builder working correctly!")
