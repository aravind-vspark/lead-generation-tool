"""
Unified revenue intelligence layer.

Normalizes lead outputs from all pipelines and assigns a cross-pipeline revenue
score, tier, buying stage, and next best action without external API calls.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from statistics import mean
from typing import Any, Dict, Iterable, List, Optional, Tuple


REVENUE_INTELLIGENCE_VERSION = "2026.06.07"

EXECUTIVE_KEYWORDS = (
    "ceo",
    "chief executive",
    "founder",
    "co-founder",
    "owner",
    "president",
    "managing director",
)
TECH_EXECUTIVE_KEYWORDS = (
    "cto",
    "chief technology",
    "chief technical",
    "vp engineering",
    "head of engineering",
    "vp technology",
    "head of technology",
)
REVENUE_EXECUTIVE_KEYWORDS = (
    "cro",
    "chief revenue",
    "vp sales",
    "vice president sales",
    "head of sales",
    "sales director",
    "director of sales",
    "chief marketing",
    "cmo",
    "vp marketing",
    "head of marketing",
    "demand generation",
    "growth",
)
SENIOR_KEYWORDS = (
    "director",
    "vp",
    "vice president",
    "head of",
    "principal",
    "senior",
)

HIGH_FIT_INDUSTRIES = (
    "saas",
    "software",
    "fintech",
    "healthcare",
    "ai",
    "machine learning",
    "it services",
    "technology",
    "manufacturing",
    "real estate",
    "professional services",
)

HIGH_INTENT_TERMS = (
    "looking for",
    "recommend",
    "alternative",
    "evaluating",
    "switching",
    "replacement",
    "need",
    "pain",
    "manual",
    "inefficient",
    "struggling",
    "frustrated",
    "budget",
)

CHANGE_EVENT_TERMS = (
    "funding",
    "series a",
    "series b",
    "series c",
    "raised",
    "hiring",
    "expansion",
    "launch",
    "partnership",
    "growth",
    "ipo",
    "acquired",
)


def build_revenue_intelligence(
    results: Dict[str, Any],
    icp_config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Return a revenue-intelligence payload for a pipeline results object."""
    safe_results = results or {}
    pipeline = safe_results.get("pipeline") or safe_results.get("pipeline_type") or "unknown"
    leads = safe_results.get("leads") or []
    analyzed = [
        analyze_lead(lead, pipeline=pipeline, icp_config=icp_config or {})
        for lead in leads
        if isinstance(lead, dict)
    ]

    return {
        "version": REVENUE_INTELLIGENCE_VERSION,
        "generated_at": datetime.utcnow().isoformat(),
        "pipeline": pipeline,
        "summary": summarize_revenue_intelligence(analyzed),
        "leads": analyzed,
    }


def attach_revenue_intelligence(
    results: Dict[str, Any],
    icp_config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Annotate a pipeline results object with unified revenue intelligence."""
    enriched = deepcopy(results or {})
    intelligence = build_revenue_intelligence(enriched, icp_config=icp_config)
    enriched["revenue_intelligence"] = {
        key: value for key, value in intelligence.items() if key != "leads"
    }
    enriched["leads"] = intelligence["leads"]
    enriched["total_leads"] = len(enriched["leads"])
    return enriched


def analyze_lead(
    lead: Dict[str, Any],
    pipeline: str = "unknown",
    icp_config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Score one lead and return the original lead plus scalar intelligence fields."""
    annotated = deepcopy(lead)
    icp_config = icp_config or {}
    features = _extract_features(annotated, pipeline, icp_config)

    score_parts = {
        "intent": _score_intent(features),
        "contact": _score_contact(features),
        "persona": _score_persona(features),
        "company_fit": _score_company_fit(features),
        "revenue_context": _score_revenue_context(features),
        "source_quality": _score_source_quality(features),
        "company_quality": _score_company_quality(features),
        "technology_fit": _score_technology_fit(features),
        "growth_signal": _score_growth_signal(features),
        "business_model_fit": _score_business_model_fit(features),
    }

    revenue_score = round(
        score_parts["intent"] * 0.22
        + score_parts["contact"] * 0.15
        + score_parts["persona"] * 0.17
        + score_parts["company_fit"] * 0.14
        + score_parts["revenue_context"] * 0.10
        + score_parts["source_quality"] * 0.06
        + score_parts["company_quality"] * 0.07
        + score_parts["technology_fit"] * 0.04
        + score_parts["growth_signal"] * 0.03
        + score_parts["business_model_fit"] * 0.02
    )

    tier = _tier_for_score(revenue_score)
    buying_stage = _buying_stage(features, revenue_score)
    next_best_action = _next_best_action(features, tier, buying_stage)
    reasons = _build_reasons(features, score_parts, tier, buying_stage)
    missing_fields = _missing_fields(features)

    role_norm = str(features.get("title") or "").lower()
    is_exec_role = any(t in role_norm for t in ["ceo", "founder", "president", "vp", "director", "head of", "c-level"])
    temp = "hot" if (tier in {"hot", "high"} or revenue_score >= 70 or (revenue_score >= 60 and is_exec_role)) else ("warm" if (tier == "medium" or revenue_score >= 45) else "cold")

    annotated["revenue_score"] = revenue_score
    annotated["revenue_tier"] = tier
    annotated["lead_temperature"] = temp
    annotated["buying_stage"] = buying_stage
    annotated["next_best_action"] = next_best_action
    annotated["revenue_signals"] = reasons[:6]
    annotated["revenue_intelligence"] = {
        "score": revenue_score,
        "tier": tier,
        "buying_stage": buying_stage,
        "next_best_action": next_best_action,
        "score_parts": score_parts,
        "signals": reasons[:6],
        "missing_fields": missing_fields,
        "normalized": {
            "pipeline": pipeline,
            "name": features["name"],
            "title": features["title"],
            "company": features["company"],
            "email": features["email"],
            "linkedin_url": features["linkedin_url"],
            "industry": features["industry"],
        },
    }
    return annotated


def summarize_revenue_intelligence(leads: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Aggregate revenue intelligence metrics for a list of analyzed leads."""
    scores = [lead.get("revenue_score", 0) for lead in leads]
    with_email = sum(1 for lead in leads if _present(lead.get("email")))
    tier_counts = _count_by(leads, "revenue_tier")
    temp_counts = _count_by(leads, "lead_temperature")
    action_counts = _count_by(leads, "next_best_action")
    stage_counts = _count_by(leads, "buying_stage")

    return {
        "total_leads": len(leads),
        "average_revenue_score": round(mean(scores), 1) if scores else 0,
        "with_email": with_email,
        "email_coverage_pct": round(with_email / len(leads) * 100, 1) if leads else 0,
        "hot_or_high": tier_counts.get("hot", 0) + tier_counts.get("high", 0),
        "hot_leads_count": temp_counts.get("hot", 0),
        "warm_leads_count": temp_counts.get("warm", 0),
        "cold_leads_count": temp_counts.get("cold", 0),
        "temperature_breakdown": temp_counts,
        "tier_breakdown": tier_counts,
        "buying_stage_breakdown": stage_counts,
        "next_best_action_breakdown": action_counts,
        "top_leads": [
            {
                "name": lead.get("name"),
                "company": lead.get("company") or lead.get("company_name"),
                "title": lead.get("title"),
                "revenue_score": lead.get("revenue_score"),
                "revenue_tier": lead.get("revenue_tier"),
                "next_best_action": lead.get("next_best_action"),
            }
            for lead in sorted(leads, key=lambda item: item.get("revenue_score", 0), reverse=True)[:5]
        ],
        "company_profiles": sum(1 for lead in leads if lead.get("company_profile") or lead.get("company_intelligence")),
    }


def _extract_features(lead: Dict[str, Any], pipeline: str, icp_config: Dict[str, Any]) -> Dict[str, Any]:
    company_obj = lead.get("company") if isinstance(lead.get("company"), dict) else {}
    enrichment = lead.get("enrichment_data") if isinstance(lead.get("enrichment_data"), dict) else {}
    revenue_intelligence = lead.get("revenue_intelligence") if isinstance(lead.get("revenue_intelligence"), dict) else {}
    company_profile = lead.get("company_profile") if isinstance(lead.get("company_profile"), dict) else {}
    company_intelligence = lead.get("company_intelligence") if isinstance(lead.get("company_intelligence"), dict) else {}
    classifications = (
        company_intelligence.get("classifications")
        or company_profile.get("classifications")
        or []
    )
    company_signals = (
        company_intelligence.get("signals")
        or company_profile.get("signals")
        or []
    )
    technologies = (
        company_intelligence.get("technologies")
        or company_profile.get("technologies")
        or enrichment.get("tech_stack")
        or []
    )

    text_fragments = [
        lead.get("signals_found"),
        lead.get("signal_description"),
        lead.get("summary"),
        lead.get("intent_source"),
        lead.get("intent_type"),
        lead.get("engagement_type"),
        lead.get("industry"),
        company_obj.get("industry"),
        company_profile.get("description"),
        company_profile.get("business_model"),
        company_profile.get("industry"),
        technologies,
        classifications,
        company_signals,
        enrichment.get("funding"),
        enrichment.get("summary"),
        revenue_intelligence.get("notes"),
    ]

    raw_score = (
        lead.get("intent_score")
        or lead.get("confidence_score")
        or lead.get("priority_score")
        or lead.get("score")
    )

    return {
        "pipeline": pipeline,
        "name": _clean_string(lead.get("name") or lead.get("contact_name")),
        "title": _clean_string(lead.get("title")),
        "company": _clean_string(lead.get("company_name") or lead.get("company") or company_obj.get("name")),
        "email": _clean_string(lead.get("email")),
        "linkedin_url": _clean_string(lead.get("linkedin_url")),
        "industry": _clean_string(lead.get("industry") or company_obj.get("industry") or company_profile.get("industry") or company_intelligence.get("industry")),
        "company_size": lead.get("company_size") or company_obj.get("size") or company_obj.get("num_employees") or company_profile.get("employee_count"),
        "company_profile_present": bool(company_profile or company_intelligence),
        "company_confidence": company_intelligence.get("confidence") or company_profile.get("confidence") or 0,
        "business_model": _clean_string(company_intelligence.get("business_model") or company_profile.get("business_model")),
        "technologies": technologies if isinstance(technologies, list) else [],
        "classifications": classifications if isinstance(classifications, list) else [],
        "company_signals": company_signals if isinstance(company_signals, list) else [],
        "native_score": _normalize_score(raw_score),
        "tier": str(lead.get("tier") or lead.get("priority") or "").lower(),
        "engagement_type": str(lead.get("engagement_type") or "").lower(),
        "signals_text": _flatten_text(text_fragments),
        "icp_titles": _split_csv(icp_config.get("titles")),
        "icp_domains": _split_csv(icp_config.get("domains")),
        "icp_topic": _clean_string(icp_config.get("topic")),
        "has_phone": _present(lead.get("phone") or lead.get("phone_number")),
    }


def _score_intent(features: Dict[str, Any]) -> int:
    if "pipeline3" in features["pipeline"]:
        base = max(features["native_score"], 55)
    elif features["native_score"]:
        base = features["native_score"]
    else:
        base = 35

    text = features["signals_text"].lower()
    if any(term in text for term in HIGH_INTENT_TERMS):
        base += 18
    if features["engagement_type"] == "commenter":
        base += 10
    if features["tier"] in ("platinum", "hot"):
        base += 14
    elif features["tier"] in ("gold", "high"):
        base += 8

    return _clamp(base)


def _score_contact(features: Dict[str, Any]) -> int:
    score = 20
    if _present(features["email"]):
        score += 45
    if _present(features["linkedin_url"]):
        score += 25
    if features["has_phone"]:
        score += 10
    return _clamp(score)


def _score_persona(features: Dict[str, Any]) -> int:
    title = features["title"].lower()
    if not title:
        return 30

    score = 35
    if any(keyword in title for keyword in EXECUTIVE_KEYWORDS):
        score = 92
    elif any(keyword in title for keyword in REVENUE_EXECUTIVE_KEYWORDS):
        score = 88
    elif any(keyword in title for keyword in TECH_EXECUTIVE_KEYWORDS):
        score = 84
    elif any(keyword in title for keyword in SENIOR_KEYWORDS):
        score = 72

    if _matches_icp_title(title, features["icp_titles"]):
        score += 10
    return _clamp(score)


def _score_company_fit(features: Dict[str, Any]) -> int:
    score = 45
    industry = features["industry"].lower()
    topic = features["icp_topic"].lower()
    domains = " ".join(features["icp_domains"]).lower()

    if industry and any(token in industry for token in HIGH_FIT_INDUSTRIES):
        score += 18
    if industry and domains and any(part and part in industry for part in _split_words(domains)):
        score += 16
    if topic and any(part and part in features["signals_text"].lower() for part in _split_words(topic)):
        score += 8
    if _company_size_score(features["company_size"]) > 0:
        score += _company_size_score(features["company_size"])

    return _clamp(score)


def _score_revenue_context(features: Dict[str, Any]) -> int:
    text = features["signals_text"].lower()
    score = 40
    if any(term in text for term in CHANGE_EVENT_TERMS):
        score += 28
    if any(term in text for term in HIGH_INTENT_TERMS):
        score += 16
    if features["company_size"]:
        score += _company_size_score(features["company_size"])
    return _clamp(score)


def _score_source_quality(features: Dict[str, Any]) -> int:
    pipeline = features["pipeline"]
    native = features["native_score"]
    if "pipeline1" in pipeline:
        score = 76
    elif "pipeline3" in pipeline:
        score = 82
    elif "pipeline2" in pipeline:
        score = 62
    else:
        score = 50
    if native:
        score = round((score + native) / 2)
    return _clamp(score)


def _score_company_quality(features: Dict[str, Any]) -> int:
    score = 35
    if features["company_profile_present"]:
        score += 18
    if features["company_confidence"]:
        score += round(_normalize_score(features["company_confidence"]) * 0.22)
    if features["industry"]:
        score += 8
    if features["company_size"]:
        score += 6
    if features["classifications"]:
        score += min(len(features["classifications"]) * 4, 16)
    if features["company_signals"]:
        score += min(len(features["company_signals"]) * 5, 18)
    return _clamp(score)


def _score_technology_fit(features: Dict[str, Any]) -> int:
    technologies = [str(item).lower() for item in features["technologies"]]
    topic = features["icp_topic"].lower()
    domains = " ".join(features["icp_domains"]).lower()
    score = 42
    if technologies:
        score += 18
    if any(term in topic or term in domains for term in ("ai", "automation", "software", "saas", "data", "cloud")):
        score += 10
    if any(tech in topic or tech in domains for tech in technologies):
        score += 18
    if any(tech in {"openai", "aws", "azure", "google cloud", "salesforce", "hubspot"} for tech in technologies):
        score += 8
    return _clamp(score)


def _score_growth_signal(features: Dict[str, Any]) -> int:
    text = features["signals_text"].lower()
    score = 38
    if any(term in text for term in ("funding", "raised", "series a", "series b", "investment")):
        score += 26
    if any(term in text for term in ("hiring", "open role", "careers", "headcount")):
        score += 20
    if any(term in text for term in ("expansion", "growth", "new market", "launch", "partnership")):
        score += 18
    if features["company_signals"]:
        score += min(len(features["company_signals"]) * 4, 12)
    return _clamp(score)


def _score_business_model_fit(features: Dict[str, Any]) -> int:
    model = features["business_model"].lower()
    text = f"{features['signals_text']} {' '.join(features['icp_domains'])} {features['icp_topic']}".lower()
    score = 42
    if model:
        score += 14
    if "saas" in model and "saas" in text:
        score += 24
    if "b2b" in model and any(term in text for term in ("b2b", "business", "enterprise")):
        score += 18
    if "services" in model and any(term in text for term in ("service", "agency", "consulting")):
        score += 12
    for item in features["classifications"]:
        label = str(item.get("label") or item.get("classification") or "").lower()
        value = _normalize_score(item.get("score") or item.get("confidence") or 0)
        if label and label in text:
            score += min(round(value * 0.12), 12)
    return _clamp(score)


def _tier_for_score(score: int) -> str:
    if score >= 82:
        return "hot"
    if score >= 68:
        return "high"
    if score >= 50:
        return "medium"
    return "low"


def _buying_stage(features: Dict[str, Any], score: int) -> str:
    text = features["signals_text"].lower()
    if any(term in text for term in ("evaluating", "switching", "budget", "contract", "replacement")):
        return "evaluation"
    if any(term in text for term in ("looking for", "recommend", "alternative", "need")):
        return "active_research"
    if "pipeline3" in features["pipeline"] or score >= 78:
        return "problem_aware"
    return "prospecting"


def _next_best_action(features: Dict[str, Any], tier: str, buying_stage: str) -> str:
    if not _present(features["email"]):
        if _present(features["linkedin_url"]):
            return "enrich_email_from_linkedin"
        return "research_contact_path"
    if tier == "hot" or buying_stage in ("evaluation", "active_research"):
        return "send_personalized_outreach"
    if tier == "high":
        return "queue_priority_sequence"
    if tier == "medium":
        return "add_to_nurture_sequence"
    return "hold_for_low_touch_campaign"


def _build_reasons(
    features: Dict[str, Any],
    score_parts: Dict[str, int],
    tier: str,
    buying_stage: str,
) -> List[str]:
    reasons = []
    if score_parts["intent"] >= 75:
        reasons.append("strong buying intent signal")
    if score_parts["persona"] >= 80:
        reasons.append("senior decision-maker persona")
    if score_parts["contact"] >= 80:
        reasons.append("complete email and LinkedIn contact path")
    elif _present(features["linkedin_url"]):
        reasons.append("LinkedIn contact path available")
    if score_parts["company_fit"] >= 70:
        reasons.append("strong ICP or industry fit")
    if score_parts["revenue_context"] >= 70:
        reasons.append("revenue or change-event context detected")
    if score_parts.get("company_quality", 0) >= 70:
        reasons.append("rich company profile available")
    if score_parts.get("technology_fit", 0) >= 70:
        reasons.append("technology context aligns with ICP")
    if score_parts.get("growth_signal", 0) >= 70:
        reasons.append("growth, hiring, funding, launch, or partnership signal")
    if score_parts.get("business_model_fit", 0) >= 70:
        reasons.append("business model aligns with ICP")
    if "pipeline3" in features["pipeline"]:
        reasons.append("intent-led discovery source")
    elif "pipeline1" in features["pipeline"]:
        reasons.append("verified quality-source lead")
    elif "pipeline2" in features["pipeline"]:
        reasons.append("volume-source lead normalized for revenue fit")
    reasons.append(f"{tier} tier, {buying_stage} stage")
    return reasons


def _missing_fields(features: Dict[str, Any]) -> List[str]:
    missing = []
    for key in ("email", "linkedin_url", "title", "company", "industry"):
        if not _present(features.get(key)):
            missing.append(key)
    if not features.get("company_profile_present"):
        missing.append("company_profile")
    return missing


def _normalize_score(value: Any) -> int:
    try:
        score = float(value)
    except (TypeError, ValueError):
        return 0
    if score <= 1:
        score *= 100
    return _clamp(score)


def _company_size_score(value: Any) -> int:
    if value is None:
        return 0
    text = str(value).lower().replace(",", "")
    ranges: Iterable[Tuple[str, int]] = (
        ("1001", 6),
        ("1000+", 6),
        ("501", 10),
        ("201", 12),
        ("51", 10),
        ("11", 6),
    )
    for marker, score in ranges:
        if marker in text:
            return score
    digits = "".join(ch for ch in text if ch.isdigit())
    if not digits:
        return 0
    count = int(digits)
    if 51 <= count <= 1000:
        return 12
    if 11 <= count < 51:
        return 6
    if count > 1000:
        return 6
    return 0


def _matches_icp_title(title: str, icp_titles: List[str]) -> bool:
    if not title or not icp_titles:
        return False
    return any(target.lower() in title or title in target.lower() for target in icp_titles)


def _count_by(leads: List[Dict[str, Any]], key: str) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for lead in leads:
        value = lead.get(key) or "unknown"
        counts[value] = counts.get(value, 0) + 1
    return counts


def _split_csv(value: Any) -> List[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if not value:
        return []
    return [part.strip() for part in str(value).split(",") if part.strip()]


def _split_words(value: str) -> List[str]:
    return [part.strip().lower() for part in value.replace(",", " ").split() if len(part.strip()) > 2]


def _flatten_text(values: Iterable[Any]) -> str:
    chunks: List[str] = []
    for value in values:
        if isinstance(value, list):
            chunks.extend(str(item) for item in value)
        elif isinstance(value, dict):
            chunks.extend(str(item) for item in value.values())
        elif value:
            chunks.append(str(value))
    return " ".join(chunks)


def _clean_string(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, dict):
        return _clean_string(value.get("name"))
    text = str(value).strip()
    return "" if text.upper() in {"N/A", "NONE", "NULL"} else text


def _present(value: Any) -> bool:
    return bool(_clean_string(value))


def _clamp(value: Any, minimum: int = 0, maximum: int = 100) -> int:
    return max(minimum, min(maximum, int(round(float(value)))))
