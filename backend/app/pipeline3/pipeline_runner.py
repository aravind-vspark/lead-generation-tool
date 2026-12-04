"""Pipeline 3 LinkedIn intent runner."""

import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    def load_dotenv(*args, **kwargs):
        return False

load_dotenv()
logger = logging.getLogger(__name__)

from backend.app.collectors.linkedin_collector import get_linkedin_collector
from backend.app.pipeline3.apollo_enrichment import ApolloEnricher
from backend.app.pipeline3.company_domain_resolver import CompanyDomainResolver
from backend.app.pipeline3.intent_scoring_engine import IntentScoringEngine
from backend.app.pipeline3.social_intent_analyzer import SocialIntentAnalyzer
from backend.app.revenue_intelligence import LeadGraphStore, normalize_pipeline3_lead

from backend.app.core.db_paths import P3_SEEN_LEADS_PATH, P3_QUERY_CACHE_PATH

BASE_DIR = Path(__file__).parent
SEEN_LEADS_FILE = P3_SEEN_LEADS_PATH
QUERY_CACHE_FILE = P3_QUERY_CACHE_PATH

MAX_LEADS_TO_SCORE = int(os.getenv("MAX_LEADS_TO_SCORE", "80"))
MAX_LEADS_TO_ENRICH = int(os.getenv("MAX_P3_LEADS_TO_ENRICH", os.getenv("MAX_LEADS_TO_ENRICH", "50")))
MIN_INTENT_SCORE_FOR_ENRICHMENT = int(os.getenv("MIN_INTENT_SCORE_FOR_ENRICHMENT", "45"))
LINKEDIN_COLLECTOR_PROVIDER = os.getenv("LINKEDIN_COLLECTOR_PROVIDER", "apify")
LINKEDIN_COLLECTOR_FALLBACK = os.getenv("LINKEDIN_COLLECTOR_FALLBACK", "serpapi")
DISABLED_COLLECTOR_PROVIDERS = {"playwright"}
P3_ENABLE_ALT_CONTACT_SEARCH = os.getenv("P3_ENABLE_ALT_CONTACT_SEARCH", "true").lower() in {"1", "true", "yes"}
P3_MAX_ALT_CONTACTS_PER_ACCOUNT = int(os.getenv("P3_MAX_ALT_CONTACTS_PER_ACCOUNT", "2"))
P3_INCLUDE_SEEN_LEADS = os.getenv("P3_INCLUDE_SEEN_LEADS", "true").lower() in {"1", "true", "yes"}
P3_KEEP_LINKEDIN_READY_PERSONAS = os.getenv("P3_KEEP_LINKEDIN_READY_PERSONAS", "true").lower() in {"1", "true", "yes"}
P3_RETURN_REVIEW_SIGNALS = os.getenv("P3_RETURN_REVIEW_SIGNALS", "true").lower() in {"1", "true", "yes"}
P3_ENABLE_PROVIDER_RESCUE = os.getenv("P3_ENABLE_PROVIDER_RESCUE", "true").lower() in {"1", "true", "yes"}
P3_AUTHOR_TOPIC_FIT_THRESHOLD = int(os.getenv("P3_AUTHOR_TOPIC_FIT_THRESHOLD", "3"))
P3_COMMENT_DIRECT_INTENT_THRESHOLD = int(os.getenv("P3_COMMENT_DIRECT_INTENT_THRESHOLD", "75"))
P3_ACCOUNT_ROUTE_INTENT_THRESHOLD = int(os.getenv("P3_ACCOUNT_ROUTE_INTENT_THRESHOLD", "45"))

INTENT_EMAIL_READY = "INTENT_EMAIL_READY"
INTENT_LINKEDIN_READY = "INTENT_LINKEDIN_READY"
ACCOUNT_INTENT_ALT_CONTACT = "ACCOUNT_INTENT_ALT_CONTACT"
LINKEDIN_SERP_INTENT_RESCUE = "LINKEDIN_SERP_INTENT_RESCUE"
REVIEW_SIGNAL = "REVIEW_SIGNAL"
POST_AUTHOR_TOPIC_INTENT = "post_author_topic_intent"
COMMENTER_DIRECT_INTENT = "commenter_direct_intent"
ACCOUNT_LEVEL_INTENT = "account_level_intent"
DROP_SIGNAL = "drop_signal"


