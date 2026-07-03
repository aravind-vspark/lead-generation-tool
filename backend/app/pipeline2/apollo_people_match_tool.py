"""
Apollo People Match Tool
For Pipeline 3: Enrich LinkedIn profile URLs to get verified work emails

Uses Apollo Professional's /people/match endpoint which accepts:
- LinkedIn URL → Returns full profile with verified email
- Name + Company → Returns matching profiles

This is the key enrichment step for Pipeline 3 intent-based leads.
"""

import os
import json
import logging
import requests
from typing import List, Dict, Optional
from crewai_tools import BaseTool

try:
    from pydantic.v1 import BaseModel, Field
except ImportError:
    from pydantic import BaseModel, Field

from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

# Apollo Configuration
APOLLO_API_KEY = os.getenv("APOLLO_API_KEY")
APOLLO_BASE_URL = "https://api.apollo.io/api/v1"


class LinkedInProfileEnrichSchema(BaseModel):
    """Schema for LinkedIn profile enrichment"""
    linkedin_url: str = Field(..., description="LinkedIn profile URL to enrich")
    include_company: bool = Field(default=True, description="Include company firmographic data")


class BatchEnrichSchema(BaseModel):
    """Schema for batch enrichment"""
    linkedin_urls: List[str] = Field(..., description="List of LinkedIn URLs to enrich")
    include_company: bool = Field(default=True, description="Include company data")


