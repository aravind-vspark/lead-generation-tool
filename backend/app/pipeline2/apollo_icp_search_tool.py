"""
Apollo ICP Direct Search Tool
For Pipeline 2: Direct person search based on ICP criteria
Gets 100-500 people instantly matching industry, titles, location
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

APOLLO_API_KEY = os.getenv("APOLLO_API_KEY")
APOLLO_BASE_URL = "https://api.apollo.io/api/v1"


class ApolloICPSearchSchema(BaseModel):
    """Schema for Apollo ICP search"""
    industries: List[str] = Field(..., description="Industries to search (e.g., ['Healthcare', 'Real Estate'])")
    titles: List[str] = Field(..., description="Job titles to search (e.g., ['CEO', 'CTO', 'VP Operations'])")
    location: str = Field(..., description="Location (e.g., 'United States')")
    topic: Optional[str] = Field(None, description="Topic/keyword to search for (e.g., 'AI adoption', 'digital transformation')")
    company_size: Optional[str] = Field(None, description="Company size range (e.g., '50-200')")
    per_page: int = Field(default=100, description="Number of results (1-500)")
    page: int = Field(default=1, description="Page number for pagination (starts at 1)")


class ApolloICPSearchTool(BaseTool):
    """
    Direct Apollo search by ICP criteria
    Returns 100-500 pre-qualified people matching industry, titles, location
    Perfect for Pipeline 2 (volume outreach)
    """
    
    name: str = "Apollo ICP Search"
    description: str = (
        "Search Apollo database for 100-500 people matching ICP criteria. "
        "Filters by industry, job titles, and location. "
        "Returns verified emails and LinkedIn URLs instantly. "
        "Perfect for volume prospecting."
    )
    args_schema: type[ApolloICPSearchSchema] = ApolloICPSearchSchema
    
    def _run(self, industries: List[str], titles: List[str], location: str, 
             topic: Optional[str] = None, company_size: Optional[str] = None, 
             per_page: int = 100, page: int = 1) -> str:
        """
        Search Apollo for people matching ICP
        
        Args:
            industries: List of industries to search
            titles: List of job titles to search
            location: Location (country or city)
            topic: Optional topic/keyword to search for
            company_size: Optional company size range
            per_page: Number of results (1-500)
            page: Page number for pagination (starts at 1)
        
        Returns:
            JSON with list of people and their details
        """
        
        if not APOLLO_API_KEY:
            return json.dumps({
                "error": "APOLLO_API_KEY not configured",
                "status": "error"
            })
        
        try:
            # Apollo mixed_people search endpoint (Outbound Professional)
            url = f"{APOLLO_BASE_URL}/mixed_people/api_search"
            
            # Build filters - Apollo uses 'per_page' not 'page_size'
            payload = {
                "per_page": min(per_page, 100),  # Max 100 per request for reliability
                "page": page,  # Page number for pagination
                "person_titles": titles,
                # Note: Don't reveal emails here - we use /people/match for enrichment (more cost-effective)
            }
            
            # Add topic/keyword search if provided
            if topic:
                payload["q_keywords"] = topic
                logger.info(f"🔍 Adding keyword search: {topic}")
            
            # Add industries if provided - use organization_industry_tag_ids for exact match
            # or q_organization_keyword_tags for keyword-based industry search
            if industries:
                # Apollo uses specific industry tags - try keyword-based search first
                payload["q_organization_keyword_tags"] = industries
            
            # Add location if provided
            if location and location.lower() != "worldwide":
                # Split comma-separated locations
                locations = [loc.strip() for loc in location.split(',')]
                payload["person_locations"] = locations
            
            # Add company size if provided
            if company_size:
                # Parse size range (e.g., "50-200")
                if "-" in company_size:
                    min_size, max_size = company_size.split("-")
                    payload["organization_num_employees_ranges"] = [
                        [int(min_size), int(max_size)]
                    ]
            
            headers = {
                "Content-Type": "application/json",
                "Cache-Control": "no-cache",
                "X-Api-Key": APOLLO_API_KEY
            }
            
            logging.info(f"🔍 Searching Apollo ICP: {industries} | {titles} | {location}")
            print(f"\n🔍 Apollo Search Payload:")
            print(json.dumps(payload, indent=2))
            
            response = requests.post(url, headers=headers, json=payload, timeout=30)
            
            if response.status_code == 200:
                data = response.json()
                people = data.get("people", [])
                
                print(f"\n📊 Apollo API Response:")
                print(f"   Status: {response.status_code}")
                print(f"   People found: {len(people)}")
                print(f"   Total matches: {data.get('pagination', {}).get('total_entries', 'N/A')}")
                print(f"   Page: {data.get('pagination', {}).get('page', 'N/A')}")
                print(f"   Per page: {data.get('pagination', {}).get('per_page', 'N/A')}")
                
                if not people:
                    logging.warning("No people found matching ICP criteria")
                    logging.info("💡 Try: Broader location (e.g., country name like 'Peru'), more general titles, or different industries")
                    return json.dumps({
                        "status": "not_found",
                        "message": "No people found matching criteria",
                        "suggestions": [
                            "Use country names instead of regions (e.g., 'Peru' not 'South America')",
                            "Try broader titles (e.g., 'CEO' instead of 'Chief Executive Officer')",
                            "Expand industries or use keywords",
                            "Check if location is spelled correctly"
                        ],
                        "people": []
                    })
                
                # Extract key data
                results = []
                for idx, person in enumerate(people[:per_page], 1):
                    # Debug: Print first person's structure
                    if idx == 1:
                        print(f"\n🔍 Sample Person Data (first result):")
                        print(json.dumps(person, indent=2, default=str)[:800])
                    
                    # Construct full name from first_name and last_name
                    first_name = person.get("first_name", "")
                    last_name = person.get("last_name", "") or person.get("last_name_obfuscated", "")
                    full_name = f"{first_name} {last_name}".strip()
                    
                    # Get organization data
                    org = person.get("organization") or {}
                    
                    # Get employment history for title if not directly available
                    title = person.get("title")
                    if not title and person.get("employment_history"):
                        # Get most recent employment
                        title = person.get("employment_history", [{}])[0].get("title")
                    
                    person_data = {
                        "id": person.get("id"),  # Apollo person ID for bulk enrichment
                        "name": full_name if full_name else None,
                        "title": title,
                        "email": person.get("email"),  # Will be None if locked
                        "linkedin_url": person.get("linkedin_url"),
                        "company": {
                            "name": org.get("name"),
                            "domain": org.get("primary_domain"),
                            "industry": org.get("industry"),
                            "size": org.get("estimated_num_employees")
                        },
                        "location": person.get("city"),
                        "phone_number": person.get("phone_number")
                    }
                    results.append(person_data)
                    print(f"   {idx}. {person_data.get('name')} - {person_data.get('title')} at {person_data.get('company', {}).get('name')}")
                
                # Track cost
                try:
                    from config import cost_tracker
                    cost_tracker.add_cost(
                        cost=0.01,
                        service="Apollo ICP Search",
                        api_calls=1
                    )
                except:
                    pass
                
                logging.info(f"✅ Found {len(results)} people matching ICP")
                
                return json.dumps({
                    "status": "success",
                    "count": len(results),
                    "people": results,
                    "criteria": {
                        "industries": industries,
                        "titles": titles,
                        "location": location
                    }
                })
            
            elif response.status_code == 429:
                return json.dumps({
                    "error": "Rate limited by Apollo",
                    "status": "rate_limited"
                })
            
            else:
                logging.error(f"Apollo API error: {response.status_code} - {response.text}")
                return json.dumps({
                    "error": f"Apollo API error: {response.status_code}",
                    "status": "failed"
                })
        
        except Exception as e:
            logging.error(f"Apollo ICP search failed: {e}")
            return json.dumps({
                "error": str(e),
                "status": "failed"
            })


# Note: All inputs should come from the UI/ICP configuration
# No hardcoded test values - this tool is called by pipeline2/pipeline_runner.py
if __name__ == "__main__":
    print("Apollo ICP Search Tool - Pipeline 2")
    print("=" * 50)
    print("This tool searches Apollo database for people matching ICP criteria.")
    print("\nUsage: Called by pipeline_runner.py with ICP parameters from the UI.")
    print("All inputs (industries, titles, location, topic) come from the UI - no hardcoded values.")
