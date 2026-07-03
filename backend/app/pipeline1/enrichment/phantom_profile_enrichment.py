"""
PhantomBuster Profile Enrichment for Pipeline 1
================================================
LAST RESORT enrichment with strict rate limiting.
Enriches leads that failed email discovery using LinkedIn profile scraping.

Use Case:
- When Apollo People Match fails to find email
- When you need deeper profile data (skills, experience, phone)
- As a quality enhancement layer

Setup Required:
1. Create Phantombuster account: https://phantombuster.com
2. Create "LinkedIn Profile Scraper" Phantom
3. Add to .env:
   - PHANTOMBUSTER_API_KEY=your_key
   - PHANTOMBUSTER_PROFILE_SCRAPER_ID=your_agent_id
   - LINKEDIN_SESSION_COOKIE=your_li_at_cookie
"""

import os
import json
import logging
import requests
import time
from typing import List, Dict, Optional
from datetime import datetime
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

# Configuration
PHANTOMBUSTER_BASE_URL = "https://api.phantombuster.com/api/v2"

# CRITICAL: Rate limit to avoid credit burn
MAX_PROFILES_PER_RUN = 20
MAX_PROFILES_PER_DAY = 100  # Track in production


class PhantomBusterProfileEnricher:
    """
    Enriches LinkedIn profiles using Phantombuster Profile Scraper.
    
    Features:
    - Extract full profile data (skills, experience, education)
    - Get company details and job history
    - Find contact info (if available on LinkedIn)
    - Async processing with polling
    """
    
    def __init__(self):
        # Read API key FRESH from environment (not cached module variable)
        raw_key = os.getenv("PHANTOMBUSTER_API_KEY", "")
        self.api_key = raw_key.strip().strip('"').strip("'") if raw_key else None
        
        # Support both variable names for flexibility
        raw_agent_id = (
            os.getenv("PHANTOMBUSTER_PROFILE_SCRAPER_ID") or 
            os.getenv("PHANTOMBUSTER_PROFILE_SCRAPER_AGENT_ID") or ""
        )
        self.agent_id = raw_agent_id.strip().strip('"').strip("'") if raw_agent_id else None
        
        raw_cookie = os.getenv("LINKEDIN_SESSION_COOKIE") or os.getenv("li_at") or ""
        self.session_cookie = raw_cookie.strip().strip('"').strip("'") if raw_cookie else None
        
        self.base_url = PHANTOMBUSTER_BASE_URL
        
        if not self.api_key:
            logger.warning("⚠️ PHANTOMBUSTER_API_KEY not set - enrichment disabled")
        if not self.agent_id:
            logger.warning("⚠️ PHANTOMBUSTER_PROFILE_SCRAPER_ID not set - enrichment disabled")
        if not self.session_cookie:
            logger.warning("⚠️ LINKEDIN_SESSION_COOKIE not set - enrichment will fail")
    
    def is_available(self) -> bool:
        """Check if Phantombuster enrichment is properly configured"""
        return bool(self.api_key and self.agent_id and self.session_cookie)
    
    def enrich_profiles(
        self, 
        linkedin_urls: List[str],
        max_wait_seconds: int = 300,
        poll_interval: int = 10
    ) -> List[Dict]:
        """
        Enrich multiple LinkedIn profiles.
        
        Args:
            linkedin_urls: List of LinkedIn profile URLs to scrape
            max_wait_seconds: Maximum time to wait for results (default: 5 min)
            poll_interval: Seconds between status checks (default: 10s)
            
        Returns:
            List of enriched profile dictionaries
        """
        if not self.is_available():
            logger.error("❌ Phantombuster not configured properly")
            return []
        
        if not linkedin_urls:
            return []
        
        print(f"\n🔄 Enriching {len(linkedin_urls)} profiles with Phantombuster...")
        print(f"   ⏱️ This may take 5-15 minutes (async processing)")
        
        # Step 1: Launch the agent
        container_id = self._launch_agent(linkedin_urls)
        if not container_id:
            logger.error("❌ Failed to launch Phantombuster agent")
            return []
        
        print(f"   ✅ Agent launched (Container ID: {container_id[:8]}...)")
        print(f"   ⏳ Waiting for results...")
        
        # Step 2: Poll for completion
        results = self._poll_for_results(container_id, max_wait_seconds, poll_interval)
        
        if results:
            print(f"   ✅ Enriched {len(results)} profiles")
        else:
            print(f"   ⚠️ No results returned (check Phantombuster dashboard)")
        
        return results
    
    def _launch_agent(self, linkedin_urls: List[str]) -> Optional[str]:
        """
        Launch Phantombuster Profile Scraper agent.
        
        Returns:
            container_id for tracking the job
        """
        try:
            # Build argument matching the working pipeline3 pattern
            # Use save-then-launch approach like the working commenter scraper
            
            argument = {
                "sessionCookie": self.session_cookie,
                "spreadsheetUrl": linkedin_urls if isinstance(linkedin_urls, str) else "\n".join(linkedin_urls),
                "numberOfProfilesPerLaunch": len(linkedin_urls),
                "csvName": "enriched-profiles",
                "removeDuplicateProfiles": True,
                # Email discovery options
                "emailDiscovery": True,
                "disallowContactScraping": False
            }
            
            headers = {
                "X-Phantombuster-Key": self.api_key,
                "Content-Type": "application/json",
                "Accept": "application/json"
            }
            
            # Step 1: Save argument to agent (like pipeline3 does)
            print(f"   💾 Saving argument to agent...")
            save_payload = {
                "id": self.agent_id,
                "argument": argument
            }
            
            save_response = requests.post(
                f"{self.base_url}/agents/save",
                headers=headers,
                json=save_payload,
                timeout=30
            )
            
            if save_response.status_code != 200:
                logger.error(f"Save failed: {save_response.status_code} - {save_response.text}")
                return None
            
            print(f"   ✅ Argument saved")
            
            # Step 2: Launch the agent (like pipeline3 does)
            print(f"   🚀 Launching agent...")
            launch_payload = {
                "id": self.agent_id,
                "argument": argument  # Include argument in launch too
            }
            
            launch_response = requests.post(
                f"{self.base_url}/agents/launch",
                headers=headers,
                json=launch_payload,
                timeout=30
            )
            
            if launch_response.status_code == 200:
                data = launch_response.json()
                container_id = data.get("containerId")
                print(f"   ✅ Launched successfully")
                return container_id
            else:
                logger.error(f"Launch failed: {launch_response.status_code} - {launch_response.text}")
                print(f"   ❌ Launch error: {launch_response.text[:200]}")
                return None
                
        except Exception as e:
            logger.error(f"Error launching agent: {e}")
            print(f"   ❌ Exception: {e}")
            return None
    
    def _poll_for_results(
        self, 
        container_id: str, 
        max_wait: int,
        interval: int
    ) -> List[Dict]:
        """
        Poll Phantombuster for job completion and fetch results.
        """
        start_time = time.time()
        last_status = None
        
        while time.time() - start_time < max_wait:
            # Check container status
            status = self._check_container_status(container_id)
            
            if status != last_status:
                logger.info(f"Status: {status}")
                last_status = status
            
            if status == "finished":
                logger.info("✅ Phantom execution completed!")
                # Fetch results from container or S3
                return self._fetch_results(container_id)
            elif status == "error":
                logger.error("❌ Phantom execution failed")
                logger.info("Check dashboard for details: https://phantombuster.com/automations")
                return []
            
            # Still running, wait and retry
            time.sleep(interval)
            elapsed = int(time.time() - start_time)
            if elapsed % 30 == 0:  # Print every 30 seconds
                print(f"   ⏳ Still processing... ({elapsed}s elapsed)")
        
        logger.warning("⚠️ Timeout - Phantom may still be running")
        logger.info(f"Check dashboard: https://phantombuster.com/automations/agent/{self.agent_id}")
        # Try to fetch results anyway in case they're ready
        return self._fetch_results(container_id)
    
    def _check_container_status(self, container_id: str) -> Optional[str]:
        """Check if the Phantombuster job is done"""
        try:
            headers = {"X-Phantombuster-Key": self.api_key}
            response = requests.get(
                f"{self.base_url}/containers/fetch?id={container_id}",
                headers=headers,
                timeout=15
            )
            
            if response.status_code == 200:
                data = response.json()
                return data.get("status")
            
            return None
        except Exception as e:
            logger.debug(f"Status check error: {e}")
            return None
    
    def _fetch_results(self, container_id: str = None) -> List[Dict]:
        """
        Fetch results from agent's output container.
        """
        try:
            headers = {"X-Phantombuster-Key": self.api_key}
            
            # Method 1: Fetch container details to get the result file URL
            if container_id:
                try:
                    print(f"   🔍 Fetching container {container_id[:8]}...")
                    # Fetch full container details (not just output which is console logs)
                    container_response = requests.get(
                        f"{self.base_url}/containers/fetch?id={container_id}",
                        headers=headers,
                        timeout=30
                    )
                    if container_response.status_code == 200:
                        container_data = container_response.json()
                        
                        # Debug: show what fields are available
                        print(f"   📋 Container fields: {list(container_data.keys())}")
                        
                        # The container has a 'resultObject' or 'resultUrl' field with the actual data
                        # Try resultObject first (direct data)
                        if container_data.get("resultObject"):
                            result_obj = container_data["resultObject"]
                            print(f"   ✅ Found resultObject (type: {type(result_obj)})")
                            if isinstance(result_obj, str):
                                result_obj = json.loads(result_obj)
                            logger.info("✅ Retrieved results from container resultObject")
                            return result_obj if isinstance(result_obj, list) else [result_obj]
                        
                        # Try resultUrl (S3 file URL)
                        if container_data.get("resultUrl"):
                            result_url = container_data["resultUrl"]
                            print(f"   ✅ Found resultUrl: {result_url[:80]}...")
                            result_response = requests.get(result_url, timeout=30)
                            if result_response.status_code == 200:
                                results = result_response.json()
                                logger.info("✅ Retrieved results from container resultUrl")
                                return results if isinstance(results, list) else [results]
                        
                        # Debug: If no resultObject or resultUrl, show what we got
                        print(f"   ⚠️ No resultObject or resultUrl found")
                        if "s3Folder" in container_data:
                            print(f"   📁 Container s3Folder: {container_data['s3Folder']}")
                        
                except Exception as e:
                    print(f"   ⚠️ Container fetch error: {e}")
            
            # Method 2: Get results from agent's S3 storage
            print(f"   🔍 Fetching agent data...")
            response = requests.get(
                f"{self.base_url}/agents/fetch?id={self.agent_id}",
                headers=headers,
                timeout=15
            )
            
            if response.status_code != 200:
                print(f"   ❌ Agent fetch failed: {response.status_code}")
                logger.error(f"Agent fetch failed: {response.status_code}")
                return []
            
            agent_data = response.json()
            
            # Debug: show available fields
            print(f"   📋 Agent fields: {list(agent_data.keys())}")
            
            # Get the S3 output file URL (use orgS3Folder like pipeline3 does)
            org_s3_folder = agent_data.get("orgS3Folder")
            s3_folder = agent_data.get("s3Folder")
            
            if not org_s3_folder or not s3_folder:
                print(f"   ⚠️ Missing S3 path - orgS3Folder: {org_s3_folder}, s3Folder: {s3_folder}")
                logger.warning("S3 path not available yet - agent may still be processing")
                return []
            
            # Build S3 URL like pipeline3 does
            s3_base_url = f"https://phantombuster.s3.amazonaws.com/{org_s3_folder}/{s3_folder}/"
            print(f"   📥 S3 URL: {s3_base_url}")
            
            # Try common output filenames for LinkedIn Profile Scraper
            filenames = [
                "result.json",
                "result.csv",
                "database-linkedin-profile-scraper.csv",
                "database-result.csv",
                "output.json",
                "profiles.json",
            ]
            
            for filename in filenames:
                s3_url = f"{s3_base_url}{filename}"
                
                try:
                    print(f"   🔍 Trying: {filename}")
                    data_response = requests.get(s3_url, timeout=30)
                    if data_response.status_code == 200 and len(data_response.text) > 5:
                        print(f"   ✅ Found {filename} ({len(data_response.text)} chars)")
                        
                        # Handle JSON files
                        if filename.endswith(".json"):
                            try:
                                results = data_response.json()
                                if isinstance(results, list):
                                    return results
                                elif isinstance(results, dict):
                                    return [results]
                            except json.JSONDecodeError:
                                # Try NDJSON (newline-delimited)
                                lines = data_response.text.strip().split('\n')
                                parsed_results = []
                                for line in lines:
                                    if line.strip():
                                        try:
                                            parsed_results.append(json.loads(line))
                                        except:
                                            pass
                                if parsed_results:
                                    return parsed_results
                        
                        # Handle CSV files
                        elif filename.endswith(".csv"):
                            import csv
                            from io import StringIO
                            results = list(csv.DictReader(StringIO(data_response.text)))
                            if results:
                                print(f"   ✅ Parsed {len(results)} results from CSV")
                                return results
                                
                except Exception as e:
                    logger.debug(f"Failed to fetch {filename}: {e}")
                    continue
            
            print(f"   📭 No result files found in S3")
            logger.warning(f"Could not find result file in S3 folder: {s3_folder}")
            logger.info(f"Check dashboard: https://phantombuster.com/automations/agent/{self.agent_id}")
            return []
            
        except Exception as e:
            logger.error(f"Error fetching results: {e}")
            return []
    
    def parse_enriched_profile(self, raw_profile: Dict) -> Dict:
        """
        Parse Phantombuster profile data into standardized format.
        Extracts essential fields only: name, title, company, email, location, phone, linkedin_url
        
        Returns:
            Dict with 7 essential fields
        """
        # Name (try multiple field variations)
        name = (
            raw_profile.get("fullName") or 
            raw_profile.get("name") or
            f"{raw_profile.get('firstName', '')} {raw_profile.get('lastName', '')}".strip()
        )
        
        # Title/Headline (try multiple variations)
        title = (
            raw_profile.get("headline") or
            raw_profile.get("jobTitle") or
            raw_profile.get("currentJobTitle") or
            raw_profile.get("title") or
            raw_profile.get("description", "")[:100] or  # Use first part of description if no title
            raw_profile.get("linkedinDescription", "")[:100]
        )
        
        # Company (try multiple variations)
        company = (
            raw_profile.get("companyName") or
            raw_profile.get("currentCompanyName") or
            raw_profile.get("company") or
            raw_profile.get("organization")
        )
        
        # Email (try multiple sources)
        email = (
            raw_profile.get("email") or
            raw_profile.get("mailFromHunter") or
            raw_profile.get("professionalEmail") or
            raw_profile.get("contactEmail") or
            raw_profile.get("emailAddress")
        )
        
        # Location
        location = (
            raw_profile.get("location") or
            raw_profile.get("city") or
            raw_profile.get("region") or
            raw_profile.get("country")
        )
        
        # Phone
        phone = (
            raw_profile.get("phone") or
            raw_profile.get("phoneNumbers") or
            raw_profile.get("phoneNumber") or
            raw_profile.get("contactNumber")
        )
        
        # LinkedIn URL
        linkedin_url = (
            raw_profile.get("profileUrl") or
            raw_profile.get("linkedinUrl") or
            raw_profile.get("linkedInUrl") or
            raw_profile.get("url") or
            raw_profile.get("baseUrl")
        )
        
        return {
            "name": name,
            "title": title,
            "company": company,
            "email": email,
            "location": location,
            "phone": phone,
            "linkedin_url": linkedin_url
        }