class ApolloPeopleMatchTool(BaseTool):
    """
    Enriches LinkedIn profile URLs using Apollo's /people/match endpoint.
    
    Returns:
    - Verified work email
    - Full name and title
    - Company information
    - Seniority level
    - Direct phone (if available)
    
    Requires Apollo Professional plan ($79/month) for LinkedIn URL matching.
    """
    
    name: str = "Apollo People Match (LinkedIn Enrichment)"
    description: str = (
        "Enrich LinkedIn profile URLs to get verified work emails and contact data. "
        "Uses Apollo Professional's /people/match endpoint. "
        "Perfect for enriching Pipeline 3 intent leads from LinkedIn posts."
    )
    args_schema: type[LinkedInProfileEnrichSchema] = LinkedInProfileEnrichSchema
    
    def _run(self, linkedin_url: str, include_company: bool = True) -> str:
        """
        Enrich a single LinkedIn profile URL
        
        Args:
            linkedin_url: LinkedIn profile URL (e.g., https://linkedin.com/in/username)
            include_company: Whether to fetch company data
            
        Returns:
            JSON with enriched profile data
        """
        
        if not APOLLO_API_KEY:
            return json.dumps({
                "status": "error",
                "error": "APOLLO_API_KEY not configured",
                "person": None
            })
        
        try:
            # Apollo People Match endpoint (Outbound Professional)
            # Use query params as specified: ?reveal_personal_emails=false&reveal_phone_number=false
            url = f"{APOLLO_BASE_URL}/people/match?reveal_personal_emails=false&reveal_phone_number=false"
            
            headers = {
                "Content-Type": "application/json",
                "Cache-Control": "no-cache",
                "X-Api-Key": APOLLO_API_KEY
            }
            
            # Clean LinkedIn URL
            clean_url = self._normalize_linkedin_url(linkedin_url)
            
            payload = {
                "linkedin_url": clean_url
            }
            
            logger.info(f"🔍 Apollo enriching: {clean_url}")
            
            response = requests.post(url, headers=headers, json=payload, timeout=30)
            
            if response.status_code == 200:
                data = response.json()
                person = data.get("person")
                
                if not person:
                    logger.warning(f"No match found for: {linkedin_url}")
                    return json.dumps({
                        "status": "not_found",
                        "linkedin_url": linkedin_url,
                        "person": None
                    })
                
                # Extract and structure the data
                enriched = self._extract_person_data(person)
                
                # Get company data if requested
                if include_company and person.get("organization"):
                    enriched["company"] = self._extract_company_data(person.get("organization", {}))
                
                # Track cost
                self._track_cost()
                
                logger.info(f"✅ Enriched: {enriched.get('name')} - {enriched.get('email', 'no email')}")
                
                return json.dumps({
                    "status": "success",
                    "linkedin_url": linkedin_url,
                    "person": enriched
                })
                
            elif response.status_code == 403:
                logger.error("Apollo Professional plan required for /people/match")
                return json.dumps({
                    "status": "error",
                    "error": "Apollo Professional plan required. Upgrade at apollo.io",
                    "person": None
                })
                
            elif response.status_code == 429:
                logger.error("Apollo rate limit exceeded")
                return json.dumps({
                    "status": "rate_limited",
                    "error": "Apollo rate limit exceeded. Try again later.",
                    "person": None
                })
                
            else:
                logger.error(f"Apollo API error: {response.status_code} - {response.text}")
                return json.dumps({
                    "status": "error",
                    "error": f"Apollo API error: {response.status_code}",
                    "person": None
                })
                
        except Exception as e:
            logger.error(f"Apollo enrichment failed: {e}")
            return json.dumps({
                "status": "error",
                "error": str(e),
                "person": None
            })
    
    def enrich_batch(self, linkedin_urls: List[str], include_company: bool = True) -> List[Dict]:
        """
        Enrich multiple LinkedIn URLs (batch processing)
        
        Args:
            linkedin_urls: List of LinkedIn profile URLs
            include_company: Include company data
            
        Returns:
            List of enriched profiles
        """
        results = []
        
        for url in linkedin_urls:
            result_json = self._run(url, include_company)
            result = json.loads(result_json)
            results.append(result)
            
            # Small delay to avoid rate limits
            import time
            time.sleep(0.5)
        
        return results
    
    def _normalize_linkedin_url(self, url: str) -> str:
        """Normalize LinkedIn URL format"""
        url = url.strip()
        
        # Handle various formats
        if not url.startswith("http"):
            url = f"https://{url}"
        
        # Ensure www. prefix for consistency
        if "linkedin.com/in/" in url and "www.linkedin.com" not in url:
            url = url.replace("linkedin.com", "www.linkedin.com")
        
        # Remove trailing slashes and query params
        url = url.split("?")[0].rstrip("/")
        
        return url
    
    def _extract_person_data(self, person: Dict) -> Dict:
        """Extract relevant person fields"""
        return {
            "id": person.get("id"),
            "name": person.get("name"),
            "first_name": person.get("first_name"),
            "last_name": person.get("last_name"),
            "title": person.get("title"),
            "email": person.get("email"),
            "email_status": person.get("email_status"),  # verified, likely, etc.
            "phone": person.get("sanitized_phone"),
            "linkedin_url": person.get("linkedin_url"),
            "photo_url": person.get("photo_url"),
            "seniority": person.get("seniority"),
            "departments": person.get("departments", []),
            "functions": person.get("functions", []),
            "city": person.get("city"),
            "state": person.get("state"),
            "country": person.get("country"),
            "employment_history": [
                {
                    "title": emp.get("title"),
                    "company": emp.get("organization_name"),
                    "start_date": emp.get("start_date"),
                    "end_date": emp.get("end_date"),
                    "is_current": emp.get("current", False)
                }
                for emp in person.get("employment_history", [])[:3]  # Last 3 jobs
            ]
        }
    
    def _extract_company_data(self, org: Dict) -> Dict:
        """Extract relevant company fields"""
        return {
            "id": org.get("id"),
            "name": org.get("name"),
            "domain": org.get("primary_domain") or org.get("website_url"),
            "industry": org.get("industry"),
            "employee_count": org.get("estimated_num_employees"),
            "annual_revenue": org.get("annual_revenue"),
            "founded_year": org.get("founded_year"),
            "location": {
                "city": org.get("primary_city"),
                "state": org.get("primary_state"),
                "country": org.get("primary_country")
            },
            "linkedin_url": org.get("linkedin_url"),
            "description": org.get("short_description"),
            "keywords": org.get("keywords", [])[:10],
            "technologies": [
                tech.get("name") for tech in org.get("technologies", [])[:10]
            ]
        }
    
    def _track_cost(self):
        """Track API cost"""
        try:
            from config import cost_tracker
            cost_tracker.add_cost(
                cost=0.01,  # Estimated cost per enrichment
                service="Apollo People Match",
                api_calls=1
            )
        except Exception:
            pass


