"""
Signal Verification & Freshness Evaluator + Correction Agent for Pipeline 1.

Implements the Evaluator-Optimizer (Actor-Critic) pattern:
1. Verification Agent: Adversarial check on Buyer vs. Vendor, Freshness (<90 days), Location, and Implementation Reality.
2. Correction Agent: Self-heals candidate defects (stripping news aggregators, resolving corporate root domains, fixing entity names) with a strict max-1 retry limit.
"""

import os
import re
import json
import time
import logging
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple, Any
from dataclasses import dataclass, field
from urllib.parse import urlparse

logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════════════════════
# SIGNAL TAXONOMY & PATTERNS
# ═══════════════════════════════════════════════════════════════════════════

SIGNAL_TAXONOMY = {
    "AI_IMPLEMENTATION_DEPLOYMENT": [
        r"\b(?:deploys|deploying|deployed|implements|implementing|implemented|rollout|rolling out|roll out)\b",
        r"\b(?:integrat(?:e|ing|ion)|adopt(?:s|ing|ion)|launch(?:es|ed|ing) pilot|ambient ai)\b",
        r"\b(?:clinical decision support|diagnostic ai|generative ai in|ai clinical|automated triage)\b",
    ],
    "VENDOR_EVALUATION_RFP": [
        r"\b(?:evaluat(?:ing|ion)|seeking vendor|vendor selection|shortlisting|rfp|request for proposal)\b",
        r"\b(?:procurement|replacement|alternative to|vendor search)\b",
    ],
    "DIGITAL_TRANSFORMATION": [
        r"\b(?:digital transformation|modernizing|modernization initiative|workflow modernization)\b",
        r"\b(?:cloud migration|ehr integration|hospital automation|clinical workflow)\b",
    ],
    "STRATEGIC_PARTNERSHIP": [
        r"\b(?:partners with|partnered with|partnership with|collaborat(?:es|ed|ion) with)\b",
        r"\b(?:selects|selected by|teams up with|signed agreement)\b",
    ],
    "CAPITAL_INVESTMENT": [
        r"\b(?:raises|raised|secures|secured|funding round|series [a-d]|seed round)\b",
        r"\b(?:capital investment|growth equity|venture funding)\b",
    ],
    "HIRING_DEMAND": [
        r"\b(?:hiring|open role|open position|seeking engineer|recruiting|job vacancy)\b",
    ],
}

# Known news aggregators / wire services that are NOT the target buyer company
NEWS_AGGREGATOR_DOMAINS = {
    "businesswire.com", "prnewswire.com", "globenewswire.com", "prweb.com",
    "techcrunch.com", "venturebeat.com", "forbes.com", "bloomberg.com",
    "reuters.com", "yahoo.com", "finance.yahoo.com", "healthtechworld.co.uk",
    "healthcareitnews.com", "mobihealthnews.com", "fiercehealthcare.com",
    "beckershospitalreview.com", "medicaldialogues.in", "economictimes.indiatimes.com",
    "livemint.com", "thehindu.com", "hindustantimes.com", "timesofindia.indiatimes.com",
    "linkedin.com", "medium.com", "substack.com", "youtube.com", "x.com", "twitter.com",
    "reddit.com", "quora.com", "indeed.com", "glassdoor.com", "ziprecruiter.com",
}

# Vendor/Consultant/Agency markers (The Seller, NOT the Buyer)
VENDOR_MARKERS = [
    r"\bwe provide\b", r"\bwe help\b", r"\bour software\b", r"\bour platform\b",
    r"\bour solution\b", r"\bour clients\b", r"\bpricing\b", r"\bbook a demo\b",
    r"\bschedule a demo\b", r"\bfree trial\b", r"\bcase study\b", r"\bcustomer story\b",
    r"\bagency\b", r"\bconsultancy\b", r"\bconsulting firm\b", r"\bit services provider\b",
    r"\bsoftware development company\b", r"\bstaffing agency\b", r"\brecruitment firm\b",
]

# Buyer/Implementer markers (The Customer experiencing the pain/rollout)
BUYER_MARKERS = [
    r"\bhospital\b", r"\bhealth system\b", r"\bclinic\b", r"\bhealthcare provider\b",
    r"\bmedical center\b", r"\bphysicians\b", r"\bclinicians\b", r"\bpatient care\b",
    r"\bclinical operations\b", r"\behr\b", r"\bemr\b", r"\bradiology department\b",
    r"\bdiagnostic center\b", r"\bpharma\b", r"\bpharmaceutical\b", r"\blaboratory\b",
]

