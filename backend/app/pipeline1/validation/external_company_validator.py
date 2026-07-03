"""
External Company Validator
Uses external tools to validate company relevance to ICP
- Serper API: Check company's actual business focus
- Apollo API: Get company industry tags
- LinkedIn Company Page: Verify company specialties
"""

import os
import logging
import requests
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)


class ExternalCompanyValidator:
    """
    Validates companies using external data sources
    More reliable than keyword matching alone
    """
    
    def __init__(self):
        self.serper_key = os.getenv('SERPER_API_KEY')
        self.apollo_key = os.getenv('APOLLO_API_KEY')
    
    def validate_with_serper(
        self,
        company_name: str,
        website: str,
        icp_topic: str,
        target_industries: List[str]
    ) -> Dict:
        """
        Validate company using Serper web search
        
        Searches for: "[company_name] services" and "[company_name] about"
        Checks if results mention ICP keywords
        
        Returns:
            Dict with is_valid, confidence, matched_keywords, evidence
        """
        
        if not self.serper_key:
            logger.warning("⚠️ SERPER_API_KEY not configured")
            return {
                "is_valid": None,
                "confidence": 0.0,
                "source": "serper",
                "error": "API key not configured"
            }
        
        try:
            # Build validation queries
            queries = [
                f'"{company_name}" services products',
                f'site:{website} about solutions'
            ]
            
            all_results = []
            
            for query in queries:
                url = "https://google.serper.dev/search"
                payload = {"q": query, "num": 5}
                headers = {
                    'X-API-KEY': self.serper_key,
                    'Content-Type': 'application/json'
                }
                
                response = requests.post(url, headers=headers, json=payload, timeout=10)
                
                if response.status_code == 200:
                    data = response.json()
                    results = data.get('organic', [])
                    all_results.extend(results)
            
            # Analyze results
            matched_keywords = []
            evidence_snippets = []
            
            # Keywords to check
            icp_keywords = icp_topic.lower().split() + [ind.lower() for ind in target_industries]
            
            for result in all_results:
                snippet = result.get('snippet', '').lower()
                title = result.get('title', '').lower()
                full_text = f"{title} {snippet}"
                
                for keyword in icp_keywords:
                    if keyword in full_text:
                        matched_keywords.append(keyword)
                        evidence_snippets.append(snippet[:150])
            
            # Calculate confidence
            unique_matches = len(set(matched_keywords))
            confidence = min(unique_matches / len(icp_keywords), 1.0) if icp_keywords else 0.0
            
            is_valid = confidence >= 0.5  # At least 50% of ICP keywords mentioned
            
            logger.info(f"   🔍 Serper validation: {company_name} - {confidence:.2f} confidence")
            
            return {
                "is_valid": is_valid,
                "confidence": round(confidence, 2),
                "source": "serper",
                "matched_keywords": list(set(matched_keywords))[:5],
                "evidence": evidence_snippets[:2],
                "method": "web_search"
            }
            
        except Exception as e:
            logger.error(f"   ❌ Serper validation failed: {e}")
            return {
                "is_valid": None,
                "confidence": 0.0,
                "source": "serper",
                "error": str(e)
            }
    
    def validate_with_apollo(
        self,
        company_domain: str,
        target_industries: List[str]
    ) -> Dict:
        """
        Validate company using Apollo organization search
        
        Gets company industry tags from Apollo database
        Compares with target industries
        
        Returns:
            Dict with is_valid, confidence, apollo_industries
        """
        
        if not self.apollo_key:
            logger.warning("⚠️ APOLLO_API_KEY not configured")
            return {
                "is_valid": None,
                "confidence": 0.0,
                "source": "apollo",
                "error": "API key not configured"
            }
        
        try:
            # Clean domain
            domain = company_domain.replace('https://', '').replace('http://', '').replace('www.', '').split('/')[0]
            
            url = "https://api.apollo.io/v1/organizations/enrich"
            headers = {
                "Content-Type": "application/json",
                "Cache-Control": "no-cache",
                "X-Api-Key": self.apollo_key
            }
            payload = {"domain": domain}
            
            response = requests.post(url, headers=headers, json=payload, timeout=15)
            
            if response.status_code == 200:
                data = response.json()
                org = data.get('organization', {})
                
                apollo_industry = org.get('industry', '').lower()
                apollo_keywords = org.get('keywords', [])
                apollo_description = org.get('short_description', '').lower()
                
                # Check matches
                matched = []
                for target_ind in target_industries:
                    target_lower = target_ind.lower()
                    
                    if target_lower in apollo_industry:
                        matched.append(target_ind)
                    elif any(target_lower in kw.lower() for kw in apollo_keywords):
                        matched.append(target_ind)
                    elif target_lower in apollo_description:
                        matched.append(target_ind)
                
                confidence = len(matched) / len(target_industries) if target_industries else 0.0
                is_valid = confidence >= 0.5
                
                logger.info(f"   🔍 Apollo validation: {domain} - {confidence:.2f} confidence")
                
                return {
                    "is_valid": is_valid,
                    "confidence": round(confidence, 2),
                    "source": "apollo",
                    "apollo_industry": apollo_industry,
                    "apollo_keywords": apollo_keywords[:5],
                    "matched_industries": matched,
                    "method": "database_lookup"
                }
            
            else:
                logger.debug(f"   ⚠️ Apollo enrichment failed: HTTP {response.status_code}")
                return {
                    "is_valid": None,
                    "confidence": 0.0,
                    "source": "apollo",
                    "error": f"HTTP {response.status_code}"
                }
                
        except Exception as e:
            logger.error(f"   ❌ Apollo validation failed: {e}")
            return {
                "is_valid": None,
                "confidence": 0.0,
                "source": "apollo",
                "error": str(e)
            }
    
    def comprehensive_validation(
        self,
        company_name: str,
        website: str,
        icp_topic: str,
        target_industries: List[str],
        min_confidence: float = 0.5
    ) -> Dict:
        """
        Run comprehensive validation using multiple sources
        
        Priority:
        1. Apollo (fastest, most accurate)
        2. Serper (slower but checks actual web presence)
        
        Returns:
            Dict with is_valid, confidence, validation_results
        """
        
        logger.info(f"\n🔍 Validating: {company_name}")
        
        results = []
        
        # Try Apollo first (faster)
        apollo_result = self.validate_with_apollo(website, target_industries)
        if apollo_result.get('is_valid') is not None:
            results.append(apollo_result)
            logger.info(f"   ✅ Apollo: {apollo_result['confidence']:.2f}")
        
        # If Apollo is inconclusive, try Serper
        if not results or apollo_result.get('confidence', 0) < 0.6:
            serper_result = self.validate_with_serper(company_name, website, icp_topic, target_industries)
            if serper_result.get('is_valid') is not None:
                results.append(serper_result)
                logger.info(f"   ✅ Serper: {serper_result['confidence']:.2f}")
        
        # Calculate consensus
        if not results:
            return {
                "is_valid": False,
                "confidence": 0.0,
                "reason": "No validation sources available",
                "validation_results": []
            }
        
        # Average confidence from all sources
        avg_confidence = sum(r['confidence'] for r in results) / len(results)
        is_valid = avg_confidence >= min_confidence
        
        return {
            "is_valid": is_valid,
            "confidence": round(avg_confidence, 2),
            "validation_count": len(results),
            "validation_results": results,
            "reason": f"{'✅ Validated' if is_valid else '❌ Not validated'} by {len(results)} source(s)"
        }


# Test
if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format='%(message)s')
    
    validator = ExternalCompanyValidator()
    
    # Test company
    result = validator.comprehensive_validation(
        company_name="DigLvate",
        website="https://diglvate.com/",
        icp_topic="ai automation",
        target_industries=["digital marketing"],
        min_confidence=0.5
    )
    
    print("\n" + "="*80)
    print("EXTERNAL VALIDATION RESULT")
    print("="*80)
    print(f"Company: DigLvate")
    print(f"Is Valid: {result['is_valid']}")
    print(f"Confidence: {result['confidence']}")
    print(f"Reason: {result['reason']}")
    print(f"\nValidation Sources: {result['validation_count']}")
    
    for val_result in result['validation_results']:
        print(f"\n{val_result['source'].upper()}:")
        print(f"  Confidence: {val_result['confidence']}")
        if 'matched_industries' in val_result:
            print(f"  Matched: {val_result['matched_industries']}")
        if 'evidence' in val_result:
            print(f"  Evidence: {val_result['evidence'][:1]}")