class ApolloCompanyEnrichTool(BaseTool):
    """
    Enrich company by domain using Apollo's /organizations/enrich endpoint.
    Works with Basic plan and above.
    """
    
    name: str = "Apollo Company Enrichment"
    description: str = "Enrich company data by domain. Returns firmographics, tech stack, and more."
    
    def _run(self, domain: str) -> str:
        """Enrich company by domain"""
        
        if not APOLLO_API_KEY:
            return json.dumps({
                "status": "error",
                "error": "APOLLO_API_KEY not configured"
            })
        
        try:
            url = f"{APOLLO_BASE_URL}/organizations/enrich"
            
            headers = {
                "Content-Type": "application/json",
                "Cache-Control": "no-cache",
                "X-Api-Key": APOLLO_API_KEY
            }
            
            payload = {"domain": domain}
            
            logger.info(f"🏢 Apollo enriching company: {domain}")
            
            response = requests.post(url, headers=headers, json=payload, timeout=30)
            
            if response.status_code == 200:
                data = response.json()
                org = data.get("organization")
                
                if not org:
                    return json.dumps({
                        "status": "not_found",
                        "domain": domain
                    })
                
                company = {
                    "name": org.get("name"),
                    "domain": org.get("primary_domain"),
                    "industry": org.get("industry"),
                    "employee_count": org.get("estimated_num_employees"),
                    "annual_revenue": org.get("annual_revenue"),
                    "annual_revenue_printed": org.get("annual_revenue_printed"),
                    "founded_year": org.get("founded_year"),
                    "location": {
                        "city": org.get("primary_city"),
                        "state": org.get("primary_state"),
                        "country": org.get("primary_country"),
                        "address": org.get("primary_address")
                    },
                    "linkedin_url": org.get("linkedin_url"),
                    "twitter_url": org.get("twitter_url"),
                    "facebook_url": org.get("facebook_url"),
                    "description": org.get("short_description"),
                    "long_description": org.get("long_description"),
                    "keywords": org.get("keywords", []),
                    "technologies": [
                        tech.get("name") for tech in org.get("technologies", [])
                    ],
                    "funding": {
                        "total_funding": org.get("total_funding"),
                        "total_funding_printed": org.get("total_funding_printed"),
                        "latest_funding_round_type": org.get("latest_funding_round_type"),
                        "latest_funding_round_date": org.get("latest_funding_round_date")
                    }
                }
                
                # Track cost
                try:
                    from config import cost_tracker
                    cost_tracker.add_cost(
                        cost=0.01,
                        service="Apollo Company Enrich",
                        api_calls=1
                    )
                except:
                    pass
                
                logger.info(f"✅ Enriched company: {company.get('name')}")
                
                return json.dumps({
                    "status": "success",
                    "company": company
                })
            else:
                return json.dumps({
                    "status": "error",
                    "error": f"Apollo API error: {response.status_code}"
                })
                
        except Exception as e:
            return json.dumps({
                "status": "error",
                "error": str(e)
            })


# Global instances for easy import
apollo_people_match = ApolloPeopleMatchTool()
apollo_company_enrich = ApolloCompanyEnrichTool()


class ApolloEmailRevealSchema(BaseModel):
    """Schema for Apollo Email Reveal tool"""
    first_name: str = Field(..., description="Person's first name (e.g., 'John')")
    last_name: str = Field(..., description="Person's last name (e.g., 'Smith')")
    domain: str = Field(..., description="Company domain without https/www (e.g., 'mosscompany.com')")