# ═══════════════════════════════════════════════════════════════════════════════
# RATE-LIMITED GATE FOR PIPELINE 1
# ═══════════════════════════════════════════════════════════════════════════════

class PhantomProfileEnrichmentGate:
    """
    PhantomBuster enrichment with strict rate limiting
    ONLY use as last resort when Apollo fails
    """
    
    def __init__(self):
        self.enricher = PhantomBusterProfileEnricher()
        self.enrichments_this_session = 0
    
    def phantom_enrich(
        self,
        linkedin_urls: List[str],
        max_profiles: int = MAX_PROFILES_PER_RUN
    ) -> Dict[str, Dict]:
        """
        Enrich LinkedIn URLs with PhantomBuster (RATE LIMITED)
        
        Args:
            linkedin_urls: List of LinkedIn profile URLs
            max_profiles: Maximum profiles to enrich (default 20)
            
        Returns:
            Dict mapping linkedin_url to enrichment data
            
        Raises:
            Exception: If rate limit exceeded
        """
        
        if not self.enricher.is_available():
            logger.error("❌ PhantomBuster not available")
            return {}
        
        # Enforce rate limit
        if len(linkedin_urls) > max_profiles:
            logger.error(f"❌ Phantom rate limit exceeded: {len(linkedin_urls)} > {max_profiles}")
            raise Exception(
                f"PhantomBuster rate limit: Max {max_profiles} profiles per run. "
                f"You requested {len(linkedin_urls)}."
            )
        
        # Track session usage
        self.enrichments_this_session += len(linkedin_urls)
        
        if self.enrichments_this_session > MAX_PROFILES_PER_DAY:
            logger.error(f"❌ Daily Phantom limit exceeded: {self.enrichments_this_session}")
            raise Exception(
                f"PhantomBuster daily limit exceeded: {self.enrichments_this_session}/{MAX_PROFILES_PER_DAY}"
            )
        
        logger.warning(
            f"⚠️ Using PhantomBuster (LAST RESORT): {len(linkedin_urls)} profiles "
            f"({self.enrichments_this_session}/{MAX_PROFILES_PER_DAY} today)"
        )
        
        try:
            # Use core enricher
            enriched_profiles = self.enricher.enrich_profiles(linkedin_urls)
            
            # Convert list to dict and add metadata
            enriched_data = {}
            for profile in enriched_profiles:
                parsed = self.enricher.parse_enriched_profile(profile)
                linkedin_url = parsed.get("linkedin_url")
                if linkedin_url:
                    parsed["source"] = "phantombuster"
                    parsed["enrichment_type"] = "last_resort_fallback"
                    enriched_data[linkedin_url] = parsed
            
            return enriched_data
        
        except Exception as e:
            logger.error(f"❌ PhantomBuster enrichment failed: {e}")
            return {}
    
    def enrich_failed_leads_only(
        self,
        leads: List[Dict],
        apollo_failed_only: bool = True
    ) -> List[Dict]:
        """
        Enrich only leads that failed Apollo enrichment
        
        Args:
            leads: List of leads
            apollo_failed_only: Only enrich leads without email from Apollo
            
        Returns:
            List of enriched leads
        """
        
        # Filter leads needing enrichment
        needs_enrichment = []
        
        for lead in leads:
            # Skip if already has email
            if lead.get("email"):
                continue
            
            # Skip if no LinkedIn URL
            if not lead.get("linkedin_url"):
                continue
            
            # Skip if Apollo was never attempted (shouldn't happen)
            if apollo_failed_only and not lead.get("email_source"):
                continue
            
            needs_enrichment.append(lead)
        
        if not needs_enrichment:
            logger.info("✅ No leads need PhantomBuster enrichment")
            return []
        
        logger.info(f"📊 PhantomBuster enrichment: {len(needs_enrichment)} leads need emails")
        
        # Apply rate limit
        if len(needs_enrichment) > MAX_PROFILES_PER_RUN:
            logger.warning(
                f"⚠️ Too many leads for PhantomBuster: {len(needs_enrichment)} > {MAX_PROFILES_PER_RUN}"
            )
            
            # Sort by confidence and take top N
            needs_enrichment = sorted(
                needs_enrichment,
                key=lambda x: x.get("confidence_score", 0),
                reverse=True
            )[:MAX_PROFILES_PER_RUN]
            
            logger.info(f"   Enriching top {len(needs_enrichment)} leads by confidence")
        
        # Extract LinkedIn URLs
        linkedin_urls = [lead["linkedin_url"] for lead in needs_enrichment]
        
        try:
            # Enrich with PhantomBuster
            enriched_data = self.phantom_enrich(linkedin_urls)
            
            # Merge enrichment back to leads
            enriched_leads = []
            
            for lead in needs_enrichment:
                linkedin_url = lead["linkedin_url"]
                
                if linkedin_url in enriched_data:
                    enrichment = enriched_data[linkedin_url]
                    
                    # Update lead with PhantomBuster data
                    if enrichment.get("email"):
                        lead["email"] = enrichment["email"]
                        lead["email_source"] = "phantombuster"
                        enriched_leads.append(lead)
                    
                    if enrichment.get("phone"):
                        lead["phone"] = enrichment["phone"]
            
            logger.info(f"✅ PhantomBuster enriched {len(enriched_leads)} leads with emails")
            
            return enriched_leads
        
        except Exception as e:
            logger.error(f"❌ PhantomBuster enrichment failed: {e}")
            return []


