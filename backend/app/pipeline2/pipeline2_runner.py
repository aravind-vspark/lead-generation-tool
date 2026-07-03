"""
Pipeline 2 Simple Runner - Volume Lead Generation
=================================================
Standalone runner with zero external dependencies - Uses Apollo's proven architecture

✅ Apollo API Flow:
1. Search → /mixed_people/api_search 
   - Find people matching titles + locations
   - Returns: person IDs, has_email flags, organization data
   - Cost: FREE (no credits)
   
2. Bulk Match → /people/bulk_match
   - Get actual emails for matched people
   - Payload: {"details": [{"id": "..."}, ...], "reveal_personal_emails": true}
   - Response: {"matches": [...]}
   - Cost: 1 credit per person
   
3. Categorize Results:
   - Leads with emails → Ready for outreach
   - Phantom candidates → Has LinkedIn, can enrich later
   
Key Features:
- Simple payload: Just person_titles[] + person_locations[]
- No complex keywords/industries filtering (causes false negatives)
- Returns both email leads and LinkedIn-only leads
- Proper error handling and fallback logic

Usage:
    python simple_runner.py
"""

import os
import sys
import json
import time
import asyncio
import logging
import requests
from typing import Dict, List
from dotenv import load_dotenv
from pathlib import Path
from urllib.parse import urlparse

# Load environment
load_dotenv()

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(levelname)s: %(message)s'
)
logger = logging.getLogger(__name__)

# Apollo configuration
APOLLO_API_KEY = os.getenv("APOLLO_API_KEY")
SERPER_API_KEY = os.getenv("SERPER_API_KEY")
APOLLO_BASE_URL = "https://api.apollo.io/api/v1"
SERPER_ENDPOINT = "https://google.serper.dev/search"
ENRICH_URL = f"{APOLLO_BASE_URL}/people/bulk_match"
HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json",
    "X-Api-Key": os.getenv("APOLLO_API_KEY")  # MUST be Master Key
}

APOLLO_CACHE_FILE = Path(__file__).parent / "apollo_search_cache.json"
INTENT_CACHE_FILE = Path(__file__).parent / "company_intent_cache.json"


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
        logger.debug(f"Failed to write Apollo search cache: {exc}")