class ApolloEmailRevealTool(BaseTool):
    """
    Use Apollo /people/match to reveal verified emails by name + company domain.
    This is the CORRECT way to get emails - unlike /mixed_people/search which returns 
    email_not_unlocked.
    
    This tool accepts: first_name, last_name, domain (company website domain)
    It returns: verified email address
    """
    
    name: str = "Apollo Email Reveal (Name + Domain)"
    description: str = (
        "Reveal verified work email for a person by their name and company domain. "
        "Use this when you have a person's name and their company website. "
        "Input: first_name, last_name, domain (e.g., 'mosscompany.com'). "
        "Returns verified email address. Costs 1 Apollo credit."
    )
    args_schema: type[ApolloEmailRevealSchema] = ApolloEmailRevealSchema
    
    def _run(self, first_name: str, last_name: str, domain: str) -> str:
        """
        Reveal email using Apollo /people/match with name + domain
        
        Args:
            first_name: Person's first name
            last_name: Person's last name  
            domain: Company domain (e.g., 'mosscompany.com')
            
        Returns:
            JSON with email and person data
        """
        
        if not APOLLO_API_KEY:
            return json.dumps({
                "status": "error",
                "error": "APOLLO_API_KEY not configured",
                "email": None
            })
        
        try:
            # Apollo People Match endpoint - works with name + domain
            url = f"{APOLLO_BASE_URL}/people/match"
            
            headers = {
                "Content-Type": "application/json",
                "Cache-Control": "no-cache",
                "X-Api-Key": APOLLO_API_KEY
            }
            
            # Clean domain
            clean_domain = domain.replace("https://", "").replace("http://", "").replace("www.", "").split("/")[0]
            
            payload = {
                "first_name": first_name,
                "last_name": last_name,
                "organization_domain": clean_domain,
                "reveal_personal_emails": False,
                "reveal_phone_number": False
            }
            
            logger.info(f"🔍 Apollo revealing email for: {first_name} {last_name} at {clean_domain}")
            
            response = requests.post(url, headers=headers, json=payload, timeout=30)
            
            if response.status_code == 200:
                data = response.json()
                person = data.get("person")
                
                if not person:
                    logger.warning(f"No match found for: {first_name} {last_name} at {clean_domain}")
                    return json.dumps({
                        "status": "not_found",
                        "name": f"{first_name} {last_name}",
                        "domain": clean_domain,
                        "email": None
                    })
                
                email = person.get("email")
                email_status = person.get("email_status")
                
                # Check if email is actually revealed (not placeholder)
                if email and "@" in email and "email_not_unlocked" not in email:
                    logger.info(f"✅ Email found: {email} (status: {email_status})")
                    return json.dumps({
                        "status": "success",
                        "name": person.get("name"),
                        "email": email,
                        "email_status": email_status,
                        "title": person.get("title"),
                        "linkedin_url": person.get("linkedin_url"),
                        "company": person.get("organization", {}).get("name")
                    })
                else:
                    logger.warning(f"Email not revealed for: {first_name} {last_name}")
                    return json.dumps({
                        "status": "email_not_available",
                        "name": person.get("name"),
                        "email": None,
                        "title": person.get("title")
                    })
                    
            elif response.status_code == 429:
                return json.dumps({
                    "status": "rate_limited",
                    "error": "Apollo rate limit exceeded",
                    "email": None
                })
            else:
                logger.error(f"Apollo API error: {response.status_code} - {response.text}")
                return json.dumps({
                    "status": "error",
                    "error": f"Apollo API error: {response.status_code}",
                    "email": None
                })
                
        except Exception as e:
            logger.error(f"Apollo email reveal failed: {e}")
            return json.dumps({
                "status": "error",
                "error": str(e),
                "email": None
            })


# Create global instance
apollo_email_reveal = ApolloEmailRevealTool()


# Note: All inputs should come from the UI/ICP configuration
# No hardcoded test values - this tool is called by pipeline2/pipeline_runner.py
if __name__ == "__main__":
    print("Apollo People Match Tool - Pipeline 2")
    print("=" * 50)
    print("This tool enriches LinkedIn URLs to get verified emails.")
    print("\nUsage: Called by pipeline_runner.py with LinkedIn URLs from Apollo ICP search.")
    print("All inputs come from the UI - no hardcoded values.")
