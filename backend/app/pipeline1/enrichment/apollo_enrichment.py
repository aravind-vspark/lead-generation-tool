"""
Apollo Email Enrichment and Verification
Gated enrichment with rate limiting and validation
"""

import sys
import os

# Add parent directory to path
sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import logging
import requests
from typing import Dict, Optional

logger = logging.getLogger(__name__)

APOLLO_API_KEY = os.getenv("APOLLO_API_KEY")


class ApolloEnrichmentGate:
    """
    Apollo enrichment with strict gating and validation
    Only enriches qualified leads to save credits
    """
    
    def __init__(self):
        self.api_key = APOLLO_API_KEY
        self.base_url = "https://api.apollo.io/v1"
        
        if not self.api_key:
            logger.warning("⚠️ APOLLO_API_KEY not configured")
    
    def verify_email(self, email: str) -> bool:
        """
        Basic email validation
        
        Args:
            email: Email address to validate
            
        Returns:
            True if email format is valid
        """
        if not email or not isinstance(email, str):
            return False
        
        # Basic format check
        if "@" not in email or "." not in email:
            return False
        
        # Check for obvious placeholders
        placeholder_patterns = ["example", "test", "sample", "placeholder", "noreply"]
        email_lower = email.lower()
        
        if any(pattern in email_lower for pattern in placeholder_patterns):
            logger.warning(f"Placeholder email detected: {email}")
            return False
        
        return True
    
    def enrich_linkedin_url(self, linkedin_url: str, min_confidence_required: float = 0.50) -> Dict:
        """
        Enrich a LinkedIn URL to get email and contact data
        
        Args:
            linkedin_url: LinkedIn profile URL
            min_confidence_required: Minimum confidence to proceed (default 0.50)
            
        Returns:
            Dict with enrichment data and status
        """
        
        if not self.api_key:
            return {
                "status": "error",
                "error": "APOLLO_API_KEY not configured",
                "email": None,
                "confidence": 0.0
            }
        
        if not linkedin_url:
            return {
                "status": "error",
                "error": "No LinkedIn URL provided",
                "email": None,
                "confidence": 0.0
            }
        
        logger.info(f"🔍 Apollo enriching: {linkedin_url[:60]}...")
        
        try:
            headers = {
                "Content-Type": "application/json",
                "X-Api-Key": self.api_key
            }
            
            payload = {
                "linkedin_url": linkedin_url
            }
            
            response = requests.post(
                f"{self.base_url}/people/match",
                headers=headers,
                json=payload,
                timeout=20
            )
            
            if response.status_code == 200:
                data = response.json()
                person = data.get("person", {})
                org = person.get("organization", {}) or {}
                
                email = person.get("email")
                phone = person.get("sanitized_phone")
                
                # Validate email if present
                if email and not self.verify_email(email):
                    logger.warning(f"Invalid email format from Apollo: {email}")
                    email = None
                
                # Calculate confidence based on data quality
                confidence = 0.5  # Base confidence for Apollo data
                
                if email:
                    confidence += 0.30
                if phone:
                    confidence += 0.10
                if org.get("estimated_num_employees"):
                    confidence += 0.05
                if org.get("industry"):
                    confidence += 0.05
                
                result = {
                    "status": "success",
                    "email": email,
                    "phone": phone,
                    "company_size": org.get("estimated_num_employees"),
                    "industry": org.get("industry"),
                    "confidence": min(confidence, 1.0),
                    "source": "apollo"
                }
                
                if email:
                    logger.info(f"   ✅ Email found: {email}")
                else:
                    logger.info("   ⚠️ No email found")
                
                return result
            
            elif response.status_code == 401:
                logger.error("❌ Invalid Apollo API key")
                return {
                    "status": "error",
                    "error": "Invalid Apollo API key",
                    "email": None,
                    "confidence": 0.0
                }
            
            elif response.status_code == 422:
                logger.warning(f"⚠️ Invalid LinkedIn URL: {linkedin_url}")
                return {
                    "status": "error",
                    "error": "Invalid LinkedIn URL",
                    "email": None,
                    "confidence": 0.0
                }
            
            else:
                logger.error(f"❌ Apollo API error: {response.status_code}")
                return {
                    "status": "error",
                    "error": f"Apollo API returned {response.status_code}",
                    "email": None,
                    "confidence": 0.0
                }
        
        except requests.exceptions.Timeout:
            logger.error("❌ Apollo API timeout")
            return {
                "status": "error",
                "error": "Apollo API timeout",
                "email": None,
                "confidence": 0.0
            }
        
        except Exception as e:
            logger.error(f"❌ Apollo enrichment failed: {e}")
            return {
                "status": "error",
                "error": str(e),
                "email": None,
                "confidence": 0.0
            }
    
    def enrich_batch_gated(
        self,
        leads: list,
        min_lead_confidence: float = 0.50,
        max_enrichments: int = 100
    ) -> Dict:
        """
        Batch enrichment with gating logic
        
        Args:
            leads: List of leads with linkedin_url and confidence_score
            min_lead_confidence: Minimum lead confidence to enrich (default 0.50)
            max_enrichments: Maximum number of enrichments per batch (rate limit)
            
        Returns:
            Dict with enriched leads and statistics
        """
        
        # Filter leads by confidence
        qualified_leads = [
            lead for lead in leads
            if lead.get("confidence_score", 0) >= min_lead_confidence
        ]
        
        logger.info(f"📊 Batch enrichment: {len(qualified_leads)}/{len(leads)} leads qualified (≥{min_lead_confidence})")
        
        # Apply rate limit
        if len(qualified_leads) > max_enrichments:
            logger.warning(f"⚠️ Rate limit: Enriching top {max_enrichments}/{len(qualified_leads)} leads")
            # Sort by confidence and take top N
            qualified_leads = sorted(
                qualified_leads,
                key=lambda x: x.get("confidence_score", 0),
                reverse=True
            )[:max_enrichments]
        
        enriched = []
        stats = {
            "total_leads": len(leads),
            "qualified": len(qualified_leads),
            "enriched": 0,
            "emails_found": 0,
            "failed": 0,
            "skipped_low_confidence": len(leads) - len(qualified_leads)
        }
        
        for i, lead in enumerate(qualified_leads, 1):
            linkedin_url = lead.get("linkedin_url")
            
            if not linkedin_url:
                stats["failed"] += 1
                continue
            
            print(f"   {i}/{len(qualified_leads)} - Enriching {lead.get('name', 'Unknown')}...")
            
            enrichment = self.enrich_linkedin_url(linkedin_url)
            
            if enrichment.get("status") == "success":
                stats["enriched"] += 1
                
                # Merge enrichment data
                lead["email"] = enrichment.get("email")
                lead["phone"] = enrichment.get("phone")
                lead["company_size"] = enrichment.get("company_size")
                lead["industry"] = enrichment.get("industry")
                lead["email_source"] = "apollo"
                lead["enrichment_confidence"] = enrichment.get("confidence")
                
                if enrichment.get("email"):
                    stats["emails_found"] += 1
                    enriched.append(lead)
            else:
                stats["failed"] += 1
        
        return {
            "enriched_leads": enriched,
            "stats": stats
        }


# Test
if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    
    enricher = ApolloEnrichmentGate()
    
    # Test single enrichment
    test_url = "https://www.linkedin.com/in/williamhgates"
    
    result = enricher.enrich_linkedin_url(test_url)
    
    print("\n📧 Apollo Enrichment Test\n")
    print(f"Status: {result.get('status')}")
    print(f"Email: {result.get('email', 'Not found')}")
    print(f"Phone: {result.get('phone', 'Not found')}")
    print(f"Confidence: {result.get('confidence', 0):.2f}")
