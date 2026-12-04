"""
Pipeline 1 Verified Runner.

Pipeline 1 is quality-first:
- discover accounts with real-time web/LinkedIn/news signals using SerpAPI/Serper
- enrich only relevant people with Apollo
- use a controlled Apollo rescue path when account discovery returns no usable domains
- return verified-email contacts as assisted review when buying intent is not proven
"""

import json
import logging
import os
import re
import sys
import time
from pathlib import Path
from typing import Dict, List, Tuple
from urllib.parse import urlparse

import requests
from dotenv import load_dotenv


CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
APP_DIR = os.path.dirname(CURRENT_DIR)
REPO_ROOT = os.path.abspath(os.path.join(CURRENT_DIR, "../../.."))
load_dotenv(os.path.join(REPO_ROOT, ".env"))
sys.path.insert(0, CURRENT_DIR)
sys.path.insert(0, APP_DIR)

from scoring.lead_confidence import calculate_final_lead_score
from scoring.title_confidence import calculate_title_match_score


logger = logging.getLogger(__name__)

from backend.app.core.db_paths import P1_DOMAIN_CACHE_PATH

APOLLO_BASE_URL = "https://api.apollo.io/api/v1"
SERPAPI_ENDPOINT = "https://serpapi.com/search.json"
P1_CACHE_FILE = P1_DOMAIN_CACHE_PATH
P1_CACHE_TTL_SECONDS = int(os.getenv("P1_DOMAIN_CACHE_TTL_SECONDS", str(30 * 24 * 60 * 60)))


DISCOVERY_TOPIC_STOPWORDS = {
    "and", "or", "for", "with", "without", "the", "a", "an", "in", "on",
    "to", "of", "by", "from", "workflow", "workflows", "solution",
    "solutions", "tool", "tools", "platform", "platforms", "system",
    "systems", "software", "replacement", "replace", "replacing",
}


KNOWN_DECISION_MAKER_TITLES = [
    "Chief Executive Officer",
    "CEO",
    "Founder",
    "Co-Founder",
    "President",
    "Owner",
    "Chief Operating Officer",
    "COO",
    "Chief Revenue Officer",
    "CRO",
    "Chief Marketing Officer",
    "CMO",
    "Chief Digital Officer",
    "CDO",
    "Chief Technology Officer",
    "CTO",
    "VP Operations",
    "VP of Operations",
    "Vice President Operations",
    "Vice President of Operations",
    "Director Operations",
    "Director of Operations",
    "Operations Director",
    "Service Operations Director",
    "Director of Service Operations",
    "Field Service Director",
    "Director of Field Service",
    "Field Operations Director",
    "Dispatch Manager",
    "Service Dispatch Manager",
    "Field Service Manager",
    "Service Operations Manager",
    "Facilities Director",
    "Facilities Manager",
    "General Manager",
    "Branch Manager",
    "Regional Manager",
    "VP Sales",
    "VP of Sales",
    "Vice President Sales",
    "Vice President of Sales",
    "Director Revenue Operations",
    "Director of Revenue Operations",
    "Head of Sales Development",
    "VP Business Development",
]


def _split_values(value) -> List[str]:
    if isinstance(value, list):
        raw = ",".join(str(item) for item in value)
    else:
        raw = str(value or "")
    return [part.strip().strip("'\"") for part in re.split(r"[,;\n|]+", raw) if part.strip()]


def _dedupe(values: List[str], max_items: int = 50) -> List[str]:
    seen = set()
    output = []
    for value in values:
        clean = re.sub(r"\s+", " ", str(value or "")).strip()
        key = clean.lower()
        if clean and key not in seen:
            seen.add(key)
            output.append(clean)
        if len(output) >= max_items:
            break
    return output


def _normalize_text(value: str = "") -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", str(value or "").lower())).strip()


def _has_any(text: str, terms: List[str]) -> bool:
    return any(term in text for term in terms)


def _text_has_term(text: str, term: str) -> bool:
    term = _normalize_text(term)
    if not term:
        return False
    if len(term) <= 3:
        return re.search(rf"\b{re.escape(term)}\b", text) is not None
    return term in text


def _clean_domain(value: str = "") -> str:
    return str(value or "").replace("https://", "").replace("http://", "").replace("www.", "").split("/")[0].strip().lower()


def _extract_root_domain(url_or_domain: str = "") -> str:
    raw = str(url_or_domain or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = f"https://{raw}"
    try:
        host = urlparse(raw).netloc.lower().split("@")[-1].split(":")[0]
    except Exception:
        host = raw.lower()
    host = host[4:] if host.startswith("www.") else host
    if not host or "." not in host:
        return ""
    two_level_suffixes = {
        "co.uk", "com.au", "com.br", "co.in", "com.sg", "co.za", "com.mx",
        "co.nz", "com.ph", "com.my", "com.tr", "co.jp",
    }
    parts = [part for part in host.split(".") if part]
    if len(parts) >= 3 and ".".join(parts[-2:]) in two_level_suffixes:
        return ".".join(parts[-3:])
    if len(parts) >= 2:
        return ".".join(parts[-2:])
    return host


def _split_icp_terms(value) -> List[str]:
    raw = " ".join(str(item) for item in value) if isinstance(value, list) else str(value or "")
    stop_words = {
        "and", "for", "the", "with", "into", "from", "that", "this",
        "automation", "automated", "solution", "solutions", "services",
        "service", "management",
    }
    return [
        token for token in re.findall(r"[a-z0-9]+", raw.lower())
        if len(token) >= 3 and token not in stop_words
    ]


def normalize_discovery_topic(topic: str, domains: str = "") -> str:
    raw_topic = (topic or "").strip()
    if not raw_topic:
        return raw_topic

    # Common B2B typo auto-corrections for robust web discovery
    typo_map = {
        "maintainence": "maintenance",
        "maintanence": "maintenance",
        "intelegence": "intelligence",
        "inteligence": "intelligence",
        "prospectng": "prospecting",
        "healtcare": "healthcare",
        "manufacuring": "manufacturing",
        "automaion": "automation",
    }
    for typo, correction in typo_map.items():
        raw_topic = re.sub(rf"\b{typo}\b", correction, raw_topic, flags=re.IGNORECASE)

    protected_phrases = [
        "ai sdr",
        "sales prospecting",
        "email marketing",
        "predictive maintenance",
        "revenue operations",
        "sales development",
        "marketing automation",
        "customer support",
        "lead generation",
        "data enrichment",
        "field service",
        "dispatch optimization",
        "field service scheduling",
        "facility management",
        "facilities management",
        "hvac",
    ]
    selected = []
    topic_lower = raw_topic.lower()
    for phrase in protected_phrases:
        if phrase in topic_lower:
            selected.append(phrase)

    for token in re.split(r"[^A-Za-z0-9+]+", raw_topic):
        clean = token.strip()
        lower = clean.lower()
        if len(clean) < 3 or lower in DISCOVERY_TOPIC_STOPWORDS:
            continue
        selected_lower = {item.lower() for item in selected}
        if lower not in selected_lower and not any(re.search(rf"\b{re.escape(lower)}\b", item) for item in selected_lower):
            selected.append(clean.upper() if lower in {"ai", "sdr", "crm"} else clean)
        if len(selected) >= 8:
            break

    if len(selected) < 3 and domains:
        selected.extend(_split_values(domains)[:2])
    return " ".join(_dedupe(selected, max_items=8)) or raw_topic


def _topic_search_query(topic: str, domains: str = "") -> str:
    normalized = normalize_discovery_topic(topic, domains)
    topic_lower = f"{topic or ''} {normalized}".lower()
    phrase_catalog = [
        "ai sdr",
        "sales prospecting",
        "email marketing",
        "predictive maintenance",
        "revenue operations",
        "sales development",
        "marketing automation",
        "customer support",
        "lead generation",
        "data enrichment",
        "field service",
        "dispatch optimization",
        "field service scheduling",
        "facility management",
        "facilities management",
        "hvac",
    ]
    phrases = [phrase for phrase in phrase_catalog if phrase in topic_lower]
    single_terms = [
        token for token in normalized.split()
        if len(token) >= 4 and token.lower() not in DISCOVERY_TOPIC_STOPWORDS
    ]
    clauses = _dedupe(phrases + single_terms, max_items=8)
    if not clauses:
        return f'"{normalized}"' if normalized else ""
    if len(clauses) == 1:
        return f'"{clauses[0]}"'
    return "(" + " OR ".join(f'"{clause}"' for clause in clauses) + ")"


def normalize_title_list(titles) -> str:
    raw_titles = _split_values(titles)
    found = []
    for title in raw_titles:
        title_norm = _normalize_text(title)
        known_match = next(
            (known for known in KNOWN_DECISION_MAKER_TITLES if _normalize_text(known) == title_norm),
            None,
        )
        found.append(known_match or title)
    return ", ".join(_dedupe(found))


def build_apollo_rescue_titles(icp_config: Dict) -> List[str]:
    requested = _split_values(icp_config.get("titles"))
    text = _normalize_text(
        " ".join([
            str(icp_config.get("topic") or ""),
            str(icp_config.get("domains") or icp_config.get("industries") or ""),
            " ".join(requested),
        ])
    )
    expansions = []

    if _has_any(text, ["operations", "field", "service", "dispatch", "facility", "facilities", "hvac", "maintenance"]):
        expansions.extend([
            "Chief Operating Officer",
            "COO",
            "VP Operations",
            "VP of Operations",
            "Vice President Operations",
            "Director of Operations",
            "Operations Director",
            "Service Operations Director",
            "Director of Service Operations",
            "Field Service Director",
            "Director of Field Service",
            "Field Operations Director",
            "Dispatch Manager",
            "Service Dispatch Manager",
            "Field Service Manager",
            "Service Operations Manager",
            "Facilities Director",
            "Facilities Manager",
            "General Manager",
            "Branch Manager",
            "Regional Manager",
        ])

    if _has_any(text, ["sales", "revenue", "growth", "business development", "sdr", "prospecting"]):
        expansions.extend([
            "Chief Revenue Officer",
            "CRO",
            "VP Sales",
            "VP of Sales",
            "Head of Sales",
            "Head of Sales Development",
            "Director Revenue Operations",
            "Director of Revenue Operations",
            "VP Business Development",
        ])

    if _has_any(text, ["marketing", "email", "demand generation", "growth"]):
        expansions.extend([
            "Chief Marketing Officer",
            "CMO",
            "VP Marketing",
            "VP of Marketing",
            "Head of Growth",
            "Growth Manager",
            "Demand Generation Manager",
            "Marketing Operations Manager",
        ])

    if not expansions:
        expansions.extend(["CEO", "Founder", "President", "VP Operations", "Director of Operations"])
    return _dedupe(requested + expansions, max_items=28)


def build_apollo_fallback_titles(icp_config: Dict) -> List[str]:
    requested = {title.lower() for title in _split_values(icp_config.get("titles"))}
    return [title for title in build_apollo_rescue_titles(icp_config) if title.lower() not in requested]


def _location_aliases(location: str) -> List[str]:
    location = _normalize_text(location)
    aliases = {
        "us": ["us", "usa", "united states", "america"],
        "usa": ["us", "usa", "united states", "america"],
        "united states": ["us", "usa", "united states", "america"],
        "canada": ["canada", "ca"],
        "india": ["india", "indian"],
        "inida": ["india", "indian"],
        "south africa": ["south africa", "za"],
    }
    return aliases.get(location, [location])


def _location_matches(text: str, requested_locations: List[str]) -> bool:
    if not requested_locations:
        return True
    text_norm = _normalize_text(text)
    if not text_norm:
        return True
    for location in requested_locations:
        if any(alias and alias in text_norm for alias in _location_aliases(location)):
            return True
    return False


def title_matches_requested_icp(title: str, icp_titles: List[str]) -> bool:
    title_norm = _normalize_text(title)
    if not title_norm or not icp_titles:
        return False

    for target in icp_titles:
        target_norm = _normalize_text(target)
        if not target_norm:
            continue
        if title_norm == target_norm or target_norm in title_norm:
            return True
        if "ceo" in target_norm or "chief executive" in target_norm:
            if _has_any(title_norm, ["ceo", "chief executive"]):
                return True
        if "coo" in target_norm or "chief operating" in target_norm:
            if _has_any(title_norm, ["coo", "chief operating"]):
                return True
        if "founder" in target_norm and "founder" in title_norm:
            return True

        seniority_ok = _has_any(
            title_norm,
            ["chief", "ceo", "coo", "cro", "cmo", "cto", "vp", "svp", "evp", "vice president", "head", "director", "manager", "owner"],
        )
        target_terms = [
            word for word in target_norm.split()
            if word not in {"chief", "officer", "vp", "vice", "president", "director", "head", "manager", "of"}
        ]
        if seniority_ok and target_terms:
            matched = sum(1 for term in target_terms if term in title_norm)
            if matched >= max(1, len(target_terms) - 1):
                return True
    return False


def title_is_relevant_alternate(title: str, icp_config: Dict) -> bool:
    title_norm = _normalize_text(title)
    if not title_norm:
        return False

    senior_terms = [
        "ceo", "founder", "owner", "president", "chief", "coo", "cro", "cmo",
        "cto", "vp", "svp", "evp", "vice president", "head", "director",
        "principal", "manager",
    ]
    functional_terms = [
        "sales", "revenue", "growth", "business development", "marketing",
        "digital", "transformation", "automation", "operations", "strategy",
        "commercial", "gtm", "field", "service", "dispatch", "facility",
        "facilities", "hvac", "maintenance",
    ]
    topic_terms = _split_icp_terms(icp_config.get("topic"))
    domain_terms = _split_icp_terms(icp_config.get("domains") or icp_config.get("industries"))
    icp_text = _normalize_text(
        f"{icp_config.get('topic') or ''} {icp_config.get('domains') or icp_config.get('industries') or ''}"
    )

    if _has_any(icp_text, ["field", "dispatch", "facility", "facilities", "hvac", "maintenance"]):
        if _has_any(title_norm, ["general manager", "branch manager", "regional manager", "district manager", "service manager"]):
            return True

    return (
        _has_any(title_norm, senior_terms)
        and (
            _has_any(title_norm, functional_terms)
            or any(_text_has_term(title_norm, term) for term in topic_terms + domain_terms)
        )
    )


def title_matches_or_relevant_alternate(title: str, icp_titles: List[str], icp_config: Dict) -> Dict:
    exact = title_matches_requested_icp(title, icp_titles)
    alternate = False if exact else title_is_relevant_alternate(title, icp_config)
    return {
        "is_match": exact or alternate,
        "match_type": "requested_title" if exact else "relevant_alternate_title" if alternate else "not_relevant",
        "is_alternate": alternate,
    }


def _company_context(person: Dict, icp_config: Dict) -> Dict:
    org = person.get("organization") or person.get("company") or {}
    if not isinstance(org, dict):
        org = {}

    org_name = (
        org.get("name")
        or person.get("organization_name")
        or person.get("company_name")
        or person.get("account_name")
        or ""
    )
    org_domain = (
        org.get("primary_domain")
        or org.get("domain")
        or org.get("website_url")
        or person.get("organization_domain")
        or person.get("company_domain")
        or ""
    )

    text = _normalize_text(
        " ".join(str(value) for value in [
            org_name,
            org.get("industry"),
            org.get("keywords"),
            org.get("seo_description"),
            org.get("short_description"),
            org_domain,
            org.get("website_url"),
        ] if value)
    )

    topic_terms = _split_icp_terms(icp_config.get("topic"))
    industry_terms = _split_icp_terms(icp_config.get("domains") or icp_config.get("industries"))
    alias_terms = {
        "facilities": ["facilities", "facility", "building maintenance", "property maintenance"],
        "facility": ["facilities", "facility", "building maintenance", "property maintenance"],
        "field": ["field service", "field services", "dispatch", "technician", "mobile workforce"],
        "dispatch": ["dispatch", "scheduling", "field service", "technician"],
        "hvac": ["hvac", "heating", "cooling", "air conditioning", "mechanical"],
        "maintenance": ["maintenance", "facilities", "field service", "hvac"],
        "marketing": ["marketing", "martech", "advertising", "demand generation"],
        "manufacturing": ["manufacturing", "industrial", "factory", "plant"],
        "saas": ["saas", "software", "cloud"],
        "software": ["software", "saas", "cloud"],
    }

    expanded_terms = []
    for term in topic_terms + industry_terms:
        expanded_terms.append(term)
        expanded_terms.extend(alias_terms.get(term, []))
    hits = [term for term in _dedupe(expanded_terms, max_items=80) if _text_has_term(text, term)]

    requested_locations = _split_values(icp_config.get("locations") or icp_config.get("location"))
    location_text = " ".join(str(value) for value in [
        person.get("city"),
        person.get("state"),
        person.get("country"),
        person.get("location"),
        org.get("city"),
        org.get("state"),
        org.get("country"),
        org.get("raw_address"),
    ] if value)

    return {
        "is_match": bool(hits),
        "hits": hits,
        "location_ok": _location_matches(location_text, requested_locations),
        "has_org_identity": bool(org_name),
        "domain_known": bool(org_domain),
    }


def _signal_account_context(company: Dict, icp_config: Dict) -> Dict:
    text = _normalize_text(
        " ".join(str(value) for value in [
            company.get("company_name"),
            company.get("website"),
            company.get("source"),
            company.get("signal_type"),
            company.get("signal_description"),
            company.get("raw_title"),
            company.get("raw_snippet"),
            company.get("raw_link"),
            company.get("signal_evidence_url"),
        ] if value)
    )
    topic_terms = _split_icp_terms(icp_config.get("topic"))
    industry_terms = _split_icp_terms(icp_config.get("domains") or icp_config.get("industries"))
    topic_hits = [term for term in topic_terms if _text_has_term(text, term)]
    industry_hits = [term for term in industry_terms if _text_has_term(text, term)]
    return {
        "is_match": bool(topic_hits or industry_hits or company.get("signal_type")),
        "topic_hits": topic_hits,
        "industry_hits": industry_hits,
    }


def _is_probable_company_name(name: str = "") -> bool:
    name_lower = (name or "").strip().lower()
    if len(name_lower) < 3 or len(name_lower) > 80:
        return False
    bad_patterns = [
        r"^products?$",
        r"^jobs?\s+at\b",
        r"\bcareers?\b",
        r"\bnow hiring\b",
        r"\bhidden cost\b",
        r"\bhow\b",
        r"\bwhat\b",
        r"\bwhy\b",
        r"\bguide\b",
        r"\btips\b",
        r"\breport\b",
        r"\bmarket\b",
        r"\bforecast\b",
        r"\btrend(?:s)?\b",
        r"\bsurvey\b",
        r"\bstatistics\b",
        r"\btemplate\b",
        r"\brfp\b",
        r":",
    ]
    if any(re.search(pattern, name_lower) for pattern in bad_patterns):
        return False
    if "," in name_lower and not any(suffix in name_lower for suffix in ["inc", "llc", "ltd", "corp", "co.", "group"]):
        return False
    return True


def _company_name_from_domain(domain: str) -> str:
    base = (domain or "").split(".")[0]
    return re.sub(r"[-_]+", " ", base).title()


def _build_serpapi_dorks(icp_config: Dict) -> List[str]:
    topic_query = _topic_search_query(icp_config.get("topic") or "", icp_config.get("domains") or "")
    industries = _split_values(icp_config.get("domains") or icp_config.get("industries"))
    locations = _split_values(icp_config.get("locations") or icp_config.get("location"))
    domain_query = " OR ".join([f'"{industry}"' for industry in industries]) if industries else ""
    location_query = " OR ".join([f'"{location}"' for location in locations]) if locations else ""
    context = " ".join(part for part in [
        f"({domain_query})" if domain_query else "",
        f"({location_query})" if location_query else "",
    ] if part)
    queries = [
        # 1. Implementation & Deployment Triggers (High Priority)
        f'{topic_query} {context} ("deploys" OR "implements" OR "rollout" OR "integrating" OR "integrates" OR "adopts") -template -softwareadvice -pricing',
        # 2. Digital Transformation & Vendor Evaluation / RFP Triggers
        f'{topic_query} {context} ("digital transformation" OR "modernizing" OR "evaluating" OR "RFP" OR "vendor selection") -pricing',
        # 3. Strategic Partnerships & Deployments in Target Sector
        f'{topic_query} {context} ("partners with" OR "selects" OR "teams up with" OR "pilot program") ("hospital" OR "health system" OR "clinic" OR "enterprise")',
        # 4. Job & Headcount Demand
        f'{topic_query} {context} ("hiring" OR "open role" OR "seeking" OR "looking for") ("lead" OR "director" OR "specialist" OR "engineer") -jobboard -indeed -ziprecruiter',
        # 5. Wire Press Releases (Implementation News)
        f'site:businesswire.com OR site:prnewswire.com {topic_query} {context} ("selects" OR "deploys" OR "implements" OR "partners with")',
    ]
    return [re.sub(r"\s+", " ", query).strip() for query in queries if query.strip()]


def _serpapi_harvest(icp_config: Dict, max_results: int) -> List[Dict]:
    api_key = os.getenv("SERPAPI_API_KEY") or os.getenv("SERPAPI_KEY")
    if not api_key:
        return []

    harvested = []
    seen_links = set()
    per_query = max(10, min(20, max_results))
    for query in _build_serpapi_dorks(icp_config):
        try:
            response = requests.get(
                SERPAPI_ENDPOINT,
                params={
                    "engine": "google",
                    "q": query,
                    "api_key": api_key,
                    "num": per_query,
                    "tbs": "qdr:q",  # Enforce past quarter freshness (90 days)
                },
                timeout=30,
            )
        except Exception as exc:
            logger.warning(f"SerpAPI dork harvest failed: {exc}")
            continue
        if response.status_code != 200:
            logger.warning(f"SerpAPI dork harvest returned {response.status_code}: {response.text[:250]}")
            continue
        for result in response.json().get("organic_results", []):
            link = result.get("link") or ""
            if not link or link in seen_links:
                continue
            seen_links.add(link)
            harvested.append({
                "title": result.get("title") or "",
                "link": link,
                "snippet": result.get("snippet") or "",
                "query": query,
                "source": "serpapi_dork",
                "raw_date": result.get("date") or "",
            })
            if len(harvested) >= max_results:
                return harvested
    return harvested


def _gatekeep_web_signal(result: Dict, icp_config: Dict) -> Dict:
    title = result.get("title") or ""
    snippet = result.get("snippet") or ""
    link = result.get("link") or ""
    combined = _normalize_text(f"{title} {snippet} {link}")

    vendor_terms = [
        "pricing", "book a demo", "free trial", "our platform", "our software",
        "we help", "we provide", "software for", "platform for", "top software",
        "best software", "features", "integrations", "case study", "customer story",
    ]
    buyer_signal_terms = [
        "looking for", "evaluating", "vendor selection", "rfp", "request for proposal",
        "pilot", "implementing", "deploying", "manual", "struggling", "challenge",
        "bottleneck", "hiring", "open role", "transformation", "selects", "selected",
    ]
    weak_page_terms = ["top 10", "best", "directory", "guide", "what is", "how to", "template", "market size", "forecast", "statistics"]

    is_vendor = any(term in combined for term in vendor_terms)
    has_buyer_signal = any(term in combined for term in buyer_signal_terms)
    is_weak_page = any(term in combined for term in weak_page_terms)

    root_domain = _extract_root_domain(link)
    blocked_domains = {
        "linkedin.com", "google.com", "youtube.com", "facebook.com", "x.com",
        "twitter.com", "reddit.com", "quora.com", "indeed.com", "glassdoor.com",
        "ziprecruiter.com", "businesswire.com",
    }

    company_name = ""
    corporate_domain = "" if root_domain in blocked_domains else root_domain
    if corporate_domain:
        company_name = _company_name_from_domain(corporate_domain)
    else:
        for delimiter in [" | ", " - ", " on LinkedIn"]:
            if delimiter in title:
                candidate = title.split(delimiter)[0].strip()
                if _is_probable_company_name(candidate):
                    company_name = candidate
                    break

    topic_terms = _split_icp_terms(icp_config.get("topic"))
    industry_terms = _split_icp_terms(icp_config.get("domains") or icp_config.get("industries"))
    topic_hits = [term for term in topic_terms if _text_has_term(combined, term)]
    industry_hits = [term for term in industry_terms if _text_has_term(combined, term)]

    intent_score = 0
    intent_score += 4 if has_buyer_signal else 0
    intent_score += min(len(topic_hits), 3)
    intent_score += min(len(industry_hits), 2)
    intent_score -= 4 if is_vendor else 0
    intent_score -= 2 if is_weak_page and not has_buyer_signal else 0
    intent_score = max(0, min(10, intent_score))

    if not company_name or is_vendor or intent_score < int(os.getenv("P1_MIN_ACCOUNT_INTENT_SCORE", "5")):
        return {}

    return {
        "company_name": company_name,
        "website": corporate_domain,
        "source": "serpapi_dork_gatekeeper",
        "confidence_hint": 0.74 if corporate_domain else 0.62,
        "signal_type": "web_intent_signal",
        "signal_description": snippet[:300] or title[:300],
        "signal_evidence_url": link,
        "raw_title": title,
        "raw_snippet": snippet,
        "raw_link": link,
        "intent_score": intent_score,
        "validation_status": "GATEKEEPER_APPROVED",
    }


def _dedupe_signal_accounts(companies: List[Dict], icp_config: Dict, max_accounts: int) -> List[Dict]:
    deduped = []
    seen = set()
    for company in companies:
        name = (company.get("company_name") or company.get("name") or "").strip()
        if not _is_probable_company_name(name):
            continue
        company["company_name"] = name
        company["website"] = _clean_domain(company.get("website") or company.get("company_domain") or "")
        context = _signal_account_context(company, icp_config)
        if not context["is_match"]:
            continue
        key = (company.get("website") or name).lower()
        if key in seen:
            continue
        seen.add(key)
        company["p1_account_context"] = context
        company["intent_verified"] = bool(company.get("signal_type") and company.get("signal_description"))
        company["lead_status"] = "verified_signal" if company["intent_verified"] else "account_signal_review"
        deduped.append(company)
        if len(deduped) >= max_accounts:
            break
    return deduped


def harvest_serpapi_signal_accounts(icp_config: Dict, max_accounts: int) -> List[Dict]:
    raw_results = _serpapi_harvest(icp_config, max_results=max(max_accounts * 8, 20))
    from validation.signal_verifier import SignalVerificationAgent
    verifier = SignalVerificationAgent(max_freshness_days=int(os.getenv("P1_MAX_FRESHNESS_DAYS", "90")))
    verified_accounts = verifier.verify_and_filter_accounts(raw_results, icp_config, max_accounts=max_accounts)
    return _dedupe_signal_accounts(verified_accounts, icp_config, max_accounts)


def discover_signal_accounts(icp_config: Dict, max_accounts: int) -> Tuple[List[Dict], List[str]]:
    methods = []
    industries = _split_values(icp_config.get("domains") or icp_config.get("industries"))
    locations = _split_values(icp_config.get("locations") or icp_config.get("location")) or ["United States"]
    topic = normalize_discovery_topic(icp_config.get("topic") or "", icp_config.get("domains") or "")
    raw_accounts = []

    try:
        dork_accounts = harvest_serpapi_signal_accounts(icp_config, max_accounts=max_accounts)
        if dork_accounts:
            methods.append("serpapi_dork_gatekeeper")
            raw_accounts.extend(dork_accounts)
    except Exception as exc:
        logger.warning(f"SerpAPI dork gatekeeper skipped/failed: {exc}")

    accounts = _dedupe_signal_accounts(raw_accounts, icp_config, max_accounts)
    if len(accounts) >= max_accounts:
        return accounts, methods

    try:
        from discovery.serper_intent_discovery import SerperIntentDiscovery

        serper = SerperIntentDiscovery()
        for location in locations:
            if len(raw_accounts) >= max_accounts * 2:
                break
            raw_accounts.extend(
                serper.discover(topic=topic, industries=industries, location=location, max_companies=max_accounts * 2)
            )
        methods.append("serper_intent")
    except Exception as exc:
        logger.warning(f"Serper account discovery skipped/failed: {exc}")

    accounts = _dedupe_signal_accounts(accounts + raw_accounts, icp_config, max_accounts)
    if len(accounts) >= max_accounts:
        return accounts, methods

    try:
        from discovery.serpapi_structured_discovery import SerpAPIStructuredDiscovery

        serpapi = SerpAPIStructuredDiscovery()
        serp_accounts = []
        for location in locations:
            if len(accounts) + len(serp_accounts) >= max_accounts * 2:
                break
            serp_accounts.extend(
                serpapi.discover(topic=topic, industries=industries, location=location, max_companies=max_accounts * 2)
            )
        methods.append("serpapi_structured")
        accounts = _dedupe_signal_accounts(accounts + serp_accounts, icp_config, max_accounts)
    except Exception as exc:
        logger.warning(f"SerpAPI account discovery skipped/failed: {exc}")

    from validation.signal_verifier import SignalVerificationAgent
    verifier = SignalVerificationAgent(max_freshness_days=int(os.getenv("P1_MAX_FRESHNESS_DAYS", "90")))
    final_accounts = verifier.verify_and_filter_accounts(accounts, icp_config, max_accounts=max_accounts)
    return final_accounts, methods


def _load_domain_cache() -> Dict:
    if not P1_CACHE_FILE.exists():
        return {}
    try:
        return json.loads(P1_CACHE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_domain_cache(cache: Dict) -> None:
    try:
        P1_CACHE_FILE.write_text(json.dumps(cache, indent=2, default=str), encoding="utf-8")
    except Exception as exc:
        logger.debug(f"Could not write Pipeline 1 domain cache: {exc}")


def _domain_cache_get(domain: str) -> List[Dict]:
    domain = _extract_root_domain(domain)
    if not domain:
        return []
    cached = _load_domain_cache().get(domain)
    if not isinstance(cached, dict):
        return []
    cached_at = float(cached.get("cached_at") or 0)
    if P1_CACHE_TTL_SECONDS > 0 and time.time() - cached_at > P1_CACHE_TTL_SECONDS:
        return []
    leads = cached.get("leads") or []
    if isinstance(leads, list):
        for lead in leads:
            if isinstance(lead, dict):
                lead["cache_status"] = "hit"
        return leads
    return []


def _domain_cache_set(domain: str, leads: List[Dict], account: Dict = None) -> None:
    domain = _extract_root_domain(domain)
    if not domain or not leads:
        return
    cache = _load_domain_cache()
    cache[domain] = {
        "cached_at": time.time(),
        "company_name": (account or {}).get("company_name") or (leads[0] or {}).get("company_name"),
        "signal_type": (account or {}).get("signal_type"),
        "signal_description": (account or {}).get("signal_description"),
        "leads": leads,
    }
    _save_domain_cache(cache)


def _apollo_headers() -> Dict[str, str]:
    return {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "X-Api-Key": os.getenv("APOLLO_API_KEY", ""),
    }


def _post_apollo_search(payload: Dict) -> Tuple[str, List[Dict]]:
    url = f"{APOLLO_BASE_URL}/mixed_people/api_search"
    try:
        response = requests.post(url, headers=_apollo_headers(), json=payload, timeout=30)
    except Exception as exc:
        logger.warning(f"Apollo search attempt failed: {exc}")
        return "error", []

    if response.status_code in {401, 403}:
        return "auth_error", []
    if response.status_code in {400, 422}:
        retry_payload = dict(payload)
        changed = False
        if retry_payload.pop("person_locations", None) is not None:
            changed = True
        if response.status_code == 422 and retry_payload.pop("q_organization_keyword_tags", None) is not None:
            changed = True
        if changed:
            try:
                response = requests.post(url, headers=_apollo_headers(), json=retry_payload, timeout=30)
            except Exception as exc:
                logger.warning(f"Apollo search retry failed: {exc}")
                return "error", []
            if response.status_code in {401, 403}:
                return "auth_error", []
    if response.status_code != 200:
        logger.warning(f"Apollo search failed: {response.status_code} - {response.text[:250]}")
        return "error", []
    return "success", response.json().get("people", [])


def _search_apollo_people(icp_config: Dict, titles: List[str], per_page: int) -> Tuple[str, List[Dict]]:
    if not os.getenv("APOLLO_API_KEY"):
        return "auth_error", []

    locations = _split_values(icp_config.get("locations") or icp_config.get("location"))
    industries = _split_values(icp_config.get("domains") or icp_config.get("industries"))
    topic = normalize_discovery_topic(icp_config.get("topic") or "", icp_config.get("domains") or "")
    normalized_context = _normalize_text(f"{topic} {' '.join(industries)}")
    org_keywords = _dedupe(
        industries + [
            keyword for keyword in [
                "field service", "dispatch", "facilities", "facility management",
                "hvac", "maintenance", "revenue operations", "sales prospecting",
                "email marketing", "marketing automation", "manufacturing", "saas", "software",
            ]
            if _text_has_term(normalized_context, keyword)
        ],
        max_items=20,
    )

    base_payload = {
        "per_page": min(max(per_page, 10), 100),
        "page": 1,
        "person_titles": titles,
    }
    if locations:
        base_payload["person_locations"] = locations

    attempts = []
    if org_keywords:
        attempts.append(("organization_keywords", {**base_payload, "q_organization_keyword_tags": org_keywords}))
    if topic:
        attempts.append(("topic_keywords", {**base_payload, "q_keywords": topic}))
    attempts.append(("title_location_filtered", base_payload))

    seen = set()
    candidates = []
    icp_titles = _split_values(icp_config.get("titles"))

    for attempt_name, payload in attempts:
        print(f"   Apollo search attempt: {attempt_name}")
        status, people = _post_apollo_search(payload)
        if status == "auth_error":
            return status, []
        if status != "success":
            continue

        print(f"      Found {len(people)} people before quality filters")
        rejection_counts = {"duplicate": 0, "title": 0, "location": 0, "organization": 0, "context": 0}
        for person in people:
            person_id = person.get("id")
            if person_id and person_id in seen:
                rejection_counts["duplicate"] += 1
                continue

            title_gate = title_matches_or_relevant_alternate(person.get("title") or "", icp_titles, icp_config)
            context = _company_context(person, icp_config)
            used_org_filter = "q_organization_keyword_tags" in payload
            used_location_filter = bool(payload.get("person_locations"))
            if used_org_filter and not context["is_match"]:
                context["is_match"] = True
                context["hits"] = org_keywords[:5]
                context["search_context_assumed"] = True
            if used_location_filter and not context["location_ok"]:
                context["location_ok"] = True
                context["location_assumed_from_search_filter"] = True

            if not title_gate["is_match"]:
                rejection_counts["title"] += 1
                continue
            if not context["location_ok"]:
                rejection_counts["location"] += 1
                continue
            if not context["has_org_identity"]:
                rejection_counts["organization"] += 1
                continue
            if not context["is_match"] and not used_org_filter:
                rejection_counts["context"] += 1
                continue

            if person_id:
                seen.add(person_id)
            person["_p1_context"] = context
            person["_p1_attempt"] = attempt_name
            candidates.append(person)

        if any(rejection_counts.values()):
            print(
                "      Rejected after filters: "
                + ", ".join(f"{key}={value}" for key, value in rejection_counts.items() if value)
            )
        if len(candidates) >= per_page:
            break

    return "success", candidates[:per_page]


def _ensure_account_domain(company: Dict) -> str:
    domain = _clean_domain(company.get("website") or company.get("company_domain") or "")
    if domain and "linkedin.com" not in domain:
        return domain

    try:
        from discovery.serper_company_validate import SERPER_UNAVAILABLE, search_company_website, validate_company_linkedin

        linkedin_url, website_domain = validate_company_linkedin(company.get("company_name") or "", None)
        if linkedin_url and linkedin_url != SERPER_UNAVAILABLE:
            company["linkedin_url"] = linkedin_url
        domain = _clean_domain(website_domain)
        if not domain:
            domain = _clean_domain(search_company_website(company.get("company_name") or ""))
    except Exception as exc:
        logger.debug(f"Could not resolve domain for {company.get('company_name')}: {exc}")

    if domain and "linkedin.com" not in domain:
        company["website"] = domain
        return domain
    return ""


def _apollo_domain_people_search(domain: str, titles: List[str], locations: List[str], per_account: int) -> Tuple[str, List[Dict]]:
    payload = {
        "q_organization_domains": [domain],
        "person_titles": titles,
        "per_page": min(max(per_account * 5, 10), 25),
        "page": 1,
    }
    if locations:
        payload["person_locations"] = locations[:10]
    return _post_apollo_search(payload)


def _search_account_people(
    company: Dict,
    icp_config: Dict,
    primary_titles: List[str],
    fallback_titles: List[str],
    per_account: int,
) -> Tuple[str, List[Dict]]:
    domain = _ensure_account_domain(company)
    if not domain:
        return "no_domain", []
    if not os.getenv("APOLLO_API_KEY"):
        return "auth_error", []

    locations = _split_values(icp_config.get("locations") or icp_config.get("location"))
    icp_titles = _split_values(icp_config.get("titles"))

    def usable_people(raw_people: List[Dict], title_stage: str) -> List[Dict]:
        people = []
        for person in raw_people:
            if not person.get("id") or not person.get("has_email"):
                continue
            title_gate = title_matches_or_relevant_alternate(person.get("title") or "", icp_titles, icp_config)
            if not title_gate["is_match"]:
                continue
            person["_p1_signal_account"] = company
            person["_p1_title_stage"] = title_stage
            person["_p1_context"] = {
                "is_match": True,
                "hits": (company.get("p1_account_context") or {}).get("topic_hits", [])
                + (company.get("p1_account_context") or {}).get("industry_hits", []),
                "location_ok": True,
                "has_org_identity": True,
                "domain_known": True,
            }
            people.append(person)
            if len(people) >= per_account:
                break
        return people

    status, raw_people = _apollo_domain_people_search(domain, primary_titles, locations, per_account)
    if status == "auth_error":
        return status, []
    people = usable_people(raw_people, "primary")
    if not people and fallback_titles:
        status, raw_people = _apollo_domain_people_search(domain, fallback_titles, locations, per_account)
        if status == "auth_error":
            return status, []
        people = usable_people(raw_people, "fallback")
    return "success", people


def _search_signal_account_people(
    accounts: List[Dict],
    icp_config: Dict,
    primary_titles: List[str],
    fallback_titles: List[str],
    max_people: int,
) -> Tuple[str, List[Dict]]:
    people = []
    per_account = max(2, min(5, max_people))
    seen = set()
    for company in accounts:
        status, account_people = _search_account_people(company, icp_config, primary_titles, fallback_titles, per_account)
        if status == "auth_error":
            return status, []
        for person in account_people:
            person_id = person.get("id")
            if person_id and person_id in seen:
                continue
            if person_id:
                seen.add(person_id)
            people.append(person)
            if len(people) >= max_people:
                return "success", people
    return "success", people


def _bulk_enrich_people(person_ids: List[str]) -> Dict[str, Dict]:
    if not person_ids:
        return {}

    enriched = {}
    url = f"{APOLLO_BASE_URL}/people/bulk_match"
    batch_size = 10
    for index in range(0, len(person_ids), batch_size):
        batch = person_ids[index:index + batch_size]
        payload = {"details": [{"id": person_id} for person_id in batch], "reveal_personal_emails": True}
        try:
            response = requests.post(url, headers=_apollo_headers(), json=payload, timeout=45)
        except Exception as exc:
            logger.warning(f"Apollo bulk enrichment failed: {exc}")
            continue
        if response.status_code in {401, 403}:
            raise PermissionError("Apollo API credentials are missing or invalid.")
        if response.status_code != 200:
            logger.warning(f"Apollo bulk enrichment failed: {response.status_code} - {response.text[:250]}")
            continue
        for match in response.json().get("matches", []):
            if match.get("id"):
                enriched[match["id"]] = match
        if index + batch_size < len(person_ids):
            time.sleep(0.5)
    return enriched


def _domain_from_org(org: Dict) -> str:
    domain = org.get("primary_domain") or org.get("domain") or org.get("website_url") or ""
    return _clean_domain(domain)


def _lead_from_apollo(person: Dict, enriched: Dict, icp_config: Dict) -> Dict:
    signal_account = person.get("_p1_signal_account") or {}
    org = enriched.get("organization") or person.get("organization") or {}
    if not isinstance(org, dict):
        org = {}

    first_name = enriched.get("first_name") or person.get("first_name") or ""
    last_name = enriched.get("last_name") or person.get("last_name") or person.get("last_name_obfuscated") or ""
    name = enriched.get("name") or f"{first_name} {last_name}".strip()
    context = person.get("_p1_context") or _company_context(person, icp_config)
    company_domain = _domain_from_org(org) or _clean_domain(signal_account.get("website") or "")

    company_confidence = 0.52
    if signal_account:
        company_confidence = 0.62 if signal_account.get("intent_verified") else 0.56
    if context.get("is_match"):
        company_confidence += 0.08
    if company_domain:
        company_confidence += 0.05

    phone_numbers = enriched.get("phone_numbers") or []
    signal_description = (
        signal_account.get("signal_description")
        or "Verified Apollo contact matching ICP title, location, and organization context."
    )
    signal_type = signal_account.get("signal_type") or "apollo_verified_contact"
    signal_url = signal_account.get("signal_evidence_url") or signal_account.get("raw_link") or ""
    intent_verified = bool(signal_account.get("intent_verified"))
    hits = context.get("hits") or []

    return {
        "name": name,
        "title": enriched.get("title") or person.get("title") or "",
        "company_name": signal_account.get("company_name") or org.get("name") or person.get("organization_name") or "",
        "company_domain": company_domain,
        "website": company_domain,
        "email": enriched.get("email") or "",
        "linkedin_url": enriched.get("linkedin_url") or person.get("linkedin_url") or "",
        "phone": phone_numbers[0].get("raw_number") if phone_numbers else None,
        "location": enriched.get("city") or person.get("city") or person.get("location") or "",
        "industry": org.get("industry") or "",
        "company_industry": org.get("industry") or "",
        "company_location": " ".join(str(value) for value in [org.get("city"), org.get("state"), org.get("country")] if value),
        "company_description": org.get("short_description") or org.get("seo_description") or signal_account.get("raw_snippet") or "",
        "company_raw_evidence": (
            signal_account.get("raw_snippet")
            or signal_account.get("raw_title")
            or f"Apollo organization/context match: {', '.join(hits)}"
        ),
        "source": "serper_serpapi_signal_apollo_verified" if signal_account else "apollo_icp_verified_contact",
        "verified": True,
        "company_confidence": round(min(company_confidence, 0.72), 2),
        "signal_type": signal_type,
        "signal_description": signal_description,
        "evidence_url": signal_url,
        "intent_verified": intent_verified,
        "lead_status": "verified_signal" if intent_verified else "verified_contact_review",
        "published_at": signal_account.get("published_at"),
        "freshness_days": signal_account.get("freshness_days"),
        "verification_status": signal_account.get("verification_status", "SUPPORTED" if intent_verified else "UNVERIFIED"),
        "buyer_vs_vendor": signal_account.get("buyer_vs_vendor", "BUYER_IMPLEMENTER"),
        "validation_status": "SIGNAL_ACCOUNT_APOLLO_VERIFIED" if signal_account else "APOLLO_ICP_VERIFIED_CONTACT",
        "validation_note": (
            "External account signal found by Serper/SerpAPI; contact verified by Apollo."
            if signal_account else "Verified contact; no confirmed buying-intent signal."
        ),
        "icp_context_match": bool(context.get("is_match")),
        "icp_context_checks": {
            "industry_or_topic_context": bool(context.get("is_match")),
            "location_ok": bool(context.get("location_ok")),
            "context_assumed_from_search_filter": bool(context.get("search_context_assumed")),
        },
        "location_constrained_discovery": bool(_split_values(icp_config.get("locations") or icp_config.get("location"))),
    }


def _score_leads(leads: List[Dict], icp_config: Dict, min_send_threshold: float) -> Tuple[List[Dict], Dict[str, List[Dict]]]:
    icp_titles = _split_values(icp_config.get("titles"))
    tiers = {"PLATINUM": [], "GOLD": [], "SILVER": [], "BRONZE": [], "REJECTED": []}
    scored = []

    for lead in leads:
        title_gate = title_matches_or_relevant_alternate(lead.get("title", ""), icp_titles, icp_config)
        if not title_gate["is_match"]:
            continue

        title_result = calculate_title_match_score(lead.get("title", ""), icp_titles)
        if not title_result["is_valid"]:
            continue
        if title_result["confidence_score"] < 0.50 and title_gate["is_match"]:
            title_result["confidence_score"] = 0.55
            title_result["match_type"] = title_gate["match_type"]
            title_result["explanation"] = "ICP-aware alternate title accepted for assisted review"

        lead["title_confidence"] = title_result["confidence_score"]
        lead["title_match_type"] = title_result["match_type"]
        lead_result = calculate_final_lead_score(
            lead,
            lead.get("company_confidence", 0.52),
            title_result["confidence_score"],
        )

        context_ok = bool(lead.get("icp_context_match") or (lead.get("company_raw_evidence") or "").replace("Apollo organization/context match:", "").strip())
        lead_result["icp_title_match_type"] = title_gate["match_type"]
        lead_result["icp_context_match"] = context_ok
        lead_result["icp_context_checks"] = lead.get("icp_context_checks") or {
            "industry_or_topic_context": context_ok,
            "location_ok": True,
        }
        lead_result.setdefault("lead", {})["icp_title_match_type"] = title_gate["match_type"]
        lead_result.setdefault("lead", {})["icp_context_match"] = context_ok

        issues = lead_result.get("validation_issues", [])
        if not context_ok:
            issues.append("No Apollo organization context matched the ICP.")
        has_verified_signal = bool(lead.get("intent_verified") and lead.get("lead_status") == "verified_signal")

        if (
            lead_result.get("is_valid")
            and lead_result.get("confidence_score", 0) >= min_send_threshold
            and context_ok
            and has_verified_signal
            and not issues
        ):
            lead_result["should_send"] = True
            lead_result["lead_quality"] = "SEND_READY"
        else:
            lead_result["should_send"] = False
            lead_result["lead_quality"] = "ASSISTED_REVIEW"
            if not has_verified_signal:
                issues.append("No confirmed buying-intent signal; review before outreach.")
        lead_result["validation_issues"] = issues

        if lead_result.get("is_valid") and lead_result.get("confidence_score", 0) >= min_send_threshold and context_ok:
            scored.append(lead_result)
            tiers[lead_result["tier"]].append(lead_result)
        elif lead_result.get("tier") == "REJECTED":
            tiers["REJECTED"].append(lead_result)

    return scored, tiers


def limit_qualified_leads(scored_leads: List[Dict], max_total: int, max_per_company: int = 2) -> List[Dict]:
    selected = []
    per_company_counts = {}
    for scored_lead in sorted(scored_leads, key=lambda item: item.get("confidence_score", 0), reverse=True):
        lead = scored_lead.get("lead") or {}
        company_key = (lead.get("company_name") or "").strip().lower()
        if company_key and per_company_counts.get(company_key, 0) >= max_per_company:
            continue
        if company_key:
            per_company_counts[company_key] = per_company_counts.get(company_key, 0) + 1
        selected.append(scored_lead)
        if len(selected) >= max_total:
            break
    return selected


def run_pipeline(icp_config: Dict, use_agent: bool = False, min_send_threshold: float = 0.45) -> Dict:
    start = time.time()
    icp_config = dict(icp_config or {})
    icp_config["locations"] = icp_config.get("locations") or icp_config.get("location") or "United States"
    icp_config["domains"] = icp_config.get("domains") or icp_config.get("industries") or ""
    icp_config["num_companies"] = int(icp_config.get("num_companies") or icp_config.get("num_leads") or 10)
    icp_config["titles"] = normalize_title_list(icp_config.get("titles") or "CEO, Founder, VP Operations")

    target_count = max(1, min(int(icp_config["num_companies"]), 50))
    search_size = int(os.getenv("P1_APOLLO_SEARCH_SIZE", str(min(max(target_count * 20, 40), 100))))
    max_enrich = int(os.getenv("MAX_P1_APOLLO_RESCUE_ENRICH", str(min(max(target_count * 3, target_count), 25))))
    enable_apollo_rescue = os.getenv("P1_ENABLE_APOLLO_RESCUE", "true").lower() in {"1", "true", "yes"}

    print("\n" + "=" * 90)
    print("PIPELINE 1 VERIFIED - QUALITY-FIRST CONTACT GENERATION")
    print("=" * 90)
    print("\nICP Configuration:")
    print(f"   Topic: {icp_config.get('topic')}")
    print(f"   Industries: {icp_config.get('domains')}")
    print(f"   Titles: {icp_config.get('titles')}")
    print(f"   Location: {icp_config.get('locations')}")
    print(f"   Target: {target_count} companies")

    primary_titles = _split_values(icp_config.get("titles"))
    fallback_titles = build_apollo_fallback_titles(icp_config)
    rescue_titles = _dedupe(primary_titles + fallback_titles, max_items=28)

    print("\nPhase 1: Serper/SerpAPI account signal discovery")
    signal_accounts, discovery_methods = discover_signal_accounts(icp_config, max_accounts=max(target_count * 2, 5))
    print(f"   Signal accounts discovered: {len(signal_accounts)}")
    if discovery_methods:
        print(f"   Discovery methods: {', '.join(discovery_methods)}")
    for account in signal_accounts[:5]:
        print(f"   - {account.get('company_name')} ({account.get('signal_type') or account.get('source')})")

    print("\nPhase 2: Domain cache barrier")
    cached_leads = []
    uncached_accounts = []
    for account in signal_accounts:
        domain = _ensure_account_domain(account)
        if domain:
            account["website"] = domain
            cached = _domain_cache_get(domain)
            if cached:
                cached_leads.extend(cached)
                continue
        uncached_accounts.append(account)
    print(f"   Cache hits: {len(cached_leads)} leads")
    print(f"   Domains/accounts requiring Apollo: {len(uncached_accounts)}")

    print("\nPhase 3: Apollo contact verification inside signal accounts")
    apollo_rescue_used = False
    status, candidates = _search_signal_account_people(
        uncached_accounts,
        icp_config,
        primary_titles,
        fallback_titles,
        max_people=max_enrich,
    )
    if status == "auth_error":
        return {
            "status": "auth_error",
            "error": "Apollo API credentials are missing or invalid. Update APOLLO_API_KEY and restart the backend.",
            "qualified_leads": [],
            "stats": {},
        }

    if not candidates and enable_apollo_rescue:
        print("   No signal-account contacts found; using Apollo ICP rescue as review-only fallback")
        apollo_rescue_used = True
        status, candidates = _search_apollo_people(icp_config, rescue_titles, per_page=search_size)
        if status == "auth_error":
            return {
                "status": "auth_error",
                "error": "Apollo API credentials are missing or invalid. Update APOLLO_API_KEY and restart the backend.",
                "qualified_leads": [],
                "stats": {},
            }

    email_candidates = [person for person in candidates if person.get("id") and person.get("has_email")]
    print(f"   Candidates after ICP filters: {len(candidates)}")
    print(f"   Candidates with email availability: {len(email_candidates)}")

    print("\nPhase 4: Apollo email enrichment")
    try:
        enriched_map = _bulk_enrich_people([person["id"] for person in email_candidates[:max_enrich]])
    except PermissionError as exc:
        return {"status": "auth_error", "error": str(exc), "qualified_leads": [], "stats": {}}

    leads = list(cached_leads)
    fresh_leads = []
    for person in email_candidates:
        enriched = enriched_map.get(person.get("id"))
        if not enriched or not enriched.get("email"):
            continue
        lead = _lead_from_apollo(person, enriched, icp_config)
        if lead.get("email") and lead.get("company_name"):
            leads.append(lead)
            fresh_leads.append(lead)

    leads_by_domain = {}
    account_by_domain = {
        _extract_root_domain(account.get("website")): account
        for account in signal_accounts
        if account.get("website")
    }
    for lead in fresh_leads:
        domain = _extract_root_domain(lead.get("company_domain") or lead.get("website"))
        if domain:
            leads_by_domain.setdefault(domain, []).append(lead)
    for domain, domain_leads in leads_by_domain.items():
        _domain_cache_set(domain, domain_leads, account=account_by_domain.get(domain))

    print(f"   Enriched verified contacts: {len(leads)}")

    print("\nPhase 5: Confidence scoring")
    scored, tiers = _score_leads(leads, icp_config, min_send_threshold=min_send_threshold)
    qualified = limit_qualified_leads(
        scored,
        max_total=target_count,
        max_per_company=int(os.getenv("MAX_P1_LEADS_PER_COMPANY", "2")),
    )

    stats = {
        "runtime_seconds": round(time.time() - start, 2),
        "search_method": (
            "serper_serpapi_signal_accounts_then_apollo"
            if not apollo_rescue_used else
            "serper_serpapi_signal_accounts_then_apollo_rescue"
        ),
        "discovery_methods": discovery_methods,
        "signal_accounts_discovered": len(signal_accounts),
        "cache_hit_leads": len(cached_leads),
        "uncached_accounts": len(uncached_accounts),
        "apollo_rescue_used": apollo_rescue_used,
        "apollo_candidates": len(candidates),
        "email_available_candidates": len(email_candidates),
        "emails_enriched": len(enriched_map),
        "verified_contacts": len(leads),
        "qualified_review_contacts": len(qualified),
        "send_ready": sum(1 for lead in qualified if lead.get("should_send") is True),
        "note": "Pipeline 1 is signal-account-first. Apollo is used for contact verification, with optional review-only rescue.",
    }

    result = {
        "status": "success",
        "qualified_leads": qualified,
        "stats": stats,
        "tier_breakdown": {tier: len(items) for tier, items in tiers.items()},
    }

    try:
        output_path = Path(REPO_ROOT) / "pipeline1_verified_results.json"
        output_path.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    except Exception as exc:
        logger.debug(f"Could not write Pipeline 1 results file: {exc}")

    print(f"\nPipeline 1 complete: {len(qualified)} verified contacts returned for review")
    return result


if __name__ == "__main__":
    print("Pipeline 1 runner expects ICP input from the API/UI.")
