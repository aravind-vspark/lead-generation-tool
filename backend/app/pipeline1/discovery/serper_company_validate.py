"""
Serper Company Validation Layer
Validates account candidates found by Serper/SerpAPI search.
"""

import os
import requests
import logging
import re
from typing import Dict, Optional
from pathlib import Path
import json
from dotenv import load_dotenv

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[4]
load_dotenv(REPO_ROOT / ".env")

SERPER_API_KEY = os.getenv("SERPER_API_KEY")
SERPER_CACHE_FILE = Path(__file__).parent / "serper_validation_cache.json"

# Module-level flag to track if Serper API has credits
_serper_credits_exhausted = False


def _load_cache() -> Dict:
    if not SERPER_CACHE_FILE.exists():
        return {}
    try:
        return json.loads(SERPER_CACHE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_cache(cache: Dict):
    try:
        SERPER_CACHE_FILE.write_text(json.dumps(cache, indent=2), encoding="utf-8")
    except Exception as exc:
        logger.debug(f"Failed to write Serper validation cache: {exc}")


def _cache_get(namespace: str, key: str):
    return _load_cache().get(namespace, {}).get(key)


def _cache_set(namespace: str, key: str, value):
    cache = _load_cache()
    cache.setdefault(namespace, {})[key] = value
    _save_cache(cache)


def _is_linkedin_url(url: str) -> bool:
    """Check if a URL is a LinkedIn URL (not a real company website)."""
    if not url:
        return False
    return 'linkedin.com' in url.lower()


def _search_company_website(company_name: str) -> Optional[str]:
    """
    Search for a company's actual website domain using Serper.
    Returns the domain (e.g., 'millardmfg.com') or None.
    """
    global _serper_credits_exhausted
    if not SERPER_API_KEY or not company_name or _serper_credits_exhausted:
        return None

    cache_key = company_name.lower().strip()
    cached = _cache_get("company_website", cache_key)
    if cached is not None:
        return cached.get("value") if isinstance(cached, dict) else cached
    
    # For short names, add context to avoid ambiguous results
    if len(company_name) <= 5:
        query = f'"{company_name}" company official website'
    else:
        query = f'{company_name} official website'
    
    try:
        response = requests.post(
            "https://google.serper.dev/search",
            headers={
                "X-API-KEY": SERPER_API_KEY,
                "Content-Type": "application/json"
            },
            json={"q": query, "num": 5},
            timeout=10
        )
        
        if response.status_code != 200:
            # Detect credit exhaustion
            try:
                err_msg = response.json().get('message', '').lower()
            except Exception:
                err_msg = ''
            if 'credit' in err_msg or 'quota' in err_msg:
                _serper_credits_exhausted = True
            return None
        
        data = response.json()
        organic = data.get("organic", [])
        
        # Domains to skip (not real company websites)
        skip_domains = [
            'linkedin.com', 'facebook.com', 'twitter.com', 'instagram.com',
            'youtube.com', 'wikipedia.org', 'crunchbase.com', 'glassdoor.com',
            'indeed.com', 'zoominfo.com', 'bloomberg.com', 'reuters.com',
            'yelp.com', 'bbb.org', 'dnb.com', 'reddit.com', 'medium.com',
            'tiktok.com', 'pinterest.com'
        ]
        
        for result in organic:
            link = result.get("link", "")
            if not link:
                continue
            
            from urllib.parse import urlparse
            parsed = urlparse(link)
            domain = parsed.netloc.lower().replace('www.', '')
            
            if not domain:
                continue
            
            # Skip social media and directory sites
            if any(skip in domain for skip in skip_domains):
                continue
            
            # Check if company name appears in title or domain (basic relevance check)
            title = result.get("title", "").lower()
            company_lower = company_name.lower()
            # Accept if company name appears in title, or domain contains part of company name
            company_words = [w for w in company_lower.split() if len(w) > 2]
            domain_match = any(word in domain for word in company_words)
            title_match = any(word in title for word in company_words)
            
            if domain_match or title_match:
                logger.info(f"🌐 Found website for {company_name}: {domain}")
                _cache_set("company_website", cache_key, {"value": domain})
                return domain
        
        logger.debug(f"No website found for {company_name}")
        _cache_set("company_website", cache_key, {"value": None})
        return None
        
    except Exception as e:
        logger.debug(f"Website search error for {company_name}: {e}")
        return None


def search_company_website(company_name: str) -> Optional[str]:
    """Public wrapper for fallback validation when a LinkedIn company page is unavailable."""
    return _search_company_website(company_name)


# Sentinel value indicating Serper API is unavailable (no credits, auth error, etc.)
SERPER_UNAVAILABLE = "__SERPER_UNAVAILABLE__"


def validate_company_linkedin(company_name: str, expected_website: str = None) -> Optional[str]:
    """
    Validate company exists and get LinkedIn URL via Serper.
    Also returns company website domain for email validation.
    
    Returns:
        Tuple of (linkedin_url, website_domain) or (None, None) if not found
        Returns (SERPER_UNAVAILABLE, SERPER_UNAVAILABLE) if Serper API has no credits/is down
    """
    if not company_name:
        return None, None
    
    global _serper_credits_exhausted
    if _serper_credits_exhausted:
        logger.warning(f"⚠️ Serper credits exhausted — skipping validation for {company_name}")
        return SERPER_UNAVAILABLE, SERPER_UNAVAILABLE
    
    # If expected_website is a LinkedIn URL, treat it as no website
    if expected_website and _is_linkedin_url(expected_website):
        expected_website = None

    cache_key = json.dumps({
        "company_name": company_name.lower().strip(),
        "expected_website": (expected_website or "").lower().strip()
    }, sort_keys=True)
    cached = _cache_get("company_linkedin", cache_key)
    if cached is not None:
        return tuple(cached)
    
    # Search for company LinkedIn page
    query = f'"{company_name}" site:linkedin.com/company'
    
    try:
        response = requests.post(
            "https://google.serper.dev/search",
            headers={
                "X-API-KEY": SERPER_API_KEY,
                "Content-Type": "application/json"
            },
            json={"q": query, "num": 3},
            timeout=10
        )
        
        if response.status_code != 200:
            # Check if it's a credit/auth issue vs a real search failure
            try:
                err_body = response.json()
                err_msg = err_body.get('message', '').lower()
            except Exception:
                err_msg = ''
            
            if 'credit' in err_msg or 'quota' in err_msg or response.status_code in (401, 403):
                logger.warning(f"⚠️ Serper API unavailable (no credits/auth): {response.status_code}")
                _serper_credits_exhausted = True
                return SERPER_UNAVAILABLE, SERPER_UNAVAILABLE
            
            logger.warning(f"Serper validation failed with status {response.status_code}")
            return None, None
        
        data = response.json()
        organic = data.get("organic", [])
        
        if not organic:
            logger.warning(f"No LinkedIn found for: {company_name}")
            _cache_set("company_linkedin", cache_key, [None, None])
            return None, None  
        
        # Find best match
        for result in organic[:3]:
            link = result.get("link", "")
            title = result.get("title", "")
            
            # Must be a LinkedIn company page
            if "linkedin.com/company/" not in link:
                continue
            
            # Extract company slug and compare with name
            company_slug = link.split("/company/")[1].split("/")[0].split("?")[0]
            slug_name = company_slug.replace("-", " ").lower()
            search_name = company_name.lower()
            
            # Fuzzy match: slug should contain most of company name
            if search_name in slug_name or slug_name in search_name or search_name in title.lower():
                # Extract website domain
                website_domain = expected_website
                
                # Try to extract from snippet
                snippet = result.get("snippet", "")
                if not website_domain and snippet:
                    domains = re.findall(r'([a-zA-Z0-9-]+\.[a-z]{2,6})', snippet)
                    for d in domains:
                        if not _is_linkedin_url(d) and d not in ['facebook.com', 'twitter.com']:
                            website_domain = d
                            break
                
                # If still no website, do a dedicated website search
                if not website_domain:
                    website_domain = _search_company_website(company_name)
                
                logger.info(f"✅ LinkedIn validated for {company_name}: {link} (website: {website_domain or 'not found'})")
                _cache_set("company_linkedin", cache_key, [link, website_domain])
                return link, website_domain
        
        # No good match found
        logger.warning(f"Company name mismatch: {company_name} vs {organic[0].get('title', '')}")
        _cache_set("company_linkedin", cache_key, [None, None])
        return None, None
        
    except Exception as e:
        logger.error(f"LinkedIn validation error for {company_name}: {e}")
        return None, None


def validate_company_exists(company_name: str, industry: str = None) -> Dict:
    """
    Comprehensive company validation using web search
    
    Args:
        company_name: Company name to validate
        industry: Expected industry (optional)
        
    Returns:
        Dict with validation results, confidence, and found data
    """
    
    if not SERPER_API_KEY:
        return {
            "is_valid": False,
            "confidence": 0.0,
            "error": "SERPER_API_KEY not configured"
        }
    
    # Search for company + industry
    query = f'"{company_name}"'
    if industry:
        query += f" {industry}"
    
    try:
        response = requests.post(
            "https://google.serper.dev/search",
            headers={
                "X-API-KEY": SERPER_API_KEY,
                "Content-Type": "application/json"
            },
            json={"q": query, "num": 10},
            timeout=10
        )
        
        if response.status_code != 200:
            return {
                "is_valid": False,
                "confidence": 0.0,
                "error": f"Serper API error: {response.status_code}"
            }
        
        data = response.json()
        organic_results = data.get("organic", [])
        
        if not organic_results:
            return {
                "is_valid": False,
                "confidence": 0.0,
                "reason": "No search results found"
            }
        
        # Analyze results for validation signals
        validation_signals = {
            "has_official_website": False,
            "has_linkedin": False,
            "has_news_mentions": False,
            "industry_match": False,
            "result_count": len(organic_results)
        }
        
        for result in organic_results:
            link = result.get("link", "").lower()
            title = result.get("title", "").lower()
            snippet = result.get("snippet", "").lower()
            
            # Check for official website (not aggregator sites)
            if not any(domain in link for domain in ["linkedin", "crunchbase", "wikipedia", "indeed", "glassdoor"]):
                validation_signals["has_official_website"] = True
            
            # Check for LinkedIn
            if "linkedin.com/company" in link:
                validation_signals["has_linkedin"] = True
            
            # Check for news mentions
            if any(news in link for news in ["news", "article", "press", "techcrunch", "forbes"]):
                validation_signals["has_news_mentions"] = True
            
            # Check industry match
            if industry and industry.lower() in (title + snippet):
                validation_signals["industry_match"] = True
        
        # Calculate confidence based on signals
        confidence = 0.0
        
        if validation_signals["has_official_website"]:
            confidence += 0.30
        if validation_signals["has_linkedin"]:
            confidence += 0.35
        if validation_signals["has_news_mentions"]:
            confidence += 0.15
        if validation_signals["industry_match"]:
            confidence += 0.20
        
        # Result count factor
        if validation_signals["result_count"] >= 5:
            confidence += 0.05
        
        # Cap at 0.95
        confidence = min(confidence, 0.95)
        
        is_valid = confidence >= 0.50  # Minimum 50% confidence to validate
        
        return {
            "is_valid": is_valid,
            "confidence": round(confidence, 2),
            "signals": validation_signals,
            "top_result": {
                "title": organic_results[0].get("title"),
                "link": organic_results[0].get("link"),
                "snippet": organic_results[0].get("snippet")
            }
        }
    
    except Exception as e:
        logger.error(f"Company validation failed for {company_name}: {e}")
        return {
            "is_valid": False,
            "confidence": 0.0,
            "error": str(e)
        }


# Test
if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO)
    
    # Get test companies from command line or interactive input
    if len(sys.argv) > 1:
        # Command line format: python file.py "Company Name" "website.com" "Industry"
        test_companies = [(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None)]
    else:
        print("\n🔍 Serper Company Validation Tool - Test Mode\n")
        company_name = input("Enter company name (required): ").strip()
        website = input("Enter website domain (e.g., 'microsoft.com'): ").strip()
        industry = input("Enter industry (optional, press Enter to skip): ").strip() or None
        test_companies = [(company_name, website, industry)]
    
    print("\n🔍 Validating Companies...\n")
    
    for company_name, website, industry in test_companies:
        print(f"Company: {company_name}")
        
        # Validate LinkedIn
        linkedin_url = validate_company_linkedin(company_name, website)
        print(f"  LinkedIn: {linkedin_url or '❌ Not found'}")
        
        # Comprehensive validation
        validation = validate_company_exists(company_name, industry)
        print(f"  Valid: {validation.get('is_valid')}")
        print(f"  Confidence: {validation.get('confidence', 0):.2f}")
        print()