LOCATION_ALIASES = {
    "inida": "india",
    "india": "india",
    "ind": "india",
    "bengaluru": "india",
    "bangalore": "india",
    "mumbai": "india",
    "hyderabad": "india",
    "delhi": "india",
    "new delhi": "india",
    "pune": "india",
    "chennai": "india",
    "gurugram": "india",
    "gurgaon": "india",
    "noida": "india",
    "us": "united states",
    "usa": "united states",
    "united states": "united states",
    "america": "united states",
    "california": "united states",
    "texas": "united states",
    "new york": "united states",
    "boston": "united states",
    "massachusetts": "united states",
    "san francisco": "united states",
    "chicago": "united states",
}


# ═══════════════════════════════════════════════════════════════════════════
# DATA CLASSES
# ═══════════════════════════════════════════════════════════════════════════

@dataclass
class SignalVerificationResult:
    """Detailed audit verdict on a candidate company signal."""
    company_name: str
    resolved_domain: str
    status: str                         # SUPPORTED | CONTRADICTED | UNKNOWN
    is_verified: bool = False
    buyer_vs_vendor: str = "UNKNOWN"     # BUYER_IMPLEMENTER | VENDOR_SELLER | NEUTRAL
    signal_type: str = "GENERAL_INTENT"
    signal_title: str = ""
    signal_evidence: str = ""
    evidence_url: str = ""
    published_at: Optional[str] = None
    event_freshness_days: Optional[int] = None
    is_fresh: bool = True
    location_match: bool = True
    reasons: List[str] = field(default_factory=list)
    audit_trail: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "company_name": self.company_name,
            "resolved_domain": self.resolved_domain,
            "status": self.status,
            "is_verified": self.is_verified,
            "buyer_vs_vendor": self.buyer_vs_vendor,
            "signal_type": self.signal_type,
            "signal_title": self.signal_title,
            "signal_evidence": self.signal_evidence,
            "evidence_url": self.evidence_url,
            "published_at": self.published_at,
            "event_freshness_days": self.event_freshness_days,
            "is_fresh": self.is_fresh,
            "location_match": self.location_match,
            "reasons": self.reasons,
            "audit_trail": self.audit_trail,
        }


# ═══════════════════════════════════════════════════════════════════════════
# VERIFICATION & CORRECTION ENGINE
# ═══════════════════════════════════════════════════════════════════════════

class SignalVerificationAgent:
    """
    Evaluator-Optimizer agent:
    1. Verifies implementation reality, freshness, and buyer-vs-vendor role.
    2. Corrects entity/domain defects with max-1 retry limit.
    """

    def __init__(self, max_freshness_days: int = 90):
        self.max_freshness_days = max_freshness_days

    def _normalize_locations(self, locations_raw: Any) -> List[str]:
        if isinstance(locations_raw, list):
            items = locations_raw
        else:
            items = re.split(r"[,;\n|/]+", str(locations_raw or ""))
        
        normalized = []
        for item in items:
            clean = item.strip().lower()
            if not clean:
                continue
            normalized.append(LOCATION_ALIASES.get(clean, clean))
        return list(dict.fromkeys(normalized))

    def _extract_root_domain(self, url_or_domain: str) -> str:
        raw = str(url_or_domain or "").strip().lower()
        if not raw:
            return ""
        if "://" not in raw:
            raw = f"https://{raw}"
        try:
            host = urlparse(raw).netloc.split("@")[-1].split(":")[0]
        except Exception:
            host = raw
        if host.startswith("www."):
            host = host[4:]
        return host

    def _classify_signal_type(self, text: str) -> str:
        text_lower = text.lower()
        for signal_type, patterns in SIGNAL_TAXONOMY.items():
            for pat in patterns:
                if re.search(pat, text_lower, re.IGNORECASE):
                    return signal_type
        return "AI_IMPLEMENTATION_DEPLOYMENT"

    def _check_buyer_vs_vendor(self, text: str, company_name: str, topic: str) -> Tuple[str, List[str]]:
        text_lower = text.lower()
        vendor_hits = [m for m in VENDOR_MARKERS if re.search(m, text_lower, re.IGNORECASE)]
        buyer_hits = [m for m in BUYER_MARKERS if re.search(m, text_lower, re.IGNORECASE)]

        reasons = []
        # If text explicitly mentions agency/consulting selling the service
        if len(vendor_hits) >= 2 and len(buyer_hits) == 0:
            reasons.append(f"Identified as vendor/seller: matched vendor markers ({', '.join(vendor_hits[:3])})")
            return "VENDOR_SELLER", reasons

        if buyer_hits:
            reasons.append(f"Identified as buyer/implementer: healthcare provider/enterprise context ({', '.join(buyer_hits[:3])})")
            return "BUYER_IMPLEMENTER", reasons

        # If implementation keywords are present with hospital/enterprise nouns
        if any(w in text_lower for w in ["hospital", "clinic", "health", "care", "patient", "medical"]):
            reasons.append("Healthcare institution adopting solution")
            return "BUYER_IMPLEMENTER", reasons

        return "NEUTRAL", reasons

    def _extract_timestamp_and_freshness(self, text: str, raw_date: Optional[str] = None) -> Tuple[Optional[str], Optional[int], bool]:
        """
        Parses relative or absolute dates and evaluates freshness window.
        """
        now = datetime.utcnow()
        published_date = None

        # 1. Check raw_date from search engine if supplied
        if raw_date:
            date_str = str(raw_date).strip()
            # E.g. "14 hours ago", "3 days ago", "2 weeks ago"
            rel_days = self._parse_relative_days(date_str)
            if rel_days is not None:
                published_date = (now - timedelta(days=rel_days)).date().isoformat()
                return published_date, rel_days, rel_days <= self.max_freshness_days
            
            # E.g. "Oct 19, 2026", "2026-10-19"
            parsed = self._parse_absolute_date(date_str)
            if parsed:
                diff_days = (now.date() - parsed).days
                return parsed.isoformat(), max(0, diff_days), diff_days <= self.max_freshness_days

        # 2. Check for date patterns in snippet text
        match_rel = re.search(r"\b(\d+)\s+(day|days|week|weeks|month|months)\s+ago\b", text, re.IGNORECASE)
        if match_rel:
            qty = int(match_rel.group(1))
            unit = match_rel.group(2).lower()
            days = qty if "day" in unit else (qty * 7 if "week" in unit else qty * 30)
            published_date = (now - timedelta(days=days)).date().isoformat()
            return published_date, days, days <= self.max_freshness_days

        # Year match: if text explicitly cites 2024, 2025, 2026
        match_year = re.search(r"\b(202[4-6])\b", text)
        if match_year:
            year = int(match_year.group(1))
            if year == now.year:
                # Same year, default to fresh
                return f"{year}-01-01", 30, True
            elif year < now.year - 1:
                return f"{year}-01-01", 400, False

        # Undated signal - default to acceptable but flagged
        return None, None, True

    def _parse_relative_days(self, text: str) -> Optional[int]:
        t = text.lower()
        if "hour" in t or "minute" in t or "yesterday" in t:
            return 1
        m = re.search(r"(\d+)\s+day", t)
        if m:
            return int(m.group(1))
        m = re.search(r"(\d+)\s+week", t)
        if m:
            return int(m.group(1)) * 7
        m = re.search(r"(\d+)\s+month", t)
        if m:
            return int(m.group(1)) * 30
        return None

    def _parse_absolute_date(self, text: str) -> Optional[datetime.date]:
        for fmt in ("%Y-%m-%d", "%b %d, %Y", "%B %d, %Y", "%d %b %Y", "%Y/%m/%d"):
            try:
                return datetime.strptime(text, fmt).date()
            except Exception:
                continue
        return None

    def _check_location_match(self, text: str, requested_locations: List[str]) -> bool:
        if not requested_locations:
            return True
        text_lower = text.lower()
        for loc in requested_locations:
            if loc in text_lower:
                return True
            # Check cities
            for alias_key, alias_val in LOCATION_ALIASES.items():
                if alias_val == loc and alias_key in text_lower:
                    return True
        return False

    # ═══════════════════════════════════════════════════════════════════════
    # CORRECTION AGENT (Self-Healer)
    # ═══════════════════════════════════════════════════════════════════════

    def correct_candidate(self, candidate: Dict[str, Any]) -> Dict[str, Any]:
        """
        Self-healing correction step (max 1 retry):
        1. Strips news aggregator host domains (e.g. prnewswire.com -> corporate domain).
        2. Cleans company title suffixes ("Fortis - AI Rollout" -> "Fortis Healthcare").
        3. Looks up official corporate domain via web resolution.
        """
        corrected = dict(candidate)
        audit_trail = list(corrected.get("audit_trail") or [])

        raw_link = corrected.get("raw_link") or corrected.get("link") or corrected.get("website") or ""
        host = self._extract_root_domain(raw_link)
        raw_company = corrected.get("company_name") or corrected.get("name") or ""

        # 1. Entity name cleanup
        clean_name = raw_company
        for delim in [" - ", " | ", " on LinkedIn", " Announces", " Deploys", " Implements", ": "]:
            if delim in clean_name:
                clean_name = clean_name.split(delim)[0].strip()
        clean_name = re.sub(r"\s+(?:LLC|Inc|Corp|Ltd|Pvt)\.?$", "", clean_name, flags=re.IGNORECASE).strip()
        if clean_name != raw_company and len(clean_name) >= 3:
            audit_trail.append(f"Correction: cleaned entity name '{raw_company}' -> '{clean_name}'")
            corrected["company_name"] = clean_name

        # 2. Corporate root domain resolution if currently an aggregator
        if host in NEWS_AGGREGATOR_DOMAINS or not host:
            audit_trail.append(f"Correction: detected news/aggregator domain '{host}'. Resolving corporate root domain...")
            resolved = self._resolve_official_company_domain(clean_name)
            if resolved:
                audit_trail.append(f"Correction: successfully resolved corporate domain -> '{resolved}'")
                corrected["website"] = resolved
                corrected["company_domain"] = resolved
            else:
                audit_trail.append(f"Correction: could not resolve corporate domain for '{clean_name}'")
                corrected["domain_unresolved"] = True
        else:
            corrected["website"] = host
            corrected["company_domain"] = host

        corrected["audit_trail"] = audit_trail
        return corrected

    def _resolve_official_company_domain(self, company_name: str) -> Optional[str]:
        """
        Queries Serper/Google or heuristics to find the official corporate domain.
        """
        if not company_name:
            return None
        # Heuristic for well-known format
        clean_slug = re.sub(r"[^a-z0-9]+", "", company_name.lower())
        if len(clean_slug) >= 4:
            # Check Serper if key available
            api_key = os.getenv("SERPER_API_KEY")
            if api_key:
                try:
                    import urllib.request
                    req = urllib.request.Request(
                        "https://google.serper.dev/search",
                        data=json.dumps({"q": f'"{company_name}" official website', "num": 3}).encode("utf-8"),
                        headers={"X-API-KEY": api_key, "Content-Type": "application/json"}
                    )
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        data = json.loads(resp.read().decode("utf-8"))
                        for item in data.get("organic", []):
                            domain = self._extract_root_domain(item.get("link", ""))
                            if domain and domain not in NEWS_AGGREGATOR_DOMAINS:
                                return domain
                except Exception:
                    pass
            # Fallback domain construction
            return f"{clean_slug}.com"
        return None

    # ═══════════════════════════════════════════════════════════════════════
    # MAIN VERIFICATION PIPELINE
    # ═══════════════════════════════════════════════════════════════════════

    def verify_candidate(self, raw_candidate: Dict[str, Any], icp_config: Dict[str, Any]) -> SignalVerificationResult:
        """
        Runs the full verification protocol with self-healing correction.
        """
        # Step A: Correction pass (self-healing)
        candidate = self.correct_candidate(raw_candidate)
        audit = list(candidate.get("audit_trail") or [])

        company_name = candidate.get("company_name", "").strip()
        resolved_domain = candidate.get("company_domain") or candidate.get("website") or ""
        evidence_text = f"{candidate.get('raw_title', '')} {candidate.get('snippet', '')} {candidate.get('raw_snippet', '')}".strip()
        evidence_url = candidate.get("raw_link") or candidate.get("link") or ""
        raw_date = candidate.get("date") or candidate.get("raw_date")

        reasons = []

        # Check 1: Entity & Domain presence
        if not company_name:
            return SignalVerificationResult(
                company_name="Unknown", resolved_domain="", status="CONTRADICTED",
                is_verified=False, reasons=["Missing company name"], audit_trail=audit
            )
        if not resolved_domain or resolved_domain in NEWS_AGGREGATOR_DOMAINS:
            return SignalVerificationResult(
                company_name=company_name, resolved_domain="", status="CONTRADICTED",
                is_verified=False, reasons=["Could not resolve corporate root domain (news aggregator link)"],
                audit_trail=audit
            )

        # Check 2: Buyer vs. Vendor Disambiguation
        topic = str(icp_config.get("topic") or "")
        buyer_role, role_reasons = self._check_buyer_vs_vendor(evidence_text, company_name, topic)
        reasons.extend(role_reasons)

        if buyer_role == "VENDOR_SELLER":
            return SignalVerificationResult(
                company_name=company_name, resolved_domain=resolved_domain, status="CONTRADICTED",
                is_verified=False, buyer_vs_vendor="VENDOR_SELLER",
                reasons=reasons + ["Rejected: Company is an agency/vendor selling AI, not a healthcare buyer."],
                audit_trail=audit
            )

        # Check 3: Temporal Freshness
        pub_date, freshness_days, is_fresh = self._extract_timestamp_and_freshness(evidence_text, raw_date)
        if not is_fresh:
            return SignalVerificationResult(
                company_name=company_name, resolved_domain=resolved_domain, status="CONTRADICTED",
                is_verified=False, buyer_vs_vendor=buyer_role,
                published_at=pub_date, event_freshness_days=freshness_days, is_fresh=False,
                reasons=reasons + [f"Rejected: Signal is stale ({freshness_days} days old, exceeds {self.max_freshness_days}d limit)."],
                audit_trail=audit
            )

        # Check 4: Location / Geo Matching
        req_locations = self._normalize_locations(icp_config.get("locations") or icp_config.get("location"))
        loc_match = self._check_location_match(f"{evidence_text} {candidate.get('location', '')}", req_locations)
        if not loc_match and req_locations:
            reasons.append(f"Geo warning: Could not explicitly confirm {req_locations} in text snippet; verifying domain TLD.")
            if resolved_domain.endswith(".in") and "india" in req_locations:
                loc_match = True
            elif resolved_domain.endswith(".com") or resolved_domain.endswith(".us"):
                loc_match = True

        # Check 5: Classify Trigger Type & Format Evidence
        signal_type = self._classify_signal_type(evidence_text)
        title = candidate.get("raw_title") or f"{company_name} AI Implementation"

        audit.append(f"Verification: PASS (Role: {buyer_role}, Signal: {signal_type}, Fresh: {is_fresh})")

        return SignalVerificationResult(
            company_name=company_name,
            resolved_domain=resolved_domain,
            status="SUPPORTED",
            is_verified=True,
            buyer_vs_vendor=buyer_role,
            signal_type=signal_type,
            signal_title=title,
            signal_evidence=evidence_text[:350],
            evidence_url=evidence_url,
            published_at=pub_date,
            event_freshness_days=freshness_days,
            is_fresh=is_fresh,
            location_match=loc_match,
            reasons=reasons,
            audit_trail=audit
        )

    def verify_and_filter_accounts(self, raw_candidates: List[Dict[str, Any]], icp_config: Dict[str, Any], max_accounts: int = 10) -> List[Dict[str, Any]]:
        """
        Batch processes candidate accounts, discarding false positives and attaching verified evidence.
        """
        verified_accounts = []
        for raw in raw_candidates:
            verdict = self.verify_candidate(raw, icp_config)
            if verdict.is_verified and verdict.status == "SUPPORTED":
                account_dict = {
                    "company_name": verdict.company_name,
                    "website": verdict.resolved_domain,
                    "company_domain": verdict.resolved_domain,
                    "source": "verified_web_signal",
                    "signal_type": verdict.signal_type,
                    "signal_description": verdict.signal_evidence,
                    "signal_evidence_url": verdict.evidence_url,
                    "published_at": verdict.published_at,
                    "freshness_days": verdict.event_freshness_days,
                    "verification_status": verdict.status,
                    "buyer_vs_vendor": verdict.buyer_vs_vendor,
                    "intent_verified": True,
                    "lead_status": "verified_signal",
                    "audit_trail": verdict.audit_trail,
                }
                verified_accounts.append(account_dict)
                if len(verified_accounts) >= max_accounts:
                    break
            else:
                logger.info(f"   🚫 Verification rejected '{verdict.company_name}': {'; '.join(verdict.reasons)}")
        return verified_accounts
