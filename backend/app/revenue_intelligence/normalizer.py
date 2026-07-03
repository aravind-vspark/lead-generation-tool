"""Normalize Pipeline 3 leads into the Unified Lead Graph schema."""

from typing import Any, Dict

from .dedupe import lead_identity
from .meeting_agent import recommend_outreach
from .scoring import score_revenue_lead


def normalize_pipeline3_lead(lead: Dict[str, Any], icp_inputs: Dict[str, Any] = None) -> Dict:
    analysis = lead.get("intent_analysis") or {}
    signals = analysis.get("signals_found") or lead.get("signals_found") or []
    signal_description = lead.get("comment_text") or lead.get("post_context") or ""

    normalized = {
        "id": "",
        "person": {
            "name": lead.get("name", ""),
            "title": lead.get("title", ""),
            "linkedin_url": lead.get("linkedin_url", ""),
            "email": lead.get("email"),
            "phone": lead.get("phone"),
            "location": lead.get("location", ""),
        },
        "account": {
            "name": lead.get("company", "") or lead.get("company_name", ""),
            "domain": lead.get("company_domain", ""),
            "industry": lead.get("industry", ""),
            "company_size": lead.get("company_size"),
            "location": lead.get("company_location", ""),
        },
        "signals": [
            {
                "type": lead.get("engagement_type", "linkedin_engagement"),
                "description": signal_description,
                "source": lead.get("collector_provider", "linkedin"),
                "source_url": lead.get("source_post", ""),
                "score": int(analysis.get("intent_score") or lead.get("intent_score") or 0),
                "metadata": {
                    "signals_found": signals,
                    "intent_source": lead.get("intent_source"),
                    "intent_type": lead.get("intent_type"),
                    "icp": icp_inputs or {},
                },
            }
        ],
        "source_pipeline": "pipeline3",
        "intent_score": int(analysis.get("intent_score") or lead.get("intent_score") or 0),
        "fit_score": 0,
        "revenue_score": 0,
        "meeting_probability": 0,
        "recommended_action": "",
        "raw": lead,
    }
    normalized["id"] = lead_identity(normalized)
    normalized = score_revenue_lead(normalized)
    normalized["recommended_action"] = recommend_outreach(normalized)
    return normalized