# ═══════════════════════════════════════════════════════════════════════════════
# HELPER FUNCTIONS FOR PIPELINE INTEGRATION
# ═══════════════════════════════════════════════════════════════════════════════

def save_enrichment_results(enriched_profiles: List[Dict], output_file: str = "phantombuster_enrichment_results.json") -> str:
    """
    Save enriched Phantombuster results to JSON file.
    
    Args:
        enriched_profiles: List of parsed profile dictionaries
        output_file: Path to save JSON results
        
    Returns:
        Path to saved file
    """
    try:
        output_path = os.path.join(os.getcwd(), output_file)
        
        result_data = {
            "metadata": {
                "total_profiles": len(enriched_profiles),
                "enriched_at": datetime.now().isoformat(),
                "source": "phantombuster_profile_scraper",
                "emails_found": sum(1 for p in enriched_profiles if p.get("email"))
            },
            "profiles": enriched_profiles
        }
        
        with open(output_path, 'w', encoding='utf-8') as f:
            json.dump(result_data, f, indent=2, ensure_ascii=False)
        
        logger.info(f"✅ Enrichment results saved to: {output_path}")
        return output_path
        
    except Exception as e:
        logger.error(f"Failed to save results: {e}")
        return None


# Test
if __name__ == "__main__":
    """Test the enrichment module"""
    
    print("="*60)
    print("PHANTOMBUSTER PROFILE ENRICHMENT TEST")
    print("="*60)
    
    # Test configuration
    enricher = PhantomBusterProfileEnricher()
    
    if not enricher.is_available():
        print("\n❌ Phantombuster not configured")
        print("\nRequired .env variables:")
        print("  - PHANTOMBUSTER_API_KEY")
        print("  - PHANTOMBUSTER_PROFILE_SCRAPER_ID")
        print("  - LINKEDIN_SESSION_COOKIE")
        exit(1)
    
    print("\n✅ Configuration valid")
    print(f"   Agent ID: {enricher.agent_id[:8]}...")
    
    # Test with rate-limited gate
    gate = PhantomProfileEnrichmentGate()
    
    test_leads = [
        {
            "name": "John Smith",
            "title": "CEO",
            "linkedin_url": "https://www.linkedin.com/in/williamhgates/",
            "email": None,
            "email_source": None,
            "confidence_score": 0.75
        }
    ]
    
    print(f"\n🧪 Testing with {len(test_leads)} leads (rate-limited)...")
    print(f"   Rate limit: {MAX_PROFILES_PER_RUN} profiles per run")
    
    try:
        enriched = gate.enrich_failed_leads_only(test_leads)
        print(f"\n✅ Enriched: {len(enriched)} leads")
        for lead in enriched:
            print(f"   - {lead.get('name')}: {lead.get('email')}")
    except Exception as e:
        print(f"\n❌ Error: {e}")
