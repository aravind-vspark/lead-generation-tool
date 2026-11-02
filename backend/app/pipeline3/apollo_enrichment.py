"""
Apollo Enrichment for Pipeline 3
Gated enrichment using Apollo People Match API
Only enriches high-intent qualified leads to save credits
"""

import os
import requests
import logging
import json
import re
from typing import Any, Dict, List, Optional
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    def load_dotenv(*args, **kwargs):
        return False
from pathlib import Path

load_dotenv()

logger = logging.getLogger(__name__)

APOLLO_API_KEY = os.getenv("APOLLO_API_KEY")
APOLLO_CACHE_FILE = Path(__file__).parent / "apollo_enrichment_cache.json"


def _first_present(*values):
    for value in values:
        if value is None:
            continue
        if isinstance(value, str):
            value = value.strip()
        if value:
            return value
    return None


def _full_name(person: Dict) -> Optional[str]:
    first = person.get("first_name") or ""
    last = person.get("last_name") or ""
    joined = f"{first} {last}".strip()
    return _first_present(person.get("name"), joined)


def _location(person: Dict) -> Optional[str]:
    parts = [person.get("city"), person.get("state"), person.get("country")]
    location = ", ".join(str(part).strip() for part in parts if part)
    return _first_present(person.get("location"), location)


def _phone(person: Dict) -> Optional[str]:
    phone_numbers = person.get("phone_numbers") or []
    if phone_numbers:
        first = phone_numbers[0] or {}
        return _first_present(first.get("sanitized_number"), first.get("raw_number"))
    return _first_present(person.get("sanitized_phone"), person.get("phone"))