def _load_intent_cache() -> Dict:
    if not INTENT_CACHE_FILE.exists():
        return {}
    try:
        return json.loads(INTENT_CACHE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_intent_cache(cache: Dict):
    try:
        INTENT_CACHE_FILE.write_text(json.dumps(cache, indent=2), encoding="utf-8")
    except Exception as exc:
        logger.debug(f"Failed to write company intent cache: {exc}")


BUYING_SIGNAL_PATTERNS = {
    "evaluation": [
        "looking for", "seeking", "evaluating", "shortlist", "recommend",
        "alternative", "compare", "vendor", "solution"
    ],
    "pain": [
        "manual", "inefficient", "struggling", "pain point", "challenge",
        "bottleneck", "too much time", "hard to scale"
    ],
    "vendor_research": [
        "rfp", "request for proposal", "vendor selection", "implementation partner",
        "procurement", "pilot program"
    ],
    "switching": [
        "switching", "replace", "replacing", "migration", "move away from", "outgrown"
    ],
    "implementation": [
        "implementing", "implementation", "roll out", "deploy", "adoption", "transformation"
    ],
    "hiring_relevant": [
        "hiring", "job", "career", "open role", "position"
    ],
}

VENDOR_OR_NOISE_PATTERNS = [
    "already using", "customer story", "case study", "powered by",
    "email marketing software", "marketing automation software",
    "email automation solution", "connect, automate", "free trial",
    "pricing", "features", "template", "rfp template", "rfx",
    "procurement automation", "top ", "best ", "directory", "guide",
    "how to", "what is", "we help", "our platform", "our solution",
    "agency", "service provider", "platform for", "software for"
]

MARKETPLACE_COMPANIES = {
    "upwork", "fiverr", "freelancer", "peopleperhour", "guru.com",
    "toptal", "contra", "workana"
}


def _clean_domain(domain: str = "") -> str:
    if not domain:
        return ""
    domain = domain.strip()
    if not domain:
        return ""
    parsed = urlparse(domain if domain.startswith(("http://", "https://")) else f"https://{domain}")
    return parsed.netloc.lower().replace("www.", "")


def _company_key(company: Dict) -> str:
    domain = _clean_domain(company.get("domain") or company.get("website") or "")
    if domain:
        return domain
    return (company.get("name") or "").strip().lower()


def _topic_terms_present(text: str, topic: str) -> bool:
    terms = [
        term for term in "".join(ch if ch.isalnum() else " " for ch in topic.lower()).split()
        if len(term) >= 3 and term not in {"the", "and", "for", "with"}
    ]
    if not terms:
        return True
    return any(term in text for term in terms)


def _detect_company_intent_signal(title: str, snippet: str, link: str, topic: str) -> Dict:
    combined = f"{title} {snippet}".lower()
    if not _topic_terms_present(combined, topic):
        return {}

    if any(pattern in combined for pattern in VENDOR_OR_NOISE_PATTERNS):
        return {}

    is_relevant_hiring = (
        any(term in combined for term in BUYING_SIGNAL_PATTERNS["hiring_relevant"])
        and any(term in combined for term in ["marketing automation", "email automation", "automation", "lifecycle", "crm", "klaviyo"])
    )

    for signal_type, patterns in BUYING_SIGNAL_PATTERNS.items():
        if signal_type == "hiring_relevant" and not is_relevant_hiring:
            continue
        if any(pattern in combined for pattern in patterns):
            return {
                "intent_verified": True,
                "intent_score": 0.72 if signal_type in {"evaluation", "vendor_research", "switching"} else 0.62,
                "signal_type": signal_type,
                "signal_description": (snippet or title)[:300],
                "evidence_url": link,
                "intent_source": "serper_company_intent"
            }

    return {}


def verify_company_intent(company: Dict, topic: str, industries: List[str], location: str) -> Dict:
    """
    Verify company-level intent before spending Apollo enrichment credits.
    """
    company_name = (company.get("name") or "").strip()
    domain = _clean_domain(company.get("domain") or "")
    if not company_name:
        return {"intent_verified": False, "rejection_reason": "missing_company_name"}

    if company_name.lower() in MARKETPLACE_COMPANIES:
        return {"intent_verified": False, "rejection_reason": "marketplace_source"}

    if not SERPER_API_KEY:
        return {"intent_verified": False, "rejection_reason": "SERPER_API_KEY_not_configured"}

    cache_key = json.dumps({
        "company": company_name.lower(),
        "domain": domain,
        "topic": topic,
        "industries": industries,
        "location": location,
    }, sort_keys=True)
    cache = _load_intent_cache()
    if cache_key in cache:
        return cache[cache_key]

    domain_filter = f" OR site:{domain}" if domain else ""
    industry_text = " OR ".join(industries) if industries else ""
    queries = [
        f'"{company_name}" "{topic}" ("looking for" OR "evaluating" OR "recommend" OR "alternative" OR "vendor") {location}',
        f'"{company_name}" "{topic}" ("manual" OR "inefficient" OR "struggling" OR "pain point" OR "challenge")',
        f'"{company_name}" "{topic}" ("RFP" OR "request for proposal" OR "vendor selection" OR "implementation partner") -template -software',
        f'"{company_name}" ("marketing automation" OR "email automation" OR "{topic}") ("hiring" OR "director" OR "manager" OR "specialist"){domain_filter}',
    ]
    if industry_text:
        queries.append(f'"{company_name}" ({industry_text}) "{topic}" ("switching" OR "replace" OR "migration" OR "outgrown")')

    headers = {
        "X-API-KEY": SERPER_API_KEY,
        "Content-Type": "application/json",
    }

    result = {"intent_verified": False, "rejection_reason": "no_buying_signal"}
    try:
        for query in queries:
            response = requests.post(
                SERPER_ENDPOINT,
                headers=headers,
                json={"q": query, "num": 5},
                timeout=8,
            )
            if response.status_code != 200:
                result = {
                    "intent_verified": False,
                    "rejection_reason": f"serper_error_{response.status_code}"
                }
                continue

            for item in response.json().get("organic", []):
                detected = _detect_company_intent_signal(
                    item.get("title", ""),
                    item.get("snippet", ""),
                    item.get("link", ""),
                    topic,
                )
                if detected:
                    result = detected
                    break
            if result.get("intent_verified"):
                break
    except requests.RequestException as exc:
        result = {"intent_verified": False, "rejection_reason": f"intent_check_failed: {exc}"}

    cache[cache_key] = result
    _save_intent_cache(cache)
    return result


def filter_people_by_company_intent(
    people: List[Dict],
    topic: str,
    industries: List[str],
    location: str,
) -> tuple[List[Dict], Dict]:
    """
    Dedupe companies, verify intent once per company, and keep only people from
    companies with verified intent.
    """
    companies = {}
    for person in people:
        org = person.get("organization") or {}
        company = {
            "name": org.get("name"),
            "domain": org.get("primary_domain") or org.get("website_url"),
        }
        key = _company_key(company)
        if key and key not in companies:
            companies[key] = company

    intent_by_key = {}
    for key, company in companies.items():
        intent_by_key[key] = verify_company_intent(company, topic, industries, location)

    filtered_people = []
    for person in people:
        org = person.get("organization") or {}
        key = _company_key({
            "name": org.get("name"),
            "domain": org.get("primary_domain") or org.get("website_url"),
        })
        intent = intent_by_key.get(key, {"intent_verified": False})
        if intent.get("intent_verified"):
            person["_intent_verification"] = intent
            filtered_people.append(person)

    stats = {
        "intent_verification_enabled": True,
        "companies_checked": len(companies),
        "companies_with_intent": sum(1 for item in intent_by_key.values() if item.get("intent_verified")),
        "people_before_intent_filter": len(people),
        "people_after_intent_filter": len(filtered_people),
        "intent_rejections": {
            reason: sum(1 for item in intent_by_key.values() if item.get("rejection_reason") == reason)
            for reason in sorted({item.get("rejection_reason") for item in intent_by_key.values() if item.get("rejection_reason")})
        }
    }
    return filtered_people, stats


def bulk_enrich_people(person_ids: List[str]) -> Dict[str, Dict]:
    """
    Unlock emails via Apollo bulk match (SYNC, email-only)
    Apollo limit: Max 10 people per request - batching required
    """

    if not person_ids:
        return {}

    all_enriched = {}
    batch_size = 10
    total_batches = (len(person_ids) + batch_size - 1) // batch_size
    
    logger.info(f"🔓 Apollo bulk match: {len(person_ids)} people in {total_batches} batch(es)")

    for i in range(0, len(person_ids), batch_size):
        batch = person_ids[i:i + batch_size]
        batch_num = (i // batch_size) + 1
        
        payload = {
            "details": [{"id": person_id} for person_id in batch],
            "reveal_personal_emails": True
            # ❌ DO NOT request phone here
        }

        logger.info(f"   Batch {batch_num}/{total_batches}: {len(batch)} people...")

        response = None
        for attempt in range(1, 4):
            try:
                response = requests.post(
                    ENRICH_URL,
                    json=payload,
                    headers=HEADERS,
                    timeout=60
                )
                break
            except requests.RequestException as exc:
                logger.warning(f"   Batch {batch_num} attempt {attempt}/3 failed: {exc}")
                if attempt < 3:
                    time.sleep(2 * attempt)

        if response is None:
            logger.error(f"   Batch {batch_num} failed after 3 attempts - skipping")
            continue

        if response.status_code != 200:
            logger.error(f"   ❌ Batch {batch_num} failed: {response.status_code} - {response.text}")
            # Continue with remaining batches
            continue

        matches = response.json().get("matches", [])
        emails_found = sum(1 for m in matches if m.get("email"))
        logger.info(f"   ✅ Batch {batch_num}: {emails_found}/{len(matches)} emails")
        
        # Add to results
        for person in matches:
            all_enriched[person["id"]] = person
        
        # Small delay between batches
        if batch_num < total_batches:
            time.sleep(0.5)
    
    logger.info(f"✅ Enrichment complete: {len(all_enriched)} people enriched")
    return all_enriched


def search_apollo_icp(
    industries: List[str],
    titles: List[str],
    location: str,
    keywords: List[str] = None,
    per_page: int = 100,
    verify_intent: bool = False
) -> Dict:
    """
    Apollo ICP Search using correct 2-step process
    
    Step 1: Search (/mixed_people/api_search) - Get person IDs, no emails
    Step 2: Bulk Match (/people/bulk_match) - Get emails for matched people
    
    Returns leads with emails + phantom candidates (LinkedIn only)
    """
    
    if not APOLLO_API_KEY:
        return {
            "status": "error",
            "error": "APOLLO_API_KEY not configured"
        }

    if verify_intent and not ", ".join(keywords or []).strip():
        return {
            "status": "failed",
            "error": "Intent verification requires a topic/keyword"
        }

    cache_key = json.dumps({
        "industries": industries,
        "titles": titles,
        "location": location,
        "keywords": keywords,
        "per_page": per_page,
        "verify_intent": verify_intent
    }, sort_keys=True)
    cache = _load_cache()
    if cache_key in cache:
        logger.info("âš¡ Apollo ICP search cache hit")
        return cache[cache_key]
    
    try:
        # Step 1: Search for people matching ICP (no emails yet)
        url = f"{APOLLO_BASE_URL}/mixed_people/api_search"
        
        # Parse location into array
        locations = [loc.strip() for loc in location.split(',')] if location else []
        
        # Simple payload - just titles and locations
        payload = {
            "person_titles": titles,
            "person_locations": locations,
            "per_page": min(per_page, 100),
            "page": 1
        }
        
        logger.info(f"🔍 Apollo search: {titles} in {locations}")
        
        response = requests.post(url, headers=HEADERS, json=payload, timeout=30)
        
        if response.status_code != 200:
            logger.error(f"Apollo search failed: {response.status_code} - {response.text}")
            if response.status_code in {401, 403}:
                return {
                    "status": "auth_error",
                    "error": "Apollo API credentials are missing or invalid. Pipeline 2 needs Apollo for volume lead search."
                }
            return {
                "status": "failed",
                "error": f"Apollo search failed: {response.status_code}"
            }
        
        data = response.json()
        people = data.get("people", [])
        total_entries = data.get("total_entries", 0)
        
        if not people:
            logger.warning(f"No people found. Total in Apollo DB: {total_entries:,}")
            return {
                "status": "not_found",
                "message": "No people found matching criteria",
                "suggestions": [
                    "Try broader locations: 'United States' instead of specific cities",
                    "Use common job titles: 'CEO', 'CTO', 'VP Sales'",
                    "Remove industry filters to get more results"
                ],
                "people": []
            }
        
        logger.info(f"✅ Found {len(people)} people (Total in DB: {total_entries:,})")
        
        intent_stats = {
            "intent_verification_enabled": False,
            "companies_checked": 0,
            "companies_with_intent": 0,
            "people_before_intent_filter": len(people),
            "people_after_intent_filter": len(people),
            "intent_rejections": {}
        }

        if verify_intent:
            topic = ", ".join(keywords or [])
            if not topic:
                return {
                    "status": "failed",
                    "error": "Intent verification requires a topic/keyword"
                }

            logger.info("Intent verification enabled: checking deduped companies before Apollo enrichment")
            people, intent_stats = filter_people_by_company_intent(
                people=people,
                topic=topic,
                industries=industries,
                location=location,
            )
            logger.info(
                f"Intent gate: {intent_stats['people_after_intent_filter']}/"
                f"{intent_stats['people_before_intent_filter']} people kept; "
                f"{intent_stats['companies_with_intent']}/{intent_stats['companies_checked']} companies verified"
            )

            if not people:
                return {
                    "status": "success",
                    "count": 0,
                    "people": [],
                    "phantom_candidates": [],
                    "stats": {
                        "found": intent_stats["people_before_intent_filter"],
                        "with_email": 0,
                        "without_email": intent_stats["people_before_intent_filter"],
                        "phantom_candidates": 0,
                        "email_rate": 0,
                        **intent_stats
                    }
                }

        # Step 2: Enrich people who have email availability
        enrich_ids = [p["id"] for p in people if p.get("has_email")]
        
        logger.info(f"📧 {len(enrich_ids)}/{len(people)} people have email availability")
        
        if not enrich_ids:
            logger.warning("No people with email availability to enrich")
            return {
                "status": "success",
                "count": 0,
                "people": [],
                "phantom_candidates": [],
                "stats": {
                    "found": len(people),
                    "with_email": 0,
                    "without_email": len(people),
                    "phantom_candidates": 0,
                    "email_rate": 0,
                    **intent_stats
                }
            }
        
        logger.info(f"🔄 Step 2: Enriching {len(enrich_ids)} people to get emails...")
        
        # Enrich people (returns dict keyed by person ID)
        enriched_map = bulk_enrich_people(enrich_ids[:per_page])
        
        # Merge search + enrichment data
        results = []
        phantom_candidates = []
        
        for person in people[:per_page]:
            person_id = person.get("id")
            enriched = enriched_map.get(person_id, {})
            
            # Build lead data - prioritize enriched data (has full names)
            first_name = enriched.get("first_name") or person.get("first_name", "")
            last_name = enriched.get("last_name") or person.get("last_name") or person.get("last_name_obfuscated", "")
            full_name = f"{first_name} {last_name}".strip()
            
            lead = {
                "id": person_id,
                "name": full_name,
                "first_name": first_name,
                "last_name": last_name,
                "title": person.get("title") or enriched.get("title"),
                "email": enriched.get("email"),
                "linkedin_url": enriched.get("linkedin_url") or person.get("linkedin_url"),
                "company": {
                    "name": person.get("organization", {}).get("name"),
                    "domain": enriched.get("organization", {}).get("primary_domain"),
                    "industry": person.get("organization", {}).get("industry"),
                    "size": person.get("organization", {}).get("num_employees")
                },
                "location": enriched.get("city"),
                "phone_number": enriched.get("phone_numbers", [{}])[0].get("raw_number") if enriched.get("phone_numbers") else None,
                "email_source": None,
                "intent_verified": bool(person.get("_intent_verification", {}).get("intent_verified")),
                "intent_score": person.get("_intent_verification", {}).get("intent_score", 0),
                "signal_type": person.get("_intent_verification", {}).get("signal_type"),
                "signal_description": person.get("_intent_verification", {}).get("signal_description"),
                "evidence_url": person.get("_intent_verification", {}).get("evidence_url"),
                "intent_source": person.get("_intent_verification", {}).get("intent_source")
            }
            
            # Categorize: email leads vs phantom candidates
            if lead["email"]:
                lead["email_source"] = "apollo"
                results.append(lead)
            elif lead["linkedin_url"]:
                # Has LinkedIn but no email - phantom candidate
                phantom_candidates.append(lead)
        
        # Stats
        emails_found = len(results)
        total_searched = len(people[:per_page])
        email_rate = (emails_found / total_searched * 100) if total_searched > 0 else 0
        
        logger.info(f"📊 Results: {emails_found}/{total_searched} with emails ({email_rate:.1f}%)")
        logger.info(f"👻 Phantom candidates (LinkedIn only): {len(phantom_candidates)}")
        
        final_result = {
            "status": "success",
            "count": len(results),
            "people": results,
            "phantom_candidates": phantom_candidates,
            "stats": {
                "found": total_searched,
                "with_email": emails_found,
                "without_email": total_searched - emails_found,
                "phantom_candidates": len(phantom_candidates),
                "email_rate": email_rate,
                **intent_stats
            }
        }
        cache[cache_key] = final_result
        _save_cache(cache)
        return final_result
        
    except Exception as e:
        logger.error(f"Apollo search failed: {e}")
        return {
            "status": "failed",
            "error": str(e)
        }


def run_pipeline2_simple(
    industries: str,
    titles: str,
    location: str = "United States",
    keywords: str = None,
    num_leads: int = 100,
    verify_intent: bool = False
) -> Dict:
    """
    Run Pipeline 2 - Volume Lead Generation
    
    Args:
        industries: Comma-separated industries (e.g., "Manufacturing, Real Estate")
        titles: Comma-separated titles (e.g., "CEO, VP Sales, Director")
        location: Target location
        keywords: Comma-separated ICP topics/keywords (e.g., "automation, AI, digital")
        num_leads: Number of leads to generate (max 500)
        verify_intent: If true, verify company intent before Apollo email enrichment
        
    Returns:
        Dict with leads and statistics
    """
    
    print("\n" + "="*80)
    print("🔷 PIPELINE 2 - VOLUME LEAD GENERATION")
    print("="*80)
    
    print(f"\n📋 ICP Configuration:")
    print(f"   Industries: {industries}")
    print(f"   Titles: {titles}")
    print(f"   Location: {location}")
    print(f"   Keywords: {keywords or 'None'}")
    print(f"   Target: {num_leads} leads")
    print(f"   Intent Verification: {'Enabled' if verify_intent else 'Disabled'}")
    
    # Parse and clean inputs (remove quotes, extra spaces)
    industry_list = [i.strip().strip("'\"") for i in industries.split(',') if i.strip()]
    title_list = [t.strip().strip("'\"").upper() for t in titles.split(',') if t.strip()]  # Capitalize titles
    keyword_list = [k.strip().strip("'\"") for k in keywords.split(',')] if keywords else None
    location_list = [loc.strip().strip("'\"").title() for loc in location.split(',') if loc.strip()]  # Title case locations
    
    # Check for common location misspellings
    location_corrections = {
        'hyderbad': 'Hyderabad',
        'hydrabad': 'Hyderabad',
        'calfornia': 'California',
        'bangalor': 'Bangalore',
        'bangaluru': 'Bangalore',
        'mumbi': 'Mumbai',
        'mumbai': 'Mumbai',
        'deli': 'Delhi',
        'delhi': 'Delhi',
        'newyork': 'New York',
        'sanfrancisco': 'San Francisco',
        'losangeles': 'Los Angeles',
        'sanjose': 'San Jose'
    }
    
    corrected_locations = []
    has_corrections = False
    for loc in location_list:
        loc_lower = loc.lower().replace(' ', '')
        if loc_lower in location_corrections:
            corrected = location_corrections[loc_lower]
            corrected_locations.append(corrected)
            if not has_corrections:
                print(f"\n⚠️  Location corrections applied:")
            print(f"   '{loc}' → '{corrected}'")
            has_corrections = True
        else:
            corrected_locations.append(loc)
    
    location_list = corrected_locations if has_corrections else location_list
    
    # Combine locations back into comma-separated string (Apollo expects this format)
    location_clean = ", ".join(location_list)
    
    print(f"\n🔍 Cleaned ICP Criteria:")
    print(f"   Industries: {industry_list}")
    print(f"   Titles: {title_list}")
    print(f"   Locations: {location_list}")
    print(f"   Keywords: {keyword_list or 'None'}")
    
    print(f"\n⚡ Searching Apollo database...")
    print(f"   Step 1: Finding people matching ICP (no credits)")
    if verify_intent:
        print(f"   Step 2: Verifying company intent before enrichment (extra search/API cost)")
        print(f"   Step 3: Email enrichment only for verified-intent companies")
    else:
        print(f"   Step 2: Email enrichment in batches of 10 (~{num_leads} credits)")
    print(f"   Expected time: 10-30 seconds\n")
    
    # Run Apollo search
    try:
        result = search_apollo_icp(
            industries=industry_list,
            titles=title_list,
            location=location_clean,  # Use cleaned location
            keywords=keyword_list,
            per_page=num_leads,
            verify_intent=verify_intent
        )
        
        if result.get('status') == 'success':
            people = result.get('people', [])
            phantom_candidates = result.get('phantom_candidates', [])
            stats = result.get('stats', {})
            
            # Display results
            print("="*80)
            print("✅ PIPELINE 2 COMPLETE")
            print("="*80)
            
            print(f"\n📊 Results:")
            print(f"   Total Found: {stats.get('found', 0)}")
            print(f"   ✅ With Email: {stats.get('with_email', 0)} ({stats.get('email_rate', 0):.1f}%)")
            print(f"   👻 Phantom Candidates (LinkedIn only): {stats.get('phantom_candidates', 0)}")
            print(f"   ⚠️  No Contact Info: {stats.get('without_email', 0) - stats.get('phantom_candidates', 0)}")
            
            if stats.get('intent_verification_enabled'):
                print(f"   Intent Companies Checked: {stats.get('companies_checked', 0)}")
                print(f"   Intent Companies Verified: {stats.get('companies_with_intent', 0)}")
                print(f"   People After Intent Gate: {stats.get('people_after_intent_filter', 0)}/{stats.get('people_before_intent_filter', 0)}")

            # Show sample leads
            if people:
                print(f"\n👥 Sample Leads with Emails (first 5):\n")
                for i, lead in enumerate(people[:5], 1):
                    company_name = lead.get('company', {}).get('name', 'N/A')
                    print(f"   {i}. {lead.get('name')}")
                    print(f"      Title: {lead.get('title')}")
                    print(f"      Company: {company_name}")
                    print(f"      Email: {lead.get('email')}")
                    if lead.get('intent_verified'):
                        print(f"      Signal: {lead.get('signal_type')} - {lead.get('signal_description')}")
                    print(f"      LinkedIn: {lead.get('linkedin_url', 'N/A')}")
                    print()
            
            # Show phantom candidates if any
            if phantom_candidates:
                print(f"\n👻 Phantom Candidates (can enrich later via LinkedIn):\n")
                for i, lead in enumerate(phantom_candidates[:3], 1):
                    company_name = lead.get('company', {}).get('name', 'N/A')
                    print(f"   {i}. {lead.get('name')}")
                    print(f"      Title: {lead.get('title')}")
                    print(f"      Company: {company_name}")
                    print(f"      LinkedIn: {lead.get('linkedin_url')}")
                    print()
            
            # Save to file
            output_file = "pipeline2_results.json"
            with open(output_file, 'w') as f:
                json.dump({
                    'leads': people,
                    'phantom_candidates': phantom_candidates,
                    'stats': stats,
                    'source': 'pipeline2',
                    'intent_verification_enabled': verify_intent
                }, f, indent=2)
            
            print(f"💾 Results saved to: {output_file}")
            print("="*80 + "\n")
            
            return {
                'status': 'success',
                'leads': people,
                'phantom_candidates': phantom_candidates,
                'stats': stats
            }
        
        else:
            # Handle not_found vs error
            if result.get('status') == 'not_found':
                print(f"\n⚠️  No leads found matching your criteria")
                print(f"\n💡 Suggestions:")
                for suggestion in result.get('suggestions', []):
                    print(f"   • {suggestion}")
                print(f"\n📋 Search criteria sent to Apollo:")
                print(f"   Industries: {industry_list}")
                print(f"   Titles: {title_list}")
                print(f"   Locations: {location_list}")
                print(f"   Keywords: {keyword_list or 'None'}")
                print(f"\n💡 Try:")
                print(f"   • Remove quotes from inputs")
                print(f"   • Use broader titles: 'CEO' instead of 'Chief Executive Officer'")
                print(f"   • Use city OR state OR country (not all together)")
                print(f"   • Check spelling: Hyderabad, California, Bangalore")
            else:
                error = result.get('error', result.get('message', 'Unknown error'))
                print(f"\n❌ Apollo search failed: {error}")
            
            return {
                'status': result.get('status', 'error'),
                'error': result.get('error') or result.get('message', 'No results'),
                'leads': [],
                'stats': {}
            }
    
    except Exception as e:
        logger.error(f"❌ Pipeline 2 failed: {e}")
        print(f"\n❌ Error: {e}")
        return {
            'status': 'error',
            'error': str(e),
            'leads': [],
            'stats': {}
        }


def interactive_mode():
    """Interactive CLI for Pipeline 2"""
    print("\n" + "="*80)
    print("🔷 PIPELINE 2 - VOLUME LEAD GENERATION (Interactive Mode)")
    print("="*80)
    
    print("\n📋 Enter ICP Criteria:\n")
    
    # Get inputs
    industries = input("Industries (comma-separated, e.g., 'Manufacturing, Real Estate'): ").strip()
    titles = input("Target Titles (comma-separated, e.g., 'CEO, VP Sales, Director'): ").strip()
    keywords = input("ICP Topics/Keywords (optional, e.g., 'automation, AI, digital transformation'): ").strip() or None
    location = input("Location (default: United States): ").strip() or "United States"
    num_leads_str = input("Number of leads (default: 100, max: 500): ").strip() or "100"
    verify_intent_input = input("Verify intent before email enrichment? (y/N): ").strip().lower()
    verify_intent = verify_intent_input in {"y", "yes", "true", "1"}
    
    try:
        num_leads = int(num_leads_str)
        num_leads = min(num_leads, 500)  # Cap at 500
    except:
        num_leads = 100
    
    # Validate inputs
    if not industries or not titles:
        print("\n❌ Error: Industries and Titles are required!")
        return
    
    # Run pipeline
    result = run_pipeline2_simple(
        industries=industries,
        titles=titles,
        location=location,
        keywords=keywords,
        num_leads=num_leads,
        verify_intent=verify_intent
    )
    
    return result


async def run_pipeline2(icp_inputs: Dict) -> Dict:
    """
    Async wrapper for run_pipeline2_simple to match test expectations
    
    Args:
        icp_inputs: Dict with 'domains', 'titles', 'locations', 'topic', 'num_leads'
        
    Returns:
        Dict with 'status', 'leads', 'stats'
    """
    # Convert icp_inputs format to run_pipeline2_simple parameters
    result = run_pipeline2_simple(
        industries=icp_inputs.get('domains', ''),
        titles=icp_inputs.get('titles', ''),
        location=icp_inputs.get('locations', 'United States'),
        keywords=icp_inputs.get('topic'),
        num_leads=icp_inputs.get('num_leads', 100),
        verify_intent=icp_inputs.get('verify_intent', False)
    )
    return result


if __name__ == "__main__":
    # Check if APOLLO_API_KEY is configured
    if not os.getenv('APOLLO_API_KEY'):
        print("\n❌ Error: APOLLO_API_KEY not configured")
        print("\n💡 To fix:")
        print("   1. Open .env file")
        print("   2. Add: APOLLO_API_KEY=your_key_here")
        print("   3. Get your key from: https://app.apollo.io/#/settings/integrations/api\n")
        sys.exit(1)
    
    # Run interactive mode
    interactive_mode()