def _csv_values(value: Any) -> List[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return [part.strip() for part in str(value or "").split(",") if part.strip()]


def _present(value: Any) -> bool:
    text = str(value or "").strip()
    return bool(text and text.upper() != "N/A" and text.lower() not in {"none", "null", "unknown"})


def _has_email(lead: Dict) -> bool:
    email = str(lead.get("email") or "").strip()
    return bool(email and email.upper() != "N/A" and "@" in email)


def _is_usable_profile_url(url: Any) -> bool:
    return "linkedin.com/in/" in str(url or "").strip().lower()


def _requested_lead_limit(icp_inputs: Dict) -> int:
    try:
        requested = int(icp_inputs.get("num_leads") or MAX_LEADS_TO_ENRICH)
    except Exception:
        requested = MAX_LEADS_TO_ENRICH
    return max(1, min(requested, MAX_LEADS_TO_ENRICH))


def _compact_topic(topic: str) -> str:
    words = [
        word
        for word in "".join(ch if ch.isalnum() else " " for ch in str(topic or "").lower()).split()
        if word not in {"for", "in", "with", "and", "the", "a", "an"}
    ]
    return " ".join(words[:4]) if words else "automation"


def _first_csv_value(value: str) -> str:
    return (value or "").split(",", 1)[0].strip().lower()


def clean_query(query: str) -> str:
    lowered = str(query or "").lower()
    for phrase in [
        "struggling with", "looking for", "switching from", "frustrated by",
        "frustrated with", "any recommendations for", "evaluating options for",
        "i am", "we are", "help me", "help us", "i need", "we need",
    ]:
        lowered = lowered.replace(phrase, "")
    return " ".join(lowered.split()).strip()


def generate_query_packs(icp_inputs: Dict) -> Dict[str, List[str]]:
    topic = _compact_topic(icp_inputs.get("topic", ""))
    domain = _first_csv_value(icp_inputs.get("domains") or icp_inputs.get("domain") or icp_inputs.get("industries") or "")
    if not domain:
        domain = "business"
    return {
        "pain_queries": [f"{topic} {domain} problems", f"{topic} {domain} challenges", f"manual {domain} automation"],
        "solution_seeking_queries": [f"{topic} recommendations", f"best {topic} tool", f"{domain} automation platform"],
        "change_trigger_queries": [f"switching {topic} platform", f"replace {domain} automation", f"{topic} alternatives"],
    }


def load_query_cache() -> Dict:
    if not QUERY_CACHE_FILE.exists():
        return {}
    try:
        cache = json.loads(QUERY_CACHE_FILE.read_text(encoding="utf-8"))
        return cache if isinstance(cache, dict) else {}
    except Exception:
        return {}


def save_query_cache(cache: Dict) -> None:
    try:
        QUERY_CACHE_FILE.write_text(json.dumps(cache, indent=2), encoding="utf-8")
    except Exception as exc:
        logger.debug("Could not write Pipeline 3 query cache: %s", exc)


def load_seen() -> set:
    if not SEEN_LEADS_FILE.exists():
        return set()
    try:
        data = json.loads(SEEN_LEADS_FILE.read_text(encoding="utf-8"))
        return set(data if isinstance(data, list) else [])
    except Exception:
        return set()


def save_seen(data: set) -> None:
    try:
        SEEN_LEADS_FILE.write_text(json.dumps(sorted(data)), encoding="utf-8")
    except Exception as exc:
        logger.debug("Could not write Pipeline 3 seen cache: %s", exc)


def detect_intent_type(icp: Dict) -> str:
    topic = str(icp.get("topic") or "").lower()
    if any(term in topic for term in ["tool", "software", "platform", "automation", "crm", "saas"]):
        return "solution_search"
    if any(term in topic for term in ["hire", "recruit", "developer", "engineer"]):
        return "hiring"
    if any(term in topic for term in ["service", "agency", "consulting", "outsource"]):
        return "service_search"
    return "general"


def _title_family(title: str) -> str:
    text = str(title or "").lower()
    if any(term in text for term in ["marketing", "growth", "demand", "email", "campaign", "brand"]):
        return "marketing"
    if any(term in text for term in ["sales", "revenue", "business development", "sdr", "gtm", "cro", "revops"]):
        return "revenue"
    if any(term in text for term in ["operation", "service", "dispatch", "field", "facility", "facilities", "coo"]):
        return "operations"
    if any(term in text for term in ["technology", "engineering", "digital", "data", "cto", "cio", "product"]):
        return "technical"
    if any(term in text for term in ["ceo", "founder", "owner", "president", "managing director"]):
        return "executive"
    return "general"


def _expanded_title_candidates(icp_inputs: Dict) -> List[str]:
    requested = _csv_values(icp_inputs.get("titles"))
    families = {_title_family(title) for title in requested} or {"general"}
    persona_map = {
        "marketing": ["CMO", "VP Marketing", "Head of Marketing", "Growth Manager", "Demand Generation Manager", "Marketing Operations Manager", "Email Marketing Manager", "Lifecycle Marketing Manager"],
        "revenue": ["CRO", "VP Sales", "Head of Sales", "Head of Sales Development", "Director Revenue Operations", "Revenue Operations Manager", "VP Business Development", "Growth Manager", "GTM Manager"],
        "operations": ["COO", "VP Operations", "Operations Director", "Service Operations Director", "Field Service Director", "Dispatch Manager", "Facilities Manager", "Director of Business Operations", "General Manager"],
        "technical": ["CTO", "CIO", "Chief Digital Officer", "VP Engineering", "Head of Engineering", "IT Director", "Digital Transformation Director", "Data Director"],
        "executive": ["CEO", "Founder", "Co-Founder", "Owner", "President", "Managing Director", "General Manager"],
        "general": ["CEO", "Founder", "VP Operations", "Head of Growth", "Director", "General Manager"],
    }
    expanded = list(requested)
    for family in families:
        expanded.extend(persona_map.get(family, persona_map["general"]))
    seen = set()
    output = []
    for title in expanded:
        key = title.lower().strip()
        if key and key not in seen:
            seen.add(key)
            output.append(title)
    return output[:28]


def _title_match_type(title: str, icp_inputs: Dict) -> str:
    title_norm = str(title or "").lower()
    requested = _csv_values(icp_inputs.get("titles"))
    if not title_norm:
        return "title_unknown"
    for target in requested:
        target_norm = target.lower()
        if target_norm and (target_norm in title_norm or title_norm in target_norm):
            return "requested_title"
    target_families = {_title_family(target) for target in requested}
    if _title_family(title_norm) in target_families:
        return "relevant_alternate_title"
    return "broadened_title"


def _is_buyer_level_title(title: str) -> bool:
    title_norm = str(title or "").lower()
    if not title_norm:
        return False

    blocked_low_level = [
        "student", "intern", "candidate", "technician", "engineer",
        "specialist", "coordinator", "associate", "assistant", "analyst",
    ]
    senior_terms = [
        "ceo", "coo", "cto", "cio", "cmo", "cro", "chief", "founder",
        "owner", "president", "vp", "vice president", "head", "director",
        "manager", "lead", "principal", "partner", "executive",
    ]
    if any(term in title_norm for term in senior_terms):
        return True
    return not any(term in title_norm for term in blocked_low_level)


def _is_target_buyer_persona(lead: Dict, icp_inputs: Dict) -> bool:
    match_type = lead.get("icp_title_match_type") or _title_match_type(lead.get("title"), icp_inputs)
    lead["icp_title_match_type"] = match_type
    if match_type == "requested_title":
        return True
    if match_type == "relevant_alternate_title":
        return _is_buyer_level_title(lead.get("title"))
    return False


def _meaningful_tokens(*values: Any) -> set:
    stop = {
        "with", "from", "that", "this", "into", "your", "their", "about",
        "have", "will", "what", "when", "where", "just", "more", "most",
        "and", "for", "the", "automation", "solution", "solutions", "service",
        "services", "management", "platform", "software", "workflow", "workflows",
        "business", "company", "companies", "linkedin", "using", "used", "field",
    }
    tokens = set()
    for value in values:
        for token in re.findall(r"[a-z0-9]+", str(value or "").lower()):
            if len(token) >= 4 and token not in stop:
                tokens.add(token)
    return tokens


def _icp_semantic_terms(icp_inputs: Dict) -> List[str]:
    raw_values = [
        icp_inputs.get("topic"),
        icp_inputs.get("domains"),
        icp_inputs.get("domain"),
        icp_inputs.get("industries"),
    ]
    terms: List[str] = []
    for value in raw_values:
        text = str(value or "").lower()
        for item in _csv_values(value):
            item_norm = re.sub(r"\s+", " ", item.lower()).strip()
            if len(item_norm) >= 4:
                terms.append(item_norm)
        for phrase in [
            "field service",
            "dispatch",
            "dispatch optimization",
            "scheduling",
            "facilities management",
            "facility management",
            "hvac",
            "email marketing",
            "sales prospecting",
            "revenue operations",
            "predictive maintenance",
            "customer support",
            "call center",
            "quality assurance",
            "lead generation",
        ]:
            if phrase in text:
                terms.append(phrase)
    terms.extend(sorted(_meaningful_tokens(*raw_values)))
    seen = set()
    output = []
    for term in terms:
        key = term.lower().strip()
        if key and key not in seen:
            seen.add(key)
            output.append(key)
    return output[:35]


def _signal_text(lead: Dict, include_identity: bool = False) -> str:
    parts = [
        lead.get("comment_text"),
        lead.get("post_context"),
        lead.get("post_text"),
        lead.get("source_post"),
    ]
    if include_identity:
        parts.extend([lead.get("title"), lead.get("company"), lead.get("company_name")])
    return " ".join(str(part or "") for part in parts).lower()


def _semantic_fit(lead: Dict, icp_inputs: Dict) -> Dict[str, Any]:
    text = _signal_text(lead, include_identity=True)
    text_tokens = _meaningful_tokens(text)
    hits = []
    score = 0
    for term in _icp_semantic_terms(icp_inputs):
        if " " in term:
            if term in text:
                hits.append(term)
                score += 2
        elif term in text_tokens:
            hits.append(term)
            score += 1
    return {"score": score, "hits": hits[:8]}


def _has_strong_buyer_language(lead: Dict) -> bool:
    engagement = str(lead.get("engagement_type") or "author").lower()
    if engagement == "commenter":
        text = str(lead.get("comment_text") or "").lower()
    else:
        text = _signal_text(lead)
    patterns = [
        r"\blooking for\b",
        r"\brecommend(?:ation|ations)?\b",
        r"\banyone (?:using|recommend)\b",
        r"\bwhat (?:do you|does everyone) use\b",
        r"\bstruggling with\b",
        r"\bfrustrated (?:with|by)\b",
        r"\bmanual\b",
        r"\btoo much time\b",
        r"\bneed (?:a|an|to|help)\b",
        r"\bevaluating\b",
        r"\bcomparing\b",
        r"\breplacing\b",
        r"\bswitching\b",
        r"\bchallenge(?:s)?\b",
        r"\bpain point(?:s)?\b",
    ]
    return any(re.search(pattern, text, flags=re.IGNORECASE) for pattern in patterns)


def _is_vendor_or_promo_signal(lead: Dict) -> bool:
    social = lead.get("social_intent_analysis") or {}
    if social.get("is_vendor_spam") and not social.get("true_buyer_intent"):
        return True
    title = str(lead.get("title") or "").lower()
    agency_title_patterns = [
        "consultant", "founder @ agency", "marketing agency", "software house",
        "it services", "it consulting", "digital agency", "dev shop", "solutions architect @ agency"
    ]
    if any(p in title for p in agency_title_patterns) and not social.get("true_buyer_intent"):
        return True

    text = _signal_text(lead, include_identity=True)
    vendor_patterns = [
        r"\bwe build\b",
        r"\bwe design\b",
        r"\bhire our\b",
        r"\bour clients\b",
        r"\bcase study\b",
        r"\bwe help\b",
        r"\bour (?:product|solution|platform|tool|service|agency)\b",
        r"\bbook a demo\b",
        r"\bfree trial\b",
        r"\bdm me\b",
        r"\blink in (?:bio|comments)\b",
        r"\bcheck out (?:our|my)\b",
        r"\bproud to announce\b",
        r"\bexcited to announce\b",
        r"\blaunch(?:ed|ing)?\b",
        r"\bsign up\b",
    ]
    return any(re.search(pattern, text, flags=re.IGNORECASE) for pattern in vendor_patterns)


def _is_student_or_jobseeker_signal(lead: Dict) -> bool:
    text = " ".join(str(lead.get(key) or "") for key in ["name", "title", "comment_text", "post_context"]).lower()
    patterns = [
        "student", "intern", "graduate student", "mba candidate", "open to work",
        "actively seeking", "seeking opportunities", "job seeker", "looking for internship",
        "fresher", "aspiring",
    ]
    return any(pattern in text for pattern in patterns)



JOB_REQUISITION_PATTERNS = [
    r"\bwe(?:'re| are)\s+hiring\b",
    r"\bjob\s+opening\b",
    r"\bopen\s+role\b",
    r"\bapply\s+(?:here|now|at)\b",
    r"\bsend\s+(?:your\s+)?(?:resume|cv)\b",
    r"\bjoin\s+(?:our|the)\s+team\b",
    r"\blooking\s+(?:for|to\s+hire)\s+(?:an?|experienced|senior|junior)\s+[\w\s]{1,30}\s+(?:engineer|developer|technician|specialist|manager|lead)\s+to\s+join\b",
]

RECRUITMENT_TITLES = [
    "talent acquisition", "recruiter", "sourcer", "headhunter", "staffing",
    "human resources", "people operations", "talent partner"
]


def _is_recruitment_or_job_posting(lead: Dict, icp_inputs: Dict) -> bool:
    topic = str(icp_inputs.get("topic") or "").lower()
    titles = str(icp_inputs.get("titles") or "").lower()
    user_targets_hr = any(t in topic for t in ["recruit", "staffing", "talent", "hr tech", "human resources", "headhunter"]) or any(t in titles for t in ["recruiter", "talent", "hr", "people ops"])
    if user_targets_hr:
        return False

    title = str(lead.get("title") or "").lower()
    if any(t in title for t in RECRUITMENT_TITLES):
        return True

    text = f"{lead.get('comment_text', '')} {lead.get('post_context', '')}".lower()
    return any(re.search(p, text) for p in JOB_REQUISITION_PATTERNS)


def _is_stale_signal(posted_at: Any, max_days: int = 90) -> bool:
    if not posted_at:
        return False
    text = str(posted_at).strip().lower()
    if "year" in text:
        return True
    m_month = re.search(r"(\d+)\s+month", text)
    if m_month:
        return (int(m_month.group(1)) * 30) > max_days
    m_week = re.search(r"(\d+)\s+week", text)
    if m_week:
        return (int(m_week.group(1)) * 7) > max_days
    clean_date = text.split("t")[0]
    for fmt in ("%Y-%m-%d", "%b %d, %Y", "%d %b %Y", "%m/%d/%Y"):
        try:
            from datetime import datetime
            dt = datetime.strptime(clean_date[:10], fmt)
            return (datetime.utcnow() - dt).days > max_days
        except Exception:
            continue
    return False


def _is_company_page_signal(lead: Dict) -> bool:
    linkedin_url = str(lead.get("linkedin_url") or "").lower()
    title = str(lead.get("title") or "").lower()
    return "linkedin.com/company/" in linkedin_url or bool(re.search(r"\b\d[\d,\.]*\s+followers\b", title))


def _route_linkedin_signal(lead: Dict, icp_inputs: Dict) -> Dict[str, Any]:
    """Classify a LinkedIn signal before Apollo spend."""
    engagement = str(lead.get("engagement_type") or "author").lower()
    score = int((lead.get("intent_analysis") or {}).get("intent_score") or lead.get("intent_score") or 0)
    semantic = _semantic_fit(lead, icp_inputs)
    explicit_buyer = _has_strong_buyer_language(lead)

    if _is_company_page_signal(lead):
        return {"route": DROP_SIGNAL, "reason": "company_page_or_brand_post_not_person", "semantic_fit": semantic}
    if _is_student_or_jobseeker_signal(lead):
        return {"route": DROP_SIGNAL, "reason": "student_or_jobseeker_profile", "semantic_fit": semantic}
    if _is_recruitment_or_job_posting(lead, icp_inputs):
        return {"route": DROP_SIGNAL, "reason": "recruitment_job_posting_not_solution_buyer", "semantic_fit": semantic}
    if _is_vendor_or_promo_signal(lead):
        return {"route": DROP_SIGNAL, "reason": "vendor_or_promotional_signal", "semantic_fit": semantic}
    if _is_stale_signal(lead.get("posted_at"), max_days=90):
        return {"route": DROP_SIGNAL, "reason": "stale_signal_older_than_90_days", "semantic_fit": semantic}

    # Generic AI content is common on LinkedIn. Require domain/topic overlap
    # before spending Apollo credits.
    if semantic["score"] < 1:
        return {"route": DROP_SIGNAL, "reason": "generic_or_unrelated_linkedin_ai_signal", "semantic_fit": semantic}

    if engagement == "author":
        if semantic["score"] >= P3_AUTHOR_TOPIC_FIT_THRESHOLD and score >= MIN_INTENT_SCORE_FOR_ENRICHMENT:
            return {"route": POST_AUTHOR_TOPIC_INTENT, "reason": "post_author_topic_domain_fit", "semantic_fit": semantic}
        if semantic["score"] >= P3_AUTHOR_TOPIC_FIT_THRESHOLD and explicit_buyer:
            return {"route": POST_AUTHOR_TOPIC_INTENT, "reason": "post_author_explicit_buyer_language", "semantic_fit": semantic}
        return {"route": DROP_SIGNAL, "reason": "post_author_topic_fit_too_weak", "semantic_fit": semantic}

    if engagement == "commenter":
        comment_text = str(lead.get("comment_text") or "").strip().lower()
        is_passive = bool(re.match(r"^(totally\s+agree|agree|great\s+post|well\s+said|thanks\s+for\s+sharing|congrats|congratulations|insightful|spot\s+on|100%|true|kudos|nice)[\.!\s]*$", comment_text))
        if is_passive:
            return {"route": DROP_SIGNAL, "reason": "passive_agreement_comment_no_intent", "semantic_fit": semantic}
        if score >= P3_COMMENT_DIRECT_INTENT_THRESHOLD and explicit_buyer:
            if lead.get("title") and not _is_buyer_level_title(lead.get("title")):
                return {"route": ACCOUNT_LEVEL_INTENT, "reason": "high_intent_low_level_commenter_account_route", "semantic_fit": semantic}
            return {"route": COMMENTER_DIRECT_INTENT, "reason": "commenter_high_intent", "semantic_fit": semantic}
        if score >= P3_ACCOUNT_ROUTE_INTENT_THRESHOLD:
            return {"route": ACCOUNT_LEVEL_INTENT, "reason": "commenter_account_level_signal", "semantic_fit": semantic}
        return {"route": DROP_SIGNAL, "reason": "commenter_intent_too_weak", "semantic_fit": semantic}

    if score >= P3_ACCOUNT_ROUTE_INTENT_THRESHOLD and semantic["score"] >= 2:
        return {"route": ACCOUNT_LEVEL_INTENT, "reason": "engagement_account_level_signal", "semantic_fit": semantic}
    return {"route": DROP_SIGNAL, "reason": "unsupported_or_weak_engagement", "semantic_fit": semantic}


def _semantic_prequalify(people: List[Dict], qualified: List[Dict], icp_inputs: Dict) -> List[Dict]:
    existing = {_lead_dedupe_key(lead) for lead in qualified}
    output = list(qualified)
    for lead in people:
        key = _lead_dedupe_key(lead)
        if key in existing:
            continue
        route = _route_linkedin_signal(lead, icp_inputs)
        if route["route"] != POST_AUTHOR_TOPIC_INTENT:
            continue
        score = max(
            MIN_INTENT_SCORE_FOR_ENRICHMENT,
            int((lead.get("intent_analysis") or {}).get("intent_score") or lead.get("intent_score") or 0),
            55,
        )
        lead["intent_analysis"] = {
            **(lead.get("intent_analysis") or {}),
            "intent_score": score,
            "priority": "HIGH" if score >= 65 else "MEDIUM",
            "should_enrich": True,
            "signals_found": list(dict.fromkeys(
                list((lead.get("intent_analysis") or {}).get("signals_found") or [])
                + ["post_author_topic_domain_fit"]
                + route.get("semantic_fit", {}).get("hits", [])
            )),
            "intent_route": POST_AUTHOR_TOPIC_INTENT,
            "intent_justification": "Post author wrote a LinkedIn post that strongly matches the ICP topic/domain.",
        }
        lead["intent_score"] = score
        output.append(lead)
        existing.add(key)
    return output


def _recommended_action_for_status(lead: Dict) -> str:
    status = lead.get("lead_status")
    if status == INTENT_EMAIL_READY:
        return "Send warm email referencing their LinkedIn post/comment."
    if status == INTENT_LINKEDIN_READY:
        return "Connect on LinkedIn or run email waterfall; reference their LinkedIn activity."
    if status == ACCOUNT_INTENT_ALT_CONTACT:
        return "Email this alternate buyer using the company-level LinkedIn signal as context."
    if status == LINKEDIN_SERP_INTENT_RESCUE:
        return "Review and send ICP-based outreach; LinkedIn collection was degraded, so direct comment intent is not guaranteed."
    return lead.get("recommended_action") or "Review LinkedIn evidence before outreach."


def _detect_committee_role(title: str) -> str:
    t = str(title or "").lower()
    if re.search(r"\b(ceo|founder|co-founder|cro|cmo|cto|coo|chief|vp|vice president|president|owner|partner|managing director)\b", t):
        return "economic_buyer"
    if re.search(r"\b(director|head of|lead|manager|operations|engineer|architect)\b", t):
        return "operational_evaluator"
    return "initiator"


def _apply_intent_lead_status(
    lead: Dict,
    icp_inputs: Dict,
    exact_person: bool = True,
    attribution: str = "",
    quality: str = "",
) -> Dict:
    lead["icp_title_match_type"] = _title_match_type(lead.get("title"), icp_inputs)
    lead["lead_status"] = INTENT_EMAIL_READY if _has_email(lead) else INTENT_LINKEDIN_READY
    lead["lead_quality"] = quality or lead.get("lead_quality") or lead["lead_status"]
    lead["intent_attribution"] = attribution or ("person_intent" if exact_person else "account_intent")
    if not lead.get("buying_committee_role"):
        lead["buying_committee_role"] = _detect_committee_role(lead.get("title")) if exact_person else "economic_buyer"
    lead["recommended_action"] = _recommended_action_for_status(lead)
    return lead


def _is_contact_ready_lead(lead: Dict) -> bool:
    if not _present(lead.get("name")):
        return False
    status = str(lead.get("lead_status") or "")
    if status in {ACCOUNT_INTENT_ALT_CONTACT, LINKEDIN_SERP_INTENT_RESCUE}:
        return _present(lead.get("company")) and (_has_email(lead) or _is_usable_profile_url(lead.get("linkedin_url")))
    if (
        lead.get("intent_attribution") == "person_intent"
        and lead.get("icp_title_match_type") == "broadened_title"
        and lead.get("lead_quality") not in {POST_AUTHOR_TOPIC_INTENT, COMMENTER_DIRECT_INTENT}
    ):
        return False
    if not _is_usable_profile_url(lead.get("linkedin_url")):
        return False
    if _has_email(lead):
        return True
    return _present(lead.get("title")) and lead.get("icp_title_match_type") in {"requested_title", "relevant_alternate_title"}


def _lead_dedupe_key(lead: Dict) -> str:
    return lead.get("linkedin_url") or lead.get("email") or lead.get("company_domain") or f"{lead.get('name','')}|{lead.get('company','')}|{lead.get('source_post','')}"


def _merge_apollo_profile(lead: Dict, res: Dict) -> Dict:
    lead["enrichment_status"] = res.get("status", "unknown")
    lead["enrichment_error"] = res.get("error")
    for key in ["name", "title", "linkedin_url", "email", "email_status", "email_confidence", "phone", "location", "seniority", "department", "company", "company_domain", "company_size", "industry", "organization_id"]:
        lead[key] = res.get(key) or lead.get(key)
    lead["apollo_confidence"] = res.get("confidence") or lead.get("apollo_confidence")
    lead["intent_score"] = (lead.get("intent_analysis") or {}).get("intent_score", lead.get("intent_score", 0))
    lead["signals_found"] = (lead.get("intent_analysis") or {}).get("signals_found", lead.get("signals_found", []))
    return lead


def _build_alternate_lead(source_lead: Dict, person: Dict, icp_inputs: Dict) -> Dict:
    role = _detect_committee_role(person.get("title"))
    comm_ctx = (
        f"Triggered by team engagement from {source_lead.get('name', 'a team member')} "
        f"({source_lead.get('title', 'colleague')}) discussing: {source_lead.get('comment_text') or source_lead.get('post_context') or 'industry solutions'}."
    )
    alternate = {
        "name": person.get("name"), "title": person.get("title"),
        "company": person.get("company") or source_lead.get("company"),
        "company_domain": person.get("company_domain") or source_lead.get("company_domain"),
        "company_size": person.get("company_size") or source_lead.get("company_size"),
        "industry": person.get("industry") or source_lead.get("industry"),
        "email": person.get("email"), "email_status": person.get("email_status"),
        "phone": person.get("phone"), "location": person.get("location"),
        "linkedin_url": person.get("linkedin_url"), "seniority": person.get("seniority"),
        "department": person.get("department"), "organization_id": person.get("organization_id") or source_lead.get("organization_id"),
        "intent_score": max(int(source_lead.get("intent_score") or 0), 65),
        "signals_found": list(source_lead.get("signals_found") or []) + ["account_buying_committee_member"],
        "intent_analysis": source_lead.get("intent_analysis") or {},
        "engagement_type": "buying_committee_contact", "source_post": source_lead.get("source_post"),
        "post_context": source_lead.get("post_context"), "comment_text": source_lead.get("comment_text"),
        "collector_provider": source_lead.get("collector_provider"), "source_pipeline": "pipeline3",
        "lead_status": ACCOUNT_INTENT_ALT_CONTACT, "lead_quality": "BUYING_COMMITTEE",
        "intent_attribution": "account_intent", "original_signal_person": source_lead.get("name"),
        "original_signal_title": source_lead.get("title"), "original_signal_linkedin_url": source_lead.get("linkedin_url"),
        "alternate_for_lead": source_lead.get("linkedin_url") or source_lead.get("name") or source_lead.get("company"),
        "enrichment_status": "apollo_alternate_search",
        "buying_committee_role": role,
        "committee_pitch_angle": "executive_team_signal" if role == "economic_buyer" else "operational_workflow",
        "committee_context": comm_ctx,
        "intent_justification": (source_lead.get("social_intent_analysis") or {}).get("intent_justification"),
    }
    alternate["icp_title_match_type"] = _title_match_type(alternate.get("title"), icp_inputs)
    alternate["recommended_action"] = _recommended_action_for_status(alternate)
    return alternate


def _build_provider_rescue_lead(person: Dict, icp_inputs: Dict, collection: Dict, source_context: str = "") -> Dict:
    intent_score = 52 if collection.get("posts_scanned") else 45
    lead = {
        "name": person.get("name"),
        "title": person.get("title"),
        "company": person.get("company"),
        "company_domain": person.get("company_domain"),
        "company_size": person.get("company_size"),
        "industry": person.get("industry"),
        "email": person.get("email"),
        "email_status": person.get("email_status"),
        "phone": person.get("phone"),
        "location": person.get("location"),
        "linkedin_url": person.get("linkedin_url"),
        "seniority": person.get("seniority"),
        "department": person.get("department"),
        "organization_id": person.get("organization_id"),
        "intent_score": intent_score,
        "signals_found": [
            "linkedin_collection_degraded",
            "apollo_icp_rescue",
            person.get("apollo_rescue_attempt") or "title_location_filtered",
        ],
        "intent_analysis": {
            "intent_score": intent_score,
            "priority": "MEDIUM",
            "should_enrich": False,
            "signals_found": [
                "linkedin_collection_degraded",
                "apollo_icp_rescue",
                person.get("apollo_rescue_attempt") or "title_location_filtered",
            ],
            "intent_justification": (
                "Apify was unavailable or returned no extractable LinkedIn people; "
                "Apollo returned an ICP-matching decision-maker as a review-only fallback."
            ),
        },
        "engagement_type": "provider_rescue_contact",
        "source_post": source_context,
        "post_context": source_context,
        "collector_provider": collection.get("provider"),
        "fallback_from": collection.get("fallback_from"),
        "source_pipeline": "pipeline3",
        "lead_status": LINKEDIN_SERP_INTENT_RESCUE,
        "lead_quality": LINKEDIN_SERP_INTENT_RESCUE,
        "intent_attribution": "provider_rescue",
        "enrichment_status": "apollo_icp_rescue",
        "intent_verified": False,
    }
    lead["icp_title_match_type"] = _title_match_type(lead.get("title"), icp_inputs)
    lead["recommended_action"] = _recommended_action_for_status(lead)
    return lead


def _run_provider_rescue(icp_inputs: Dict, collection: Dict, requested_limit: int, existing_keys: set = None) -> List[Dict]:
    if not P3_ENABLE_PROVIDER_RESCUE:
        return []

    apollo = ApolloEnricher()
    source_context = ""
    if collection.get("error"):
        source_context = f"Collector issue: {collection.get('error')}"
    elif collection.get("provider"):
        source_context = f"LinkedIn collector fallback used: {collection.get('provider')}"

    rescue = apollo.search_icp_contacts(
        icp_inputs=icp_inputs,
        titles=_expanded_title_candidates(icp_inputs),
        limit=requested_limit,
        source_context=source_context,
    )
    if rescue.get("status") not in {"success", "no_results"}:
        logger.warning("Pipeline 3 provider rescue failed: %s", rescue.get("error"))

    existing_keys = existing_keys or set()
    leads = []
    for person in rescue.get("people") or []:
        lead = _build_provider_rescue_lead(person, icp_inputs, collection, source_context=source_context)
        if lead.get("icp_title_match_type") == "broadened_title":
            continue
        key = lead.get("email") or lead.get("linkedin_url") or f"{lead.get('name')}|{lead.get('company')}"
        if key and key in existing_keys:
            continue
        if _is_contact_ready_lead(lead):
            leads.append(lead)
            existing_keys.add(key)
        if len(leads) >= requested_limit:
            break
    return leads


def _review_signal_from_lead(lead: Dict) -> Dict:
    analysis = lead.get("intent_analysis") or {}
    social = lead.get("social_intent_analysis") or {}
    return {
        "name": lead.get("name") or "", "title": lead.get("title") or "",
        "company": lead.get("company") or "", "company_domain": lead.get("company_domain") or "",
        "linkedin_url": lead.get("linkedin_url") or "", "post_url": lead.get("source_post") or lead.get("post_url") or "",
        "intent_score": analysis.get("intent_score", lead.get("intent_score", 0)),
        "signals_found": analysis.get("signals_found", lead.get("signals_found", [])),
        "reason": social.get("intent_justification") or lead.get("rejection_reason") or "Not contact-ready.",
        "enrichment_status": lead.get("enrichment_status") or REVIEW_SIGNAL,
    }


def _dedupe_review_signals(signals: List[Dict]) -> List[Dict]:
    seen = set()
    output = []
    for signal in signals or []:
        key = (
            signal.get("linkedin_url")
            or signal.get("post_url")
            or f"{signal.get('name','')}|{signal.get('company','')}|{signal.get('reason','')}"
        )
        if not key or key in seen:
            continue
        seen.add(key)
        output.append(signal)
    return output


def _fallback_chain(fallback_provider: str, active_provider: str) -> List[str]:
    chain = []
    for item in str(fallback_provider or "").split(","):
        fallback = item.strip().lower()
        if not fallback or fallback == active_provider:
            continue
        if fallback in DISABLED_COLLECTOR_PROVIDERS:
            logger.warning("Ignoring disabled LinkedIn fallback provider: %s", fallback)
            continue
        chain.append(fallback)
    if active_provider != "serper" and "serper" not in chain:
        chain.append("serper")
    if active_provider != "serpapi" and "serpapi" not in chain:
        chain.append("serpapi")
    return chain


def collect_people_with_fallback(query_packs: Dict[str, List[str]], icp_inputs: Dict) -> Dict[str, Any]:
    provider = icp_inputs.get("collector_provider") or LINKEDIN_COLLECTOR_PROVIDER
    fallback_provider = icp_inputs.get("collector_fallback") or LINKEDIN_COLLECTOR_FALLBACK
    collector = get_linkedin_collector(provider=provider, fallback_provider=fallback_provider)
    try:
        collection = collector.collect_people(query_packs, icp_inputs, clean_query=clean_query)
    except Exception as exc:
        logger.warning("Collector %s failed: %s", collector.provider_name, exc)
        collection = {"people": [], "posts_scanned": 0, "provider": collector.provider_name, "error": str(exc)}
    if collection.get("people"):
        return collection
    last_collection = collection
    for fallback_name in _fallback_chain(fallback_provider, collector.provider_name):
        try:
            fallback = get_linkedin_collector(provider=fallback_name, fallback_provider="")
            fallback_collection = fallback.collect_people(query_packs, icp_inputs, clean_query=clean_query)
            fallback_collection["fallback_from"] = collector.provider_name
            last_collection = fallback_collection
            if fallback_collection.get("people"):
                return fallback_collection
        except Exception as exc:
            logger.warning("Fallback collector %s failed: %s", fallback_name, exc)
            last_collection = {
                "people": [],
                "posts_scanned": 0,
                "provider": fallback_name,
                "fallback_from": collector.provider_name,
                "error": str(exc),
            }
    return last_collection


def _build_response(icp_inputs: Dict, query_packs: Dict[str, List[str]], final: List[Dict], review_signals: List[Dict], collection: Dict, social_stats: Dict, enriched_count: int) -> Dict:
    review_signals = _dedupe_review_signals(review_signals)
    emails_found = sum(1 for lead in final if _has_email(lead))
    enrichment_rate = round(emails_found / enriched_count * 100) if enriched_count else 0
    graph_leads = [normalize_pipeline3_lead(lead, icp_inputs) for lead in final]
    LeadGraphStore().upsert_many(graph_leads)
    for lead, graph_lead in zip(final, graph_leads):
        lead["unified_lead_id"] = graph_lead["id"]
        lead["fit_score"] = graph_lead["fit_score"]
        lead["revenue_score"] = graph_lead["revenue_score"]
        lead["meeting_probability"] = graph_lead["meeting_probability"]
        lead["recommended_action"] = lead.get("recommended_action") or graph_lead["recommended_action"]
        lead["source_pipeline"] = "pipeline3"
    engagement_breakdown = {
        "commenters": sum(1 for lead in final if lead.get("engagement_type") == "commenter"),
        "authors": sum(1 for lead in final if lead.get("engagement_type") == "author"),
        "alternate_contacts": sum(1 for lead in final if lead.get("engagement_type") == "alternate_contact"),
        "provider_rescue_contacts": sum(1 for lead in final if lead.get("engagement_type") == "provider_rescue_contact"),
    }
    raw_people = collection.get("people") or []
    source_breakdown = {
        "commenters": sum(1 for lead in raw_people if lead.get("engagement_type") == "commenter"),
        "authors": sum(1 for lead in raw_people if lead.get("engagement_type") == "author"),
    }
    return {
        "status": "success" if final else "NO_CONTACT_READY_LEADS",
        "summary": {"message": f"Found {len(final)} contact-ready LinkedIn intent leads" + (f" and {len(review_signals)} review signals." if review_signals else "."), "confidence": "high" if final else "low", "interpretation": "Low-level LinkedIn intent is routed to alternate decision-makers at the same account."},
        "query_packs": query_packs,
        "leads": final,
        "results": {"leads": final, "with_email": emails_found, "engagement_breakdown": engagement_breakdown},
        "search_coverage": {"posts_scanned": collection.get("posts_scanned", 0), "collector": collection.get("provider"), "fallback_from": collection.get("fallback_from"), "enrichment_rate": enrichment_rate, "unified_lead_graph_records": len(graph_leads), "social_analysis": social_stats, "source_engagement_breakdown": source_breakdown},
        "phase1_posts_count": collection.get("posts_scanned", 0),
        "phase1_authors_count": source_breakdown["authors"],
        "phase2_commenters_count": source_breakdown["commenters"],
        "review_signals": review_signals,
        "review_signals_count": len(review_signals),
    }


def run_pipeline(icp_inputs: Dict) -> Dict:
    logger.info("=" * 60)
    logger.info("PIPELINE 3 STARTED")
    logger.info("ICP: %s", icp_inputs)
    logger.info("=" * 60)
    icp_inputs = dict(icp_inputs or {})
    requested_limit = _requested_lead_limit(icp_inputs)
    intent_type = detect_intent_type(icp_inputs)
    cache = load_query_cache()
    cache_key = json.dumps({"query_generator": "deterministic_linkedin_v2", "icp": icp_inputs}, sort_keys=True)
    if cache_key in cache:
        query_packs = cache[cache_key]
    else:
        query_packs = generate_query_packs(icp_inputs)
        cache[cache_key] = query_packs
        save_query_cache(cache)
    collection = collect_people_with_fallback(query_packs, icp_inputs)
    people = collection.get("people", []) or []
    for lead in people:
        lead["intent_type"] = intent_type
        lead["icp_context"] = icp_inputs
    if not people:
        rescue_leads = _run_provider_rescue(icp_inputs, collection, requested_limit)
        review_signals = []
        if collection.get("error"):
            review_signals.append({
                "name": "",
                "title": "",
                "company": "",
                "company_domain": "",
                "linkedin_url": "",
                "post_url": "",
                "intent_score": 0,
                "signals_found": ["linkedin_collector_unavailable"],
                "reason": collection.get("error"),
                "enrichment_status": "collector_error",
            })
        return _build_response(icp_inputs, query_packs, rescue_leads, review_signals, collection, {"analyzed": 0, "accepted": 0, "rejected": 0}, len(rescue_leads))
    people = people[: max(MAX_LEADS_TO_SCORE, requested_limit * 4)]
    scorer = IntentScoringEngine(min_score_for_enrichment=MIN_INTENT_SCORE_FOR_ENRICHMENT)
    scoring = scorer.score_batch(people)
    qualified = _semantic_prequalify(people, scoring.get("qualified_leads", []), icp_inputs)
    analyzer = SocialIntentAnalyzer()
    social_result = analyzer.filter_for_buyer_intent(qualified, icp_inputs) if qualified else {"accepted": [], "rejected": [], "stats": {"analyzed": 0, "accepted": 0, "rejected": 0}}
    qualified = social_result["accepted"]
    social_stats = social_result["stats"]
    resolver = CompanyDomainResolver()
    resolved = []
    for lead in qualified:
        enriched_identity = resolver.enrich_lead_identity(lead, icp_inputs)
        lead.update(enriched_identity)
        resolved.append(lead)
    qualified = resolved
    seen = load_seen()
    new_leads = []
    for lead in qualified:
        key = _lead_dedupe_key(lead)
        if not key:
            continue
        if key in seen:
            lead["already_seen"] = True
            if not P3_INCLUDE_SEEN_LEADS:
                continue
        else:
            lead["already_seen"] = False
        seen.add(key)
        new_leads.append(lead)
    save_seen(seen)
    new_leads = [lead for lead in new_leads if int((lead.get("intent_analysis") or {}).get("intent_score") or lead.get("intent_score") or 0) >= MIN_INTENT_SCORE_FOR_ENRICHMENT and (lead.get("linkedin_url") or lead.get("company_domain") or lead.get("company"))][: max(requested_limit * 3, requested_limit)]
    routed_leads = []
    pre_apollo_drops = []
    for lead in new_leads:
        route = _route_linkedin_signal(lead, icp_inputs)
        lead["pipeline3_route"] = route.get("route")
        lead["route_reason"] = route.get("reason")
        lead["semantic_fit"] = route.get("semantic_fit")
        if route.get("semantic_fit", {}).get("hits"):
            lead["signals_found"] = list(dict.fromkeys(
                list((lead.get("signals_found") or []))
                + list((lead.get("intent_analysis") or {}).get("signals_found") or [])
                + list(route["semantic_fit"].get("hits") or [])
            ))
        if route.get("route") == DROP_SIGNAL:
            lead["rejection_reason"] = route.get("reason")
            pre_apollo_drops.append(lead)
            continue
        routed_leads.append(lead)
    social_stats["semantic_dropped_before_apollo"] = len(pre_apollo_drops)
    social_stats["routed_to_apollo"] = len(routed_leads)
    apollo = ApolloEnricher()
    final = []
    alternate_candidates = []
    review_signals = []
    enriched_count = 0
    for lead in routed_leads:
        lead["intent_score"] = (lead.get("intent_analysis") or {}).get("intent_score", lead.get("intent_score", 0))
        lead["signals_found"] = (lead.get("intent_analysis") or {}).get("signals_found", lead.get("signals_found", []))
        route = lead.get("pipeline3_route") or ACCOUNT_LEVEL_INTENT

        # Apollo person match must happen before contact gates because LinkedIn
        # collectors often provide only name + profile URL. It now retries bad
        # profile URLs by name/company and slug/company before falling back to
        # account-level decision-maker search.
        needs_direct_profile = route in {POST_AUTHOR_TOPIC_INTENT, COMMENTER_DIRECT_INTENT} and (
            not _present(lead.get("company_domain"))
            or not _present(lead.get("company"))
            or not _present(lead.get("title"))
            or not _has_email(lead)
        )
        needs_account_profile = route == ACCOUNT_LEVEL_INTENT and (
            not _present(lead.get("company_domain"))
            or not _present(lead.get("company"))
            or not _present(lead.get("title"))
        )
        if _is_usable_profile_url(lead.get("linkedin_url")) and (needs_direct_profile or needs_account_profile):
            res = apollo.enrich_profile(lead, icp_inputs=icp_inputs)
            time.sleep(0.4)
            enriched_count += 1
            _merge_apollo_profile(lead, res)
            lead.update(resolver.enrich_lead_identity(lead, icp_inputs))

        is_direct = route in {POST_AUTHOR_TOPIC_INTENT, COMMENTER_DIRECT_INTENT} and _is_usable_profile_url(lead.get("linkedin_url"))
        if is_direct:
            _apply_intent_lead_status(lead, icp_inputs, exact_person=True, attribution="person_intent", quality=route)
            if not lead.get("buying_committee_role"):
                lead["buying_committee_role"] = _detect_committee_role(lead.get("title"))
            if _has_email(lead) or (P3_KEEP_LINKEDIN_READY_PERSONAS and _is_contact_ready_lead(lead)):
                final.append(lead)

        # Multi-Threaded Buying Committee Discovery:
        # If the direct persona is not an executive (or has no email), search for the
        # Economic Buyer (VP/C-Level) at their company so the sales rep reaches the budget holder.
        need_committee = (
            not is_direct 
            or not _has_email(lead) 
            or lead.get("buying_committee_role") != "economic_buyer"
        )
        if P3_ENABLE_ALT_CONTACT_SEARCH and _present(lead.get("company_domain")) and need_committee:
            alt_result = apollo.search_alternate_contacts(
                company_domain=lead.get("company_domain"),
                titles=_expanded_title_candidates(icp_inputs),
                locations=_csv_values(icp_inputs.get("locations")),
                limit=P3_MAX_ALT_CONTACTS_PER_ACCOUNT,
            )
            for person in alt_result.get("people") or []:
                alternate = _build_alternate_lead(lead, person, icp_inputs)
                if _is_contact_ready_lead(alternate):
                    alternate_candidates.append(alternate)
        elif not is_direct:
            review_signals.append(_review_signal_from_lead(lead))
    final_keys = {lead.get("email") or lead.get("linkedin_url") or f"{lead.get('name')}|{lead.get('company')}" for lead in final}
    for alternate in alternate_candidates:
        key = alternate.get("email") or alternate.get("linkedin_url") or f"{alternate.get('name')}|{alternate.get('company')}"
        if key and key not in final_keys:
            final.append(alternate)
            final_keys.add(key)
        if len(final) >= requested_limit:
            break
    final = [lead for lead in final if _is_contact_ready_lead(lead)][:requested_limit]
    if not final:
        existing_keys = {
            lead.get("email") or lead.get("linkedin_url") or f"{lead.get('name')}|{lead.get('company')}"
            for lead in final + alternate_candidates
        }
        final.extend(_run_provider_rescue(icp_inputs, collection, requested_limit, existing_keys=existing_keys))
        final = [lead for lead in final if _is_contact_ready_lead(lead)][:requested_limit]
    if P3_RETURN_REVIEW_SIGNALS:
        contact_keys = {lead.get("email") or lead.get("linkedin_url") or f"{lead.get('name')}|{lead.get('company')}" for lead in final}
        for lead in routed_leads:
            key = lead.get("email") or lead.get("linkedin_url") or f"{lead.get('name')}|{lead.get('company')}"
            if key not in contact_keys:
                review_signals.append(_review_signal_from_lead(lead))
    return _build_response(icp_inputs, query_packs, final, review_signals, collection, social_stats, enriched_count)


if __name__ == "__main__":
    sample_icp = {"topic": "AI field service scheduling and dispatch optimization", "domains": "Facilities Management, Field Services, HVAC Services", "titles": "COO, VP Operations, Service Operations Director, Dispatch Manager, Field Service Director", "locations": "United States, Canada", "num_leads": 10}
    print(json.dumps(run_pipeline(sample_icp), indent=2, default=str))