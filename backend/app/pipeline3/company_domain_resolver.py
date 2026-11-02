"""Company/domain resolution for Pipeline 3 LinkedIn intent signals.

LinkedIn comments often give us a person and a headline before Apollo gives us
an account. This resolver turns that social identity into a company/domain key
so low-level intent can route to buyer personas at the same account.
"""

import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlparse

import requests
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    def load_dotenv(*args, **kwargs):
        return False


logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[3]
load_dotenv(REPO_ROOT / ".env")

SERPAPI_ENDPOINT = "https://serpapi.com/search.json"
CACHE_FILE = Path(__file__).parent / "company_domain_cache.json"

BLOCKED_DOMAINS = {
    "linkedin.com",
    "facebook.com",
    "instagram.com",
    "twitter.com",
    "x.com",
    "youtube.com",
    "crunchbase.com",
    "zoominfo.com",
    "apollo.io",
    "glassdoor.com",
    "indeed.com",
    "ziprecruiter.com",
    "google.com",
}


def clean_domain(value: Any) -> str:
    value = str(value or "").strip()
    if not value:
        return ""
    if "://" not in value:
        value = f"https://{value}"
    try:
        host = urlparse(value).netloc.lower().split("@")[-1].split(":")[0]
    except Exception:
        host = value.lower()
    if host.startswith("www."):
        host = host[4:]
    if not host or "." not in host:
        return ""
    return host.split("/", 1)[0]


def root_domain(value: Any) -> str:
    domain = clean_domain(value)
    if not domain:
        return ""
    parts = [part for part in domain.split(".") if part]
    two_level_suffixes = {
        "co.uk", "com.au", "com.br", "co.in", "com.sg", "co.za", "com.mx",
        "co.nz", "com.ph", "com.my", "com.tr", "co.jp",
    }
    if len(parts) >= 3 and ".".join(parts[-2:]) in two_level_suffixes:
        return ".".join(parts[-3:])
    if len(parts) >= 2:
        return ".".join(parts[-2:])
    return domain


def company_from_headline(headline: str) -> str:
    headline = re.sub(r"\s+", " ", str(headline or "")).strip()
    if not headline:
        return ""

    patterns = [
        r"\bat\s+([^|,;/]+)",
        r"\b@\s*([^|,;/]+)",
        r"\bwith\s+([^|,;/]+)",
    ]
    for pattern in patterns:
        match = re.search(pattern, headline, flags=re.IGNORECASE)
        if match:
            candidate = match.group(1).strip(" .-")
            if _looks_like_company(candidate):
                return candidate
    return ""


def _looks_like_company(value: str) -> bool:
    value = re.sub(r"\s+", " ", str(value or "")).strip()
    lowered = value.lower()
    if len(value) < 2 or len(value) > 80:
        return False
    blocked = {
        "open to work", "student", "freelancer", "self employed",
        "independent consultant", "consultant",
    }
    return lowered not in blocked


def _load_cache() -> Dict[str, Dict]:
    if not CACHE_FILE.exists():
        return {}
    try:
        data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_cache(cache: Dict[str, Dict]) -> None:
    try:
        CACHE_FILE.write_text(json.dumps(cache, indent=2), encoding="utf-8")
    except Exception as exc:
        logger.debug("Could not write company domain cache: %s", exc)


class CompanyDomainResolver:
    def __init__(self):
        self.serpapi_key = os.getenv("SERPAPI_API_KEY") or os.getenv("SERPAPI_KEY")

    def enrich_lead_identity(self, lead: Dict[str, Any], icp_inputs: Dict[str, Any]) -> Dict[str, Any]:
        """Fill company/company_domain/company_linkedin_url when possible."""
        lead = dict(lead or {})

        company = (
            lead.get("company")
            or lead.get("company_name")
            or lead.get("organization_name")
            or company_from_headline(lead.get("title") or lead.get("headline") or "")
        )
        if company and not lead.get("company"):
            lead["company"] = company

        linkedin_company = (
            lead.get("company_linkedin_url")
            or lead.get("organization_linkedin_url")
            or lead.get("company_page")
        )
        if linkedin_company:
            lead["company_linkedin_url"] = linkedin_company

        domain = root_domain(
            lead.get("company_domain")
            or lead.get("organization_domain")
            or lead.get("website")
            or lead.get("company_website")
        )
        if domain:
            lead["company_domain"] = domain
            return lead

        cache_key = self._cache_key(company, linkedin_company)
        cache = _load_cache()
        cached = cache.get(cache_key) if cache_key else None
        if cached:
            lead.update({k: v for k, v in cached.items() if v})
            return lead

        resolved = self.resolve_domain(company, icp_inputs)
        if resolved:
            lead["company_domain"] = resolved
            if cache_key:
                cache[cache_key] = {
                    "company": company,
                    "company_domain": resolved,
                    "company_linkedin_url": linkedin_company,
                }
                _save_cache(cache)
        return lead

    def resolve_domain(self, company: str, icp_inputs: Dict[str, Any]) -> str:
        company = re.sub(r"\s+", " ", str(company or "")).strip()
        if not company or not self.serpapi_key:
            return ""

        domains = icp_inputs.get("domains") or icp_inputs.get("industries") or ""
        locations = icp_inputs.get("locations") or ""
        query = (
            f'"{company}" official website {domains} {locations} '
            "-linkedin -facebook -crunchbase -zoominfo -glassdoor -indeed"
        )
        try:
            response = requests.get(
                SERPAPI_ENDPOINT,
                params={"engine": "google", "q": query, "api_key": self.serpapi_key, "num": 8},
                timeout=20,
            )
            if response.status_code != 200:
                logger.debug("SerpAPI company domain lookup failed: %s", response.status_code)
                return ""
            for item in response.json().get("organic_results", []) or []:
                domain = root_domain(item.get("link"))
                if self._is_acceptable_domain(domain):
                    return domain
        except Exception as exc:
            logger.debug("Company domain lookup failed for %s: %s", company, exc)
        return ""

    def _cache_key(self, company: Optional[str], linkedin_company: Optional[str]) -> str:
        key = (linkedin_company or company or "").strip().lower()
        return re.sub(r"\s+", " ", key)

    def _is_acceptable_domain(self, domain: str) -> bool:
        if not domain:
            return False
        if domain in BLOCKED_DOMAINS:
            return False
        if any(domain.endswith("." + blocked) for blocked in BLOCKED_DOMAINS):
            return False
        return True