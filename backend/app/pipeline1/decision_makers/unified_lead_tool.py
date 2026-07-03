"""
Unified Lead Tool - The 'Gold Standard' for Lead Acquisition
Combines: Web Search (Serper) + LinkedIn Discovery + Email Enrichment (Apollo)

This single tool replaces the 3-agent pipeline:
- linkedin_agent (find LinkedIn URLs)
- decision_maker_finder (enrich with emails)
- email_verification_specialist (flatten data)

Architecture:
1. FRESHNESS: Serper web search for real-time LinkedIn profiles
2. ACCURACY: Apollo People Match for verified emails
3. FALLBACK: Apollo direct search if web search fails
"""

import os
import json
import logging
import requests
from typing import Type, List, Dict, Optional
from datetime import datetime
from pathlib import Path

try:
    from pydantic.v1 import BaseModel, Field
except ImportError:
    from pydantic import BaseModel, Field

from crewai_tools import BaseTool

logger = logging.getLogger(__name__)

API_CACHE_FILE = Path(__file__).parent / "api_cache.json"


def _load_api_cache() -> Dict:
    if not API_CACHE_FILE.exists():
        return {}
    try:
        return json.loads(API_CACHE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_api_cache(cache: Dict):
    try:
        API_CACHE_FILE.write_text(json.dumps(cache, indent=2), encoding="utf-8")
    except Exception as exc:
        logger.debug(f"Failed to write API cache: {exc}")


def _cache_get(namespace: str, key: str):
    return _load_api_cache().get(namespace, {}).get(key)


def _cache_set(namespace: str, key: str, value):
    cache = _load_api_cache()
    cache.setdefault(namespace, {})[key] = value
    _save_api_cache(cache)


def validate_email_domain(email: str, company_domain: str) -> bool:
    """
    Validate that email domain matches company domain.
    Prevents false positives from random people.
    
    Args:
        email: Email address to validate
        company_domain: Company website domain
        
    Returns:
        True if email domain matches company domain
    """
    if not email or not company_domain:
        return False
    
    # Extract domain from email
    try:
        email_domain = email.split('@')[1].lower()
    except IndexError:
        return False
    
    # Clean company domain
    clean_domain = company_domain.replace('https://', '').replace('http://', '').replace('www.', '').split('/')[0].lower()
    
    # Direct match
    if email_domain == clean_domain:
        return True
    
    # Check if email domain is subdomain of company domain
    if email_domain.endswith('.' + clean_domain):
        return True
    
    # Check if company domain is subdomain of email domain (e.g., email@company.com vs www.company.com)
    if clean_domain.endswith('.' + email_domain):
        return True
    
    # Extract base domain (e.g., company.com from mail.company.com)
    email_base = '.'.join(email_domain.split('.')[-2:]) if len(email_domain.split('.')) > 1 else email_domain
    company_base = '.'.join(clean_domain.split('.')[-2:]) if len(clean_domain.split('.')) > 1 else clean_domain
    
    if email_base == company_base:
        return True
    
    logger.debug(f"❌ Email domain mismatch: {email_domain} != {clean_domain}")
    return False


class LeadRequest(BaseModel):
    """Input schema for the Unified Headhunter Tool"""
    company_name: str = Field(..., description="Name of the target company")
    company_domain: str = Field(default="", description="Website domain of the company (e.g., 'openai.com')")
    titles: str = Field(..., description="Comma-separated target titles (e.g., 'CEO, CTO, VP')")
    max_results_per_title: int = Field(default=2, description="Max results to fetch per title from web search")
    max_leads: int = Field(default=5, description="Maximum total leads to return")


class UnifiedHeadhunterTool(BaseTool):
    """
    The 'Gold Standard' tool for finding decision makers with verified emails.
    
    Process:
    1. FRESHNESS: Search live web (Serper) for decision makers at the company
    2. VERIFICATION: Extract LinkedIn URLs from search results
    3. ACCURACY: Use Apollo People Match to get verified emails
    4. FALLBACK: If web search fails, query Apollo database directly
    
    Returns: Complete, flattened list of ready-to-contact leads
    """
    
    name: str = "Unified Decision Maker & Email Finder"
    description: str = (
        "Find decision makers at a company with verified emails. "
        "Input: company_name, company_domain (optional), titles (comma-separated). "
        "Returns: JSON array of leads with name, title, email, linkedin_url, company."
    )
    args_schema: Type[BaseModel] = LeadRequest
    
    # API Configuration
    serper_api_key: Optional[str] = None
    apollo_api_key: Optional[str] = None
    apollo_auth_failed: bool = False
    
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.serper_api_key = os.getenv('SERPER_API_KEY')
        self.apollo_api_key = os.getenv('APOLLO_API_KEY')
        self.apollo_auth_failed = False
    
    def _run(
        self, 
        company_name: str, 
        company_domain: str = "",
        website: str = "",  # Alias for company_domain
        titles: str = None,
        location: str = "",
        max_results_per_title: int = 2,
        max_leads: int = 5
    ) -> str:
        """
        Execute the unified lead acquisition process.
        
        Args:
            company_name: Name of the target company
            company_domain: Website domain (optional)
            website: Alias for company_domain (optional)
            titles: Comma-separated target titles (REQUIRED)
            location: Geographic location filter (optional)
            max_results_per_title: Max web search results per title (default: 2)
            max_leads: Maximum total leads to return (default: 5)
        """
        # Support both parameter names
        if not company_domain and website:
            company_domain = website
        
        # CRITICAL: Never use LinkedIn URLs as company domains
        # They cause email domain validation to fail and Apollo searches to return nothing
        if company_domain and 'linkedin.com' in company_domain.lower():
            logger.info(f"   ℹ️ Clearing LinkedIn URL from domain field for {company_name}")
            company_domain = ''
        
        if not titles:
            return json.dumps({
                "status": "error",
                "error": "titles parameter is required (e.g., 'CEO, CTO, VP')",
                "decision_makers": []
            })
        
        leads_found = []
        target_titles = [t.strip() for t in titles.split(',')]
        seen_emails = set()
        tried_apollo_direct = False
        
        print(f"\n🕵️ Headhunting: {company_name}")
        print(f"   Domain: {company_domain or 'Not provided'}")
        print(f"   Target titles: {', '.join(target_titles[:3])}...")
        
        # Skip if company name is too generic (likely to match wrong people)
        # But still try Apollo direct search as fallback
        if len(company_name) < 3:
            print(f"   ⚠️ Company name '{company_name}' too short - skipping")
            return json.dumps({
                "status": "no_results",
                "decision_makers": [],
                "total_found": 0,
                "error": f"Company name '{company_name}' too short (min 3 chars)"
            }, indent=2)
        
        # For short names (3-5 chars), skip web search and go straight to Apollo
        if len(company_name) <= 5:
            print(f"   ℹ️ Short company name '{company_name}' - using Apollo direct search")
            db_leads = self._apollo_direct_search(company_name, company_domain, target_titles, max_leads, location)
            for lead in db_leads:
                email = lead.get('email')
                if email and email not in seen_emails:
                    seen_emails.add(email)
                    leads_found.append(lead)
            
            if leads_found:
                print(f"\n   ✅ Total leads found: {len(leads_found)}")
                return json.dumps({
                    "status": "success",
                    "decision_makers": leads_found,
                    "total_found": len(leads_found),
                    "source": "apollo_direct"
                }, indent=2)
            elif self.apollo_auth_failed:
                return json.dumps({
                    "status": "auth_error",
                    "decision_makers": [],
                    "total_found": 0,
                    "error": "Apollo API credentials are missing or invalid. Pipeline 1 needs Apollo to verify decision-maker emails."
                }, indent=2)
            else:
                return json.dumps({
                    "status": "no_results",
                    "decision_makers": [],
                    "total_found": 0,
                    "error": f"No decision makers found for {company_name}"
                }, indent=2)
        
        # ═══════════════════════════════════════════════════════════════════
        clean_domain = company_domain.replace('https://', '').replace('http://', '').replace('www.', '').split('/')[0] if company_domain else ''
        if clean_domain and 'linkedin.com' not in clean_domain:
            tried_apollo_direct = True
            print(f"   [1/3] Clean domain available - trying Apollo database first")
            db_leads = self._apollo_direct_search(company_name, clean_domain, target_titles, max_leads, location)
            for lead in db_leads:
                email = lead.get('email')
                if email and email not in seen_emails:
                    seen_emails.add(email)
                    leads_found.append(lead)

            if leads_found:
                print(f"\n   âœ… Total leads found: {len(leads_found)}")
                return json.dumps({
                    "status": "success",
                    "decision_makers": leads_found,
                    "total_found": len(leads_found),
                    "source": "apollo_direct"
                }, indent=2)

        # STEP 1: FRESHNESS - Live Web Search for LinkedIn Profiles
        # ═══════════════════════════════════════════════════════════════════
        print(f"\n   [1/3] Searching live web for decision makers...")
        
        for title in target_titles:
            if len(leads_found) >= max_leads:
                break
            
            # Smart query targeting LinkedIn profiles - REQUIRE both title AND company
            if company_domain:
                # If we have domain, use it for more precise matching
                domain_name = company_domain.replace('http://', '').replace('https://', '').replace('www.', '').split('/')[0].split('.')[0]
                if location:
                    query = f'"{title}" ("{company_name}" OR "{domain_name}") "{location}" site:linkedin.com/in/'
                else:
                    query = f'"{title}" ("{company_name}" OR "{domain_name}") site:linkedin.com/in/'
            elif location:
                query = f'"{title}" "{company_name}" "{location}" site:linkedin.com/in/'
            else:
                # IMPORTANT: Require both title AND company in same result
                query = f'"{title}" "{company_name}" site:linkedin.com/in/'
            
            web_results = self._serper_search(query, num_results=max_results_per_title + 3)
            
            for result in web_results.get('organic', [])[:max_results_per_title]:
                link = result.get('link', '')
                
                if 'linkedin.com/in/' not in link:
                    continue
                
                # Extract name from title (format: "Name - Title | Company")
                raw_title = result.get('title', '')
                name = self._extract_name_from_title(raw_title)
                
                if not name:
                    continue
                
                # CRITICAL: Verify company name appears in the LinkedIn title
                # This prevents matching people who just mention the keyword
                if company_name.lower() not in raw_title.lower():
                    logger.debug(f"      ⚠️ Skipped: {name} - company name not in LinkedIn title")
                    continue
                
                linkedin_url = link
                
                # ═══════════════════════════════════════════════════════════
                # STEP 2: ACCURACY - Apollo People Match for Email
                # ═══════════════════════════════════════════════════════════
                apollo_result = self._apollo_people_match(linkedin_url, company_domain)
                
                if apollo_result:
                    email = apollo_result.get('email')
                    if email and email not in seen_emails:
                        seen_emails.add(email)
                        leads_found.append({
                            "name": apollo_result.get('name') or name,
                            "title": apollo_result.get('title') or title,
                            "company_name": company_name,
                            "company_domain": company_domain,
                            "email": email,
                            "phone": apollo_result.get('phone'),
                            "linkedin_url": linkedin_url,
                            "location": apollo_result.get('location', ''),
                            "source": "apollo_verified",
                            "verified": True
                        })
                        print(f"      ✅ Found: {name} ({title}) - {email}")
                        
                        if len(leads_found) >= max_leads:
                            break
                else:
                    logger.debug(f"      ⚠️ Skipped: {name} ({title}) - No verified email from Apollo")
        
        # ═══════════════════════════════════════════════════════════════════
        # STEP 3: FALLBACK - Apollo Database Search
        # ═══════════════════════════════════════════════════════════════════
        if not leads_found and not tried_apollo_direct:
            print(f"\n   [2/3] Web search yielded no emails. Trying Apollo database...")
            
            db_leads = self._apollo_direct_search(company_name, company_domain, target_titles, max_leads, location)
            
            for lead in db_leads:
                email = lead.get('email')
                if email and email not in seen_emails:
                    seen_emails.add(email)
                    leads_found.append(lead)
                    print(f"      ✅ Found (DB): {lead.get('name')} - {email}")
        
        # ═══════════════════════════════════════════════════════════════════
        # STEP 4: FINAL OUTPUT
        # ═══════════════════════════════════════════════════════════════════
        if leads_found:
            print(f"\n   ✅ Total leads found: {len(leads_found)}")
            return json.dumps({
                "status": "success",
                "decision_makers": leads_found,
                "total_found": len(leads_found),
                "source": leads_found[0].get("source", "unified_headhunter") if leads_found else "none"
            }, indent=2)
        elif self.apollo_auth_failed:
            return json.dumps({
                "status": "auth_error",
                "decision_makers": [],
                "total_found": 0,
                "error": "Apollo API credentials are missing or invalid. Pipeline 1 needs Apollo to verify decision-maker emails."
            }, indent=2)
        else:
            print(f"\n   ⚠️ No leads found for {company_name}")
            return json.dumps({
                "status": "no_results",
                "decision_makers": [],
                "total_found": 0,
                "error": f"No decision makers found for {company_name}"
            }, indent=2)
    
    def _serper_search(self, query: str, num_results: int = 5) -> Dict:
        """Execute Google search via Serper API"""
        if not self.serper_api_key:
            logger.warning("SERPER_API_KEY not configured")
            return {}
        
        # If we already know Serper is down, don't waste time calling it
        if getattr(self, '_serper_is_down', False):
            return {}

        cache_key = json.dumps({"q": query, "num": num_results}, sort_keys=True)
        cached = _cache_get("serper_search", cache_key)
        if cached is not None:
            logger.debug(f"Serper cache hit: {query[:80]}")
            return cached
        
        try:
            url = "https://google.serper.dev/search"
            payload = {"q": query, "num": num_results}
            headers = {
                'X-API-KEY': self.serper_api_key,
                'Content-Type': 'application/json'
            }
            
            response = requests.post(url, headers=headers, json=payload, timeout=10)
            
            # Detect credit exhaustion and stop calling Serper
            if response.status_code == 400:
                try:
                    err_msg = response.json().get('message', '').lower()
                except Exception:
                    err_msg = ''
                if 'credit' in err_msg or 'quota' in err_msg:
                    logger.warning("⚠️ Serper API out of credits — skipping web search, using Apollo directly")
                    self._serper_is_down = True
                    return {}
            
            response.raise_for_status()
            data = response.json()
            _cache_set("serper_search", cache_key, data)
            return data
        except Exception as e:
            logger.debug(f"Serper search error: {e}")
            return {}
    
    def _extract_name_from_title(self, raw_title: str) -> str:
        """Extract person name from LinkedIn title format"""
        if not raw_title:
            return ""
        
        # LinkedIn titles are usually: "Name - Title | Company" or "Name | LinkedIn"
        # Split by common delimiters
        for delimiter in [' - ', ' | ', ' – ', ' — ']:
            if delimiter in raw_title:
                name = raw_title.split(delimiter)[0].strip()
                # Validate: should be 2-4 words, start with capital
                if 1 <= len(name.split()) <= 5 and name[0].isupper():
                    return name
        
        # Fallback: take first few words if they look like a name
        words = raw_title.split()[:3]
        if len(words) >= 2:
            candidate = ' '.join(words)
            if candidate[0].isupper():
                return candidate
        
        return ""
    
    def _apollo_people_match(self, linkedin_url: str, company_domain: str = "") -> Optional[Dict]:
        """
        Use Apollo People Match API to get email from LinkedIn URL.
        This is the most accurate method as LinkedIn URL is a unique identifier.
        
        Returns:
            Dict with email and metadata, or None if not found
        """
        if not self.apollo_api_key:
            logger.warning("⚠️ APOLLO_API_KEY not configured - cannot enrich emails")
            self.apollo_auth_failed = True
            return None

        cache_key = json.dumps({"linkedin_url": linkedin_url, "company_domain": company_domain}, sort_keys=True)
        cached = _cache_get("apollo_people_match", cache_key)
        if cached is not None:
            logger.debug(f"Apollo people-match cache hit: {linkedin_url[:60]}")
            data = cached.get("data")
            if isinstance(data, dict):
                data.setdefault("linkedin_url", linkedin_url)
            return data
        
        try:
            url = "https://api.apollo.io/api/v1/people/match"
            headers = {
                "Content-Type": "application/json",
                "Cache-Control": "no-cache",
                "X-Api-Key": self.apollo_api_key
            }
            payload = {
                "linkedin_url": linkedin_url,
                "reveal_personal_emails": False
            }
            
            response = requests.post(url, headers=headers, json=payload, timeout=15)
            if response.status_code == 400 and payload.get("person_locations"):
                logger.debug("Apollo location filter rejected; retrying direct search without person_locations")
                payload.pop("person_locations", None)
                response = requests.post(url, headers=headers, json=payload, timeout=15)
            
            if response.status_code == 200:
                data = response.json()
                person = data.get('person', {})
                email = person.get('email')
                
                if not email:
                    logger.debug(f"   ⚠️ Apollo: No email found for {linkedin_url[:50]}")
                    _cache_set("apollo_people_match", cache_key, {"data": None})
                    return None
                
                # Validate email domain matches company (skip if no real domain available)
                if company_domain and not validate_email_domain(email, company_domain):
                    logger.warning(f"   ⚠️ Apollo: Email domain mismatch - {email} vs {company_domain} (keeping lead, Apollo match is trusted)")
                
                logger.info(f"   ✅ Apollo: Found verified email - {email}")
                result = {
                    'name': person.get('name'),
                    'email': email,
                    'phone': person.get('sanitized_phone'),
                    'title': person.get('title'),
                    'linkedin_url': linkedin_url,
                    'location': person.get('city') or person.get('state') or person.get('country') or person.get('location', ''),
                    'verified': True,
                    'source': 'apollo_people_match'
                }
                _cache_set("apollo_people_match", cache_key, {"data": result})
                return result
            elif response.status_code == 429:
                logger.error("❌ Apollo rate limit hit - consider upgrading plan")
                return None
            elif response.status_code == 403:
                self.apollo_auth_failed = True
                logger.error("Apollo API access forbidden - check APOLLO_API_KEY permissions")
                return None
            elif response.status_code == 401:
                self.apollo_auth_failed = True
                logger.error("❌ Apollo API key invalid - check APOLLO_API_KEY")
                return None
            else:
                logger.warning(f"   ⚠️ Apollo People Match failed: HTTP {response.status_code}")
                return None
                
        except Exception as e:
            logger.error(f"   ❌ Apollo error: {e}")
            return None
    
    def _apollo_direct_search(
        self,
        company_name: str,
        company_domain: str,
        titles: List[str],
        max_leads: int = 5,
        location: str = ""
    ) -> List[Dict]:
        """
        Fallback: Search Apollo database directly for decision makers.
        Used when web search fails to find LinkedIn profiles.
        
        Args:
            company_name: Name of the target company
            company_domain: Website domain
            titles: List of target titles
            max_leads: Maximum leads to return
        """
        if not self.apollo_api_key:
            self.apollo_auth_failed = True
            return []
        
        leads = []
        cache_key = json.dumps({
            "company_name": company_name.lower(),
            "company_domain": company_domain.lower() if company_domain else "",
            "titles": [title.lower() for title in titles],
            "max_leads": max_leads,
            "location": location.lower() if location else ""
        }, sort_keys=True)
        cached = _cache_get("apollo_direct_search", cache_key)
        if cached is not None:
            logger.debug(f"Apollo direct-search cache hit: {company_name}")
            return cached
        
        try:
            url = "https://api.apollo.io/api/v1/mixed_people/search"
            headers = {
                "Content-Type": "application/json",
                "Cache-Control": "no-cache",
                "X-Api-Key": self.apollo_api_key
            }
            
            # Build search payload
            payload = {
                "per_page": max_leads,
                "person_titles": titles,
            }
            location_filters = [
                part.strip()
                for part in location.replace("|", ",").replace(";", ",").split(",")
                if part.strip()
            ]
            if location_filters:
                payload["person_locations"] = location_filters
            
            # Prefer domain over name for accuracy
            # IMPORTANT: Only use domain if it's a real company domain, not a LinkedIn URL
            clean_domain = company_domain.replace('https://', '').replace('http://', '').replace('www.', '').split('/')[0] if company_domain else ''
            if clean_domain and 'linkedin.com' not in clean_domain:
                payload["organization_domains"] = [clean_domain]
            else:
                payload["organization_name"] = company_name
            
            response = requests.post(url, headers=headers, json=payload, timeout=15)
            
            if response.status_code == 200:
                data = response.json()
                people = data.get('people', [])
                
                for person in people[:max_leads]:
                    email = person.get('email')
                    if email:
                        # Validate email domain matches company (warn but don't reject for Apollo direct results)
                        clean_domain = company_domain.replace('https://', '').replace('http://', '').replace('www.', '').split('/')[0] if company_domain else ''
                        if clean_domain and 'linkedin.com' not in clean_domain and not validate_email_domain(email, clean_domain):
                            logger.warning(f"      ⚠️ Email domain mismatch (keeping): {email} vs {clean_domain}")
                        
                        leads.append({
                            "name": person.get('name', ''),
                            "title": person.get('title', ''),
                            "company_name": company_name,
                            "company_domain": company_domain,
                            "email": email,
                            "linkedin_url": person.get('linkedin_url', ''),
                            "location": person.get('city') or person.get('state') or person.get('country') or person.get('location', ''),
                            "source": "apollo_direct",
                            "verified": True
                        })
            elif response.status_code in {401, 403}:
                self.apollo_auth_failed = True
                logger.error("Apollo API credentials invalid or unauthorized - check APOLLO_API_KEY")
                return []
            else:
                logger.debug(f"Apollo search failed: {response.status_code}")
                
        except Exception as e:
            logger.debug(f"Apollo direct search error: {e}")
        
        _cache_set("apollo_direct_search", cache_key, leads)
        return leads


class BatchLeadEnrichmentTool(BaseTool):
    """
    Batch version of the Unified Headhunter Tool.
    Takes a JSON array of companies and returns enriched leads for ALL of them.
    """
    
    name: str = "Batch Lead Enrichment"
    description: str = (
        "Enrich multiple companies at once. "
        "Input: JSON string of companies (each with company_name, website). "
        "Input: titles (comma-separated target titles - REQUIRED). "
        "Input: max_leads_per_company (optional, default 3). "
        "Returns: JSON array of all leads found across all companies."
    )
    
    def _run(
        self, 
        companies_json: str, 
        titles: str = None,
        location: str = "",
        max_leads_per_company: int = 3
    ) -> str:
        """
        Process multiple companies in batch.
        
        Args:
            companies_json: JSON array of companies with company_name and website
            titles: Comma-separated target titles (REQUIRED)
            location: Geographic location filter
            max_leads_per_company: Max leads per company (default: 3)
        """
        if not titles:
            return json.dumps({"error": "titles parameter is required (e.g., 'CEO, CTO, VP')"})
        try:
            companies = json.loads(companies_json)
        except json.JSONDecodeError:
            return json.dumps({"error": "Invalid JSON input"})
        
        if not isinstance(companies, list):
            companies = [companies]
        
        all_leads = []
        headhunter = UnifiedHeadhunterTool()
        
        print(f"\n🎯 Batch enriching {len(companies)} companies...")
        
        for i, company in enumerate(companies, 1):
            company_name = company.get('company_name', '')
            company_domain = company.get('website', '').replace('https://', '').replace('http://', '').replace('www.', '')
            
            if not company_name:
                continue
            
            print(f"\n[{i}/{len(companies)}] Processing: {company_name}")
            
            # Use the unified tool for each company
            result = headhunter._run(
                company_name=company_name,
                company_domain=company_domain,
                titles=titles,
                location=location,
                max_leads=max_leads_per_company
            )
            
            try:
                leads = json.loads(result)
                all_leads.extend(leads)
            except:
                continue
        
        print(f"\n✅ Batch complete. Total leads: {len(all_leads)}")
        
        return json.dumps(all_leads, indent=2)