def _split_csv(value: Any) -> List[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return [part.strip() for part in str(value or "").split(",") if part.strip()]


def _dedupe(values: List[str], limit: int = 30) -> List[str]:
    seen = set()
    output = []
    for value in values:
        text = re.sub(r"\s+", " ", str(value or "").strip())
        key = text.lower()
        if text and key not in seen:
            seen.add(key)
            output.append(text)
        if len(output) >= limit:
            break
    return output


def _icp_keyword_terms(icp_inputs: Dict[str, Any]) -> List[str]:
    text = " ".join(
        str(value or "")
        for value in [
            icp_inputs.get("topic"),
            icp_inputs.get("domains"),
            icp_inputs.get("industries"),
        ]
    ).lower()
    phrase_catalog = [
        "field service",
        "field service scheduling",
        "dispatch optimization",
        "facilities management",
        "facility management",
        "hvac",
        "predictive maintenance",
        "email marketing",
        "sales prospecting",
        "revenue operations",
        "marketing automation",
        "customer support",
        "lead generation",
    ]
    terms = [phrase for phrase in phrase_catalog if phrase in text]
    terms.extend(_split_csv(icp_inputs.get("domains") or icp_inputs.get("industries")))

    stop = {
        "with", "from", "that", "this", "into", "your", "their", "and",
        "for", "the", "service", "services", "management", "automation",
        "optimization", "solution", "solutions", "platform", "software",
    }
    for token in re.findall(r"[a-z0-9]+", text):
        if len(token) >= 4 and token not in stop:
            terms.append(token)
    return _dedupe(terms, limit=20)


def _clean_domain(domain: str) -> str:
    domain = str(domain or "").strip().lower()
    for prefix in ("https://", "http://", "www."):
        if domain.startswith(prefix):
            domain = domain[len(prefix):]
    return domain.split("/", 1)[0].strip()


def _valid_email(value: Any) -> bool:
    email = str(value or "").strip()
    return bool(email and "@" in email and "email_not_unlocked" not in email.lower())


def _has_useful_profile_data(result: Dict[str, Any]) -> bool:
    if result.get("status") != "success":
        return False
    return bool(
        result.get("email")
        or result.get("company")
        or result.get("company_domain")
        or result.get("title")
        or result.get("linkedin_url")
    )


def _linkedin_slug(url: Any) -> str:
    match = re.search(r"linkedin\.com/in/([^/?#]+)", str(url or ""), flags=re.IGNORECASE)
    if not match:
        return ""
    return re.sub(r"[-_]+", " ", match.group(1)).strip()


def _text_tokens(value: Any) -> set:
    blocked = {"the", "and", "for", "with", "from", "this", "that", "ltd", "llc", "inc", "corp"}
    return {
        token
        for token in re.findall(r"[a-z0-9]+", str(value or "").lower())
        if len(token) >= 3 and token not in blocked
    }


def _load_cache() -> Dict:
    if not APOLLO_CACHE_FILE.exists():
        return {}
    try:
        return json.loads(APOLLO_CACHE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_cache(cache: Dict):
    try:
        APOLLO_CACHE_FILE.write_text(json.dumps(cache, indent=2), encoding="utf-8")
    except Exception as exc:
        logger.debug(f"Failed to write Apollo enrichment cache: {exc}")


class ApolloEnricher:
    """
    Apollo enrichment with credit gating
    Only enrich leads that passed intent scoring
    """
    
    BASE_URL = "https://api.apollo.io/api/v1"
    
    def __init__(self):
        self.api_key = APOLLO_API_KEY
        
        if not self.api_key:
            logger.warning("⚠️ APOLLO_API_KEY not configured")
    
    def _headers(self) -> Dict[str, str]:
        return {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-Api-Key": self.api_key or "",
        }

    def _normalize_person(self, person: Dict, fallback_domain: str = "") -> Dict:
        org = person.get("organization", {}) or {}
        company_domain = _first_present(
            org.get("primary_domain"),
            org.get("domain"),
            org.get("website_url"),
            fallback_domain,
        )
        company_domain = _clean_domain(company_domain)

        return {
            "id": person.get("id"),
            "name": _full_name(person),
            "first_name": person.get("first_name"),
            "last_name": person.get("last_name"),
            "title": _first_present(person.get("title"), person.get("headline")),
            "linkedin_url": person.get("linkedin_url"),
            "email": person.get("email") if _valid_email(person.get("email")) else None,
            "email_status": person.get("email_status"),
            "email_confidence": person.get("email_confidence"),
            "has_email": bool(person.get("has_email")),
            "phone": _phone(person),
            "location": _location(person),
            "city": person.get("city"),
            "state": person.get("state"),
            "country": person.get("country"),
            "seniority": person.get("seniority"),
            "department": person.get("department"),
            "company": org.get("name"),
            "company_domain": company_domain,
            "company_size": org.get("estimated_num_employees") or org.get("num_employees"),
            "industry": org.get("industry"),
            "organization_id": org.get("id"),
            "confidence": "high" if _valid_email(person.get("email")) else "medium",
        }

    def _bulk_match_by_ids(self, people: List[Dict]) -> Dict[str, Dict]:
        ids = [person.get("id") for person in people if person.get("id") and person.get("has_email")]
        if not ids:
            return {}

        payload = {
            "details": [{"id": person_id} for person_id in ids[:10]],
            "reveal_personal_emails": False,
            "reveal_phone_number": False,
        }
        try:
            response = requests.post(
                f"{self.BASE_URL}/people/bulk_match",
                headers=self._headers(),
                json=payload,
                timeout=45,
            )
            if response.status_code != 200:
                logger.warning("Apollo bulk match failed: %s", response.status_code)
                return {}
            matches = response.json().get("matches") or []
            return {person.get("id"): person for person in matches if person.get("id")}
        except Exception as exc:
            logger.warning("Apollo bulk match error: %s", exc)
            return {}

    def _relaxed_title_variants(self, titles: List[str]) -> List[str]:
        title_text = " ".join(titles or []).lower()
        fallback = [
            "CEO",
            "Founder",
            "Co-Founder",
            "Owner",
            "President",
            "COO",
            "VP Operations",
            "Operations Director",
            "Director of Operations",
            "General Manager",
            "VP Business Development",
            "Director Business Development",
        ]
        if any(term in title_text for term in ["field", "dispatch", "facility", "facilities", "hvac", "service"]):
            fallback.extend([
                "Field Service Director",
                "Field Service Manager",
                "Service Operations Director",
                "Service Manager",
                "Dispatch Manager",
                "Facilities Manager",
                "Facilities Director",
            ])
        if any(term in title_text for term in ["sales", "revenue", "sdr", "business development"]):
            fallback.extend([
                "CRO",
                "VP Sales",
                "Head of Sales",
                "Director Revenue Operations",
                "Revenue Operations Manager",
                "Head of Sales Development",
            ])
        if any(term in title_text for term in ["marketing", "growth", "email", "demand"]):
            fallback.extend([
                "CMO",
                "VP Marketing",
                "Head of Marketing",
                "Growth Manager",
                "Demand Generation Manager",
                "Marketing Operations Manager",
            ])
        return _dedupe(list(titles or []) + fallback, limit=35)

    def search_alternate_contacts(
        self,
        company_domain: str,
        titles: List[str],
        locations: List[str] = None,
        limit: int = 2,
    ) -> Dict:
        """
        Find close buyer personas at the same company when the exact intent
        person has no email. Search first, then reveal only a capped set.
        """
        domain = _clean_domain(company_domain)
        titles = [title for title in (titles or []) if title]
        locations = locations or []
        limit = max(0, min(int(limit or 0), 5))

        if not domain or not titles or limit <= 0:
            return {"status": "skipped", "people": [], "error": "Missing domain, titles, or limit"}
        if not self.api_key:
            return {"status": "error", "people": [], "error": "APOLLO_API_KEY not configured"}

        relaxed_titles = self._relaxed_title_variants(titles)
        cache_key = "alternate::" + json.dumps(
            {"v": 2, "domain": domain, "titles": titles[:20], "relaxed_titles": relaxed_titles[:20], "locations": locations[:10], "limit": limit},
            sort_keys=True,
        )
        cache = _load_cache()
        if cache_key in cache:
            logger.info("Apollo alternate contact cache hit: %s", domain)
            return cache[cache_key]

        base_payload = {
            "q_organization_domains": [domain],
            "per_page": min(max(limit * 5, 10), 30),
            "page": 1,
        }
        attempts = [
            ("primary_titles_location", {**base_payload, "person_titles": titles[:20], "person_locations": locations[:10]}),
            ("primary_titles_no_location", {**base_payload, "person_titles": titles[:20]}),
            ("relaxed_titles_location", {**base_payload, "person_titles": relaxed_titles[:25], "person_locations": locations[:10]}),
            ("relaxed_titles_no_location", {**base_payload, "person_titles": relaxed_titles[:25]}),
        ]

        try:
            normalized = []
            searched = 0
            errors = []
            seen_people = set()

            for attempt_name, payload in attempts:
                if not payload.get("person_titles"):
                    continue
                status, people, error = self._people_search(payload)
                if status != "success":
                    errors.append(f"{attempt_name}: {error}")
                    continue
                searched += len(people)
                enriched_by_id = self._bulk_match_by_ids(people[: min(len(people), limit * 4)])
                for person in people:
                    person_key = person.get("id") or person.get("linkedin_url") or _full_name(person)
                    if not person_key or person_key in seen_people:
                        continue
                    seen_people.add(person_key)
                    merged = {**person, **(enriched_by_id.get(person.get("id")) or {})}
                    normalized_person = self._normalize_person(merged, fallback_domain=domain)
                    if not normalized_person.get("name") or not normalized_person.get("company"):
                        continue
                    normalized_person["apollo_alternate_attempt"] = attempt_name
                    normalized.append(normalized_person)
                    if len(normalized) >= limit:
                        break
                if len(normalized) >= limit:
                    break

            result = {
                "status": "success" if normalized else "no_results",
                "people": normalized,
                "searched": searched,
                "attempts": [name for name, _ in attempts],
                "emails_found": sum(1 for person in normalized if person.get("email")),
                "error": "; ".join(errors[:3]) if errors and not normalized else None,
            }
            cache[cache_key] = result
            _save_cache(cache)
            return result
        except requests.exceptions.Timeout:
            return {"status": "error", "people": [], "error": "Apollo alternate search timeout"}
        except Exception as exc:
            logger.warning("Apollo alternate search failed: %s", exc)
            return {"status": "error", "people": [], "error": str(exc)}

    def search_icp_contacts(
        self,
        icp_inputs: Dict[str, Any],
        titles: List[str],
        limit: int = 10,
        source_context: str = "",
    ) -> Dict:
        """
        Rescue path for degraded LinkedIn collection. It finds ICP-matching
        buyer personas in Apollo and labels them upstream as review-only
        Pipeline 3 fallback contacts instead of pretending direct social intent.
        """
        titles = [title for title in (titles or []) if title]
        relaxed_titles = self._relaxed_title_variants(titles)
        locations = _split_csv(icp_inputs.get("locations") or icp_inputs.get("location"))
        keywords = _icp_keyword_terms(icp_inputs)
        limit = max(0, min(int(limit or 0), 25))

        if not titles or limit <= 0:
            return {"status": "skipped", "people": [], "error": "Missing titles or limit"}
        if not self.api_key:
            return {"status": "error", "people": [], "error": "APOLLO_API_KEY not configured"}

        cache_key = "icp_rescue::" + json.dumps(
            {
                "v": 3,
                "topic": icp_inputs.get("topic"),
                "domains": icp_inputs.get("domains") or icp_inputs.get("industries"),
                "locations": locations,
                "titles": titles[:20],
                "relaxed_titles": relaxed_titles[:20],
                "limit": limit,
            },
            sort_keys=True,
        )
        cache = _load_cache()
        if cache_key in cache:
            logger.info("Apollo ICP rescue cache hit")
            return cache[cache_key]

        base_payload = {
            "per_page": min(max(limit * 5, 20), 100),
            "page": 1,
        }

        attempts = []
        if titles:
            title_payload = {**base_payload, "person_titles": titles[:20]}
            if locations:
                attempts.append(("primary_titles_location", {**title_payload, "person_locations": locations[:10]}))
            attempts.append(("primary_titles_no_location", title_payload))

        if relaxed_titles:
            relaxed_payload = {**base_payload, "person_titles": relaxed_titles[:25]}
            if locations:
                attempts.append(("relaxed_titles_location", {**relaxed_payload, "person_locations": locations[:10]}))
            attempts.append(("relaxed_titles_no_location", relaxed_payload))

        topic = str(icp_inputs.get("topic") or "").strip()
        if topic and titles:
            attempts.append(("topic_keywords_primary_titles", {**base_payload, "person_titles": titles[:20], "q_keywords": topic[:180]}))
        if topic and relaxed_titles:
            attempts.append(("topic_keywords_relaxed_titles", {**base_payload, "person_titles": relaxed_titles[:25], "q_keywords": topic[:180]}))
        for keyword in keywords[:8]:
            if relaxed_titles:
                attempts.append((f"keyword_{keyword[:24]}", {**base_payload, "person_titles": relaxed_titles[:25], "q_keywords": keyword[:160]}))
            if keywords:
                attempts.append((f"org_keyword_{keyword[:24]}", {**base_payload, "person_titles": relaxed_titles[:25] or titles[:20], "q_organization_keyword_tags": [keyword]}))

        seen = set()
        people: List[Dict[str, Any]] = []
        errors = []

        for attempt_name, payload in attempts:
            status, raw_people, error = self._people_search(payload)
            if status != "success":
                errors.append(f"{attempt_name}: {error}")
                continue

            enriched_by_id = self._bulk_match_by_ids(raw_people[: min(len(raw_people), limit * 3)])
            for person in raw_people:
                person_id = person.get("id") or person.get("linkedin_url") or _full_name(person)
                if not person_id or person_id in seen:
                    continue
                seen.add(person_id)

                merged = {**person, **(enriched_by_id.get(person.get("id")) or {})}
                normalized = self._normalize_person(merged)
                if not normalized.get("name") or not normalized.get("company"):
                    continue
                if not (normalized.get("email") or normalized.get("linkedin_url")):
                    continue
                normalized["apollo_rescue_attempt"] = attempt_name
                normalized["source_context"] = source_context
                people.append(normalized)
                if len(people) >= limit:
                    break

            if len(people) >= limit:
                break

        result = {
            "status": "success" if people else "no_results",
            "people": people[:limit],
            "searched_attempts": len(attempts),
            "emails_found": sum(1 for person in people if person.get("email")),
            "error": "; ".join(errors[:3]) if errors and not people else None,
        }
        cache[cache_key] = result
        _save_cache(cache)
        return result

    def _people_search(self, payload: Dict[str, Any]) -> tuple:
        try:
            response = requests.post(
                f"{self.BASE_URL}/mixed_people/api_search",
                headers=self._headers(),
                json=payload,
                timeout=30,
            )
            if response.status_code in {400, 422}:
                retry_payload = dict(payload)
                changed = False
                if retry_payload.pop("person_locations", None) is not None:
                    changed = True
                if retry_payload.pop("q_organization_keyword_tags", None) is not None:
                    changed = True
                if changed:
                    response = requests.post(
                        f"{self.BASE_URL}/mixed_people/api_search",
                        headers=self._headers(),
                        json=retry_payload,
                        timeout=30,
                    )
            if response.status_code != 200:
                return "error", [], f"Apollo returned {response.status_code}"
            return "success", response.json().get("people") or [], None
        except requests.exceptions.Timeout:
            return "error", [], "Apollo search timeout"
        except Exception as exc:
            logger.warning("Apollo people search failed: %s", exc)
            return "error", [], str(exc)

    def search_person_fallback(self, lead: Dict[str, Any], icp_inputs: Dict[str, Any] = None) -> Dict:
        """
        Fallback for LinkedIn profile match misses. This keeps the first retries
        tied to the same person by using name/slug plus company or domain.
        Account-level decision-maker fallback is handled by search_alternate_contacts.
        """
        icp_inputs = icp_inputs or {}
        name = _first_present(lead.get("name"), lead.get("author_name"))
        linkedin_url = lead.get("linkedin_url")
        slug = _linkedin_slug(linkedin_url)
        company = _first_present(lead.get("company"), lead.get("company_name"))
        domain = _clean_domain(lead.get("company_domain"))
        locations = _split_csv(icp_inputs.get("locations") or icp_inputs.get("location"))

        if not (name or slug) or not (company or domain):
            return {"status": "skipped", "error": "Missing person and company context"}
        if not self.api_key:
            return {"status": "error", "error": "APOLLO_API_KEY not configured"}

        cache_key = "person_fallback::" + json.dumps(
            {
                "v": 2,
                "name": name,
                "slug": slug,
                "company": company,
                "domain": domain,
                "locations": locations[:5],
            },
            sort_keys=True,
        )
        cache = _load_cache()
        if cache_key in cache:
            logger.info("Apollo person fallback cache hit: %s", name or slug)
            return cache[cache_key]

        attempts = []
        base = {"per_page": 10, "page": 1}
        if domain and name:
            attempts.append(("name_domain_location", {**base, "q_organization_domains": [domain], "q_keywords": name, "person_locations": locations[:5]}))
            attempts.append(("name_domain", {**base, "q_organization_domains": [domain], "q_keywords": name}))
        if domain and slug:
            attempts.append(("slug_domain_location", {**base, "q_organization_domains": [domain], "q_keywords": slug, "person_locations": locations[:5]}))
            attempts.append(("slug_domain", {**base, "q_organization_domains": [domain], "q_keywords": slug}))
        if company and name:
            attempts.append(("name_company_location", {**base, "q_organization_keyword_tags": [company], "q_keywords": name, "person_locations": locations[:5]}))
            attempts.append(("name_company", {**base, "q_organization_keyword_tags": [company], "q_keywords": name}))
        if company and slug:
            attempts.append(("slug_company", {**base, "q_organization_keyword_tags": [company], "q_keywords": slug}))

        best_person = None
        best_score = -1
        errors = []
        searched = 0

        for attempt_name, payload in attempts:
            payload = {key: value for key, value in payload.items() if value not in (None, "", [])}
            status, people, error = self._people_search(payload)
            if status != "success":
                errors.append(f"{attempt_name}: {error}")
                continue
            searched += len(people)
            enriched_by_id = self._bulk_match_by_ids(people[:5])
            for person in people:
                merged = {**person, **(enriched_by_id.get(person.get("id")) or {})}
                normalized = self._normalize_person(merged, fallback_domain=domain)
                score = self._score_person_fallback_candidate(normalized, lead, slug)
                if score > best_score:
                    best_score = score
                    best_person = normalized
                    best_person["apollo_person_fallback_attempt"] = attempt_name
            if best_score >= 7:
                break

        if best_person and best_score >= 4:
            result = {
                "status": "success",
                **best_person,
                "confidence": "high" if best_person.get("email") else "medium",
                "searched": searched,
                "fallback_score": best_score,
            }
        else:
            result = {
                "status": "no_results",
                "searched": searched,
                "error": "; ".join(errors[:3]) if errors else "No name/company fallback match",
            }
        cache[cache_key] = result
        _save_cache(cache)
        return result

    def _score_person_fallback_candidate(self, person: Dict[str, Any], lead: Dict[str, Any], slug: str = "") -> int:
        score = 0
        source_name = _first_present(lead.get("name"), slug)
        if _text_tokens(source_name) and _text_tokens(source_name).intersection(_text_tokens(person.get("name"))):
            score += 3
        if lead.get("company_domain") and _clean_domain(lead.get("company_domain")) == _clean_domain(person.get("company_domain")):
            score += 3
        if lead.get("company") and _text_tokens(lead.get("company")).intersection(_text_tokens(person.get("company"))):
            score += 2
        if slug and _text_tokens(slug).intersection(_text_tokens(person.get("linkedin_url"))):
            score += 1
        if person.get("email"):
            score += 1
        if person.get("title"):
            score += 1
        return score

    def enrich_profile(self, lead: Dict[str, Any], icp_inputs: Dict[str, Any] = None) -> Dict:
        """
        Production profile enrichment:
        1. Apollo people/match by LinkedIn URL.
        2. If URL is invalid or match is sparse, retry name/company and slug/company.
        3. Return the best same-person enrichment; account fallback runs separately.
        """
        linkedin_url = lead.get("linkedin_url")
        result = self.enrich(linkedin_url) if linkedin_url else {"status": "skipped", "error": "No LinkedIn URL provided"}
        if _has_useful_profile_data(result):
            return result

        fallback = self.search_person_fallback(lead, icp_inputs=icp_inputs or {})
        if _has_useful_profile_data(fallback):
            fallback["profile_match_status"] = result.get("status")
            fallback["profile_match_error"] = result.get("error")
            return fallback
        return result if result.get("status") != "success" else fallback

    def enrich(self, linkedin_url: str) -> Dict:
        """
        Enrich a LinkedIn profile URL to get email and company data
        
        Args:
            linkedin_url: LinkedIn profile URL
            
        Returns:
            Dict with email, phone, company_size, industry, confidence
        """
        if not linkedin_url:
            logger.warning("No LinkedIn URL provided")
            return {
                "status": "error",
                "error": "No LinkedIn URL provided"
            }
        
        if not self.api_key:
            logger.error("Apollo API key not configured")
            return {
                "status": "error",
                "error": "APOLLO_API_KEY not configured"
            }
        
        headers = {
            "Content-Type": "application/json",
            "X-Api-Key": self.api_key
        }
        
        # Clean LinkedIn URL for Apollo — must be canonical format
        clean_url = self._clean_linkedin_url(linkedin_url)

        cache = _load_cache()
        if clean_url in cache:
            logger.info(f"âš¡ Apollo enrichment cache hit: {clean_url[:60]}...")
            return cache[clean_url]
        
        payload = {
            "linkedin_url": clean_url
        }
        
        try:
            logger.info(f"🔍 Enriching: {linkedin_url[:60]}...")
            
            response = requests.post(
                f"{self.BASE_URL}/people/match",
                headers=headers,
                json=payload,
                timeout=20
            )
            
            if response.status_code == 200:
                data = response.json()
                person = data.get("person", {})
                org = person.get("organization", {}) or {}
                
                result = {
                    "status": "success",
                    "name": _full_name(person),
                    "first_name": person.get("first_name"),
                    "last_name": person.get("last_name"),
                    "title": _first_present(person.get("title"), person.get("headline")),
                    "linkedin_url": _first_present(person.get("linkedin_url"), clean_url),
                    "email": person.get("email"),
                    "email_status": person.get("email_status"),
                    "email_confidence": person.get("email_confidence"),
                    "phone": _phone(person),
                    "location": _location(person),
                    "city": person.get("city"),
                    "state": person.get("state"),
                    "country": person.get("country"),
                    "seniority": person.get("seniority"),
                    "department": person.get("department"),
                    "company": org.get("name"),
                    "company_domain": _first_present(
                        org.get("primary_domain"),
                        org.get("domain"),
                        org.get("website_url"),
                    ),
                    "company_size": org.get("estimated_num_employees"),
                    "industry": org.get("industry"),
                    "organization_id": org.get("id"),
                    "confidence": "high" if person.get("email") else "medium"
                }
                
                if result["email"]:
                    logger.info(f"   ✅ Email found: {result['email']}")
                else:
                    logger.info("   ⚠️ No email found")
                
                cache[clean_url] = result
                _save_cache(cache)
                return result
            
            elif response.status_code == 401:
                logger.error("Invalid Apollo API key")
                return {
                    "status": "error",
                    "error": "Invalid Apollo API key"
                }
            
            elif response.status_code == 422:
                logger.warning(f"Invalid LinkedIn URL format: {linkedin_url}")
                return {
                    "status": "error",
                    "error": "Invalid LinkedIn URL"
                }
            
            else:
                logger.error(f"Apollo API error: {response.status_code} - {response.text}")
                return {
                    "status": "error",
                    "error": f"Apollo API returned {response.status_code}"
                }
        
        except requests.exceptions.Timeout:
            logger.error("Apollo API timeout")
            return {
                "status": "error",
                "error": "Apollo API timeout"
            }
        
        except Exception as e:
            logger.error(f"Apollo enrichment failed: {e}")
            return {
                "status": "error",
                "error": str(e)
            }
    
    def enrich_batch(self, linkedin_urls: list) -> Dict:
        """
        Enrich multiple LinkedIn URLs
        
        Args:
            linkedin_urls: List of LinkedIn profile URLs
            
        Returns:
            Dict with enriched leads and statistics
        """
        results = []
        stats = {
            "total": len(linkedin_urls),
            "success": 0,
            "emails_found": 0,
            "failed": 0
        }
        
        for url in linkedin_urls:
            result = self.enrich(url)
            
            if result.get("status") == "success":
                stats["success"] += 1
                if result.get("email"):
                    stats["emails_found"] += 1
            else:
                stats["failed"] += 1
            
            results.append({
                "linkedin_url": url,
                "enrichment": result
            })
        
        return {
            "results": results,
            "stats": stats
        }


    @staticmethod
    def _clean_linkedin_url(url: str) -> str:
        """
        Normalize LinkedIn URL to canonical format for Apollo.
        LinkedIn collectors may return URLs with country prefixes, query params, etc.
        Apollo needs: https://www.linkedin.com/in/username
        """
        if not url:
            return url
        
        import re
        
        # Remove query parameters and fragments
        url = url.split('?')[0].split('#')[0].rstrip('/')
        
        # Handle country-specific LinkedIn URLs (e.g., https://th.linkedin.com/in/...)
        match = re.search(r'linkedin\.com/(in/[^/?#]+)', url)
        if match:
            return f"https://www.linkedin.com/{match.group(1)}"
        
        # If it's already a proper linkedin.com/in/ URL, normalize it
        if 'linkedin.com/in/' in url:
            return url
        
        return url


# Test
if __name__ == "__main__":
    enricher = ApolloEnricher()
    
    # Test with a sample LinkedIn URL
    test_url = "https://www.linkedin.com/in/williamhgates"
    
    result = enricher.enrich(test_url)
    
    print("\n📧 Apollo Enrichment Test:")
    print(f"   Status: {result.get('status')}")
    if result.get('email'):
        print(f"   Email: {result['email']}")
        print(f"   Phone: {result.get('phone', 'N/A')}")
        print(f"   Company Size: {result.get('company_size', 'N/A')}")
        print(f"   Industry: {result.get('industry', 'N/A')}")
    else:
        print(f"   Error: {result.get('error', 'No email found')}")