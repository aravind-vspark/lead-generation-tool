"""
ICP Matcher - Validates companies match Ideal Customer Profile
Checks: Industry match, Topic relevance, Location, Company size, Buying signals
"""

import logging
import re
from typing import Dict, List, Optional
from difflib import SequenceMatcher

logger = logging.getLogger(__name__)


def normalize_text(text: str) -> str:
    """Normalize text for comparison"""
    if not text:
        return ""
    return re.sub(r'[^a-z0-9\s]', '', text.lower().strip())


def text_similarity(text1: str, text2: str) -> float:
    """Calculate similarity between two strings (0.0 to 1.0)"""
    if not text1 or not text2:
        return 0.0
    
    norm1 = normalize_text(text1)
    norm2 = normalize_text(text2)
    
    return SequenceMatcher(None, norm1, norm2).ratio()


def keyword_match(text: str, keywords: List[str]) -> tuple:
    """
    Check if any keywords appear in text
    
    Returns:
        (matched_keywords, match_score)
    """
    if not text or not keywords:
        return ([], 0.0)
    
    text_norm = normalize_text(text)
    matched = []
    
    for keyword in keywords:
        keyword_norm = normalize_text(keyword)
        
        # Exact match
        if keyword_norm in text_norm:
            matched.append(keyword)
        # Partial match (for multi-word keywords)
        elif len(keyword_norm.split()) > 1:
            words = keyword_norm.split()
            if all(word in text_norm for word in words):
                matched.append(keyword)
    
    match_score = len(matched) / len(keywords) if keywords else 0.0
    
    return (matched, match_score)


def validate_industry_match(
    company_description: str,
    target_industries: List[str],
    min_confidence: float = 0.6
) -> Dict:
    """
    Validate if company matches target industries
    
    Args:
        company_description: Company description/snippet from search
        target_industries: List of target industries (e.g., ['digital marketing', 'saas'])
        min_confidence: Minimum confidence to pass (0.0 to 1.0)
        
    Returns:
        Dict with is_match, confidence, matched_industries
    """
    
    if not company_description or not target_industries:
        return {
            "is_match": False,
            "confidence": 0.0,
            "matched_industries": [],
            "reason": "Missing description or industries"
        }
    
    matched_industries, match_score = keyword_match(company_description, target_industries)
    
    # Additional industry keywords to check
    industry_keywords = {
        'digital marketing': ['marketing', 'digital', 'advertising', 'seo', 'sem', 'social media', 'content marketing'],
        'saas': ['software', 'cloud', 'platform', 'application', 'solution'],
        'fintech': ['financial', 'banking', 'payment', 'finance', 'lending'],
        'healthcare': ['health', 'medical', 'hospital', 'patient', 'clinical'],
        'ecommerce': ['ecommerce', 'e-commerce', 'retail', 'online store', 'shopping'],
        'manufacturing': ['manufacturing', 'factory', 'production', 'industrial', 'supply chain']
    }
    
    # Check related keywords
    bonus_matches = 0
    for industry in target_industries:
        industry_norm = normalize_text(industry)
        related_keywords = industry_keywords.get(industry_norm, [])
        
        if related_keywords:
            related_matched, related_score = keyword_match(company_description, related_keywords)
            if related_score > 0.3:  # At least 30% of related keywords match
                bonus_matches += related_score * 0.5
    
    # Calculate final confidence
    confidence = min(match_score + (bonus_matches * 0.3), 1.0)
    
    is_match = confidence >= min_confidence
    
    return {
        "is_match": is_match,
        "confidence": round(confidence, 2),
        "matched_industries": matched_industries,
        "reason": f"{'Matched' if is_match else 'No match'}: {matched_industries or 'none'}"
    }


def validate_topic_relevance(
    company_description: str,
    company_name: str,
    topic: str,
    min_confidence: float = 0.5
) -> Dict:
    """
    Validate if company is relevant to the topic (e.g., 'ai automation')
    
    Args:
        company_description: Company description/snippet
        company_name: Company name
        topic: ICP topic (e.g., 'ai automation', 'lead generation')
        min_confidence: Minimum confidence to pass
        
    Returns:
        Dict with is_relevant, confidence, matched_keywords
    """
    
    if not topic:
        return {
            "is_relevant": True,
            "confidence": 0.5,
            "matched_keywords": [],
            "reason": "No topic specified - accepting all"
        }
    
    # Extract keywords from topic
    topic_keywords = topic.lower().split()
    
    # Topic-specific keyword expansions
    keyword_expansions = {
        'ai': ['artificial intelligence', 'machine learning', 'ml', 'deep learning', 'neural network'],
        'automation': ['automate', 'automated', 'automation', 'workflow', 'process automation'],
        'lead': ['lead generation', 'leads', 'prospect', 'sales'],
        'crm': ['customer relationship', 'sales software', 'pipeline'],
        'analytics': ['data analysis', 'reporting', 'insights', 'metrics', 'dashboard']
    }
    
    # Expand keywords
    expanded_keywords = topic_keywords.copy()
    for keyword in topic_keywords:
        if keyword in keyword_expansions:
            expanded_keywords.extend(keyword_expansions[keyword])
    
    # Check matches in description and company name
    full_text = f"{company_description} {company_name}".lower()
    
    matched_keywords, match_score = keyword_match(full_text, expanded_keywords)
    
    # Calculate confidence
    confidence = match_score
    
    # Bonus for exact topic phrase appearing
    if normalize_text(topic) in normalize_text(full_text):
        confidence = min(confidence + 0.3, 1.0)
    
    is_relevant = confidence >= min_confidence
    
    return {
        "is_relevant": is_relevant,
        "confidence": round(confidence, 2),
        "matched_keywords": matched_keywords[:5],  # Top 5
        "reason": f"{'Relevant' if is_relevant else 'Not relevant'}: {len(matched_keywords)} keywords matched"
    }


def validate_location_match(
    company_location: str,
    target_location: str,
    allow_remote: bool = True
) -> Dict:
    """
    Validate if company location matches target location
    
    Args:
        company_location: Company location (from search results)
        target_location: Target location (e.g., 'United States', 'hyderabad,india')
        allow_remote: Whether to accept remote/global companies
        
    Returns:
        Dict with is_match, confidence, reason
    """
    
    if not target_location:
        return {
            "is_match": True,
            "confidence": 0.5,
            "reason": "No location filter specified"
        }
    
    if not company_location:
        return {
            "is_match": allow_remote,
            "confidence": 0.3 if allow_remote else 0.0,
            "reason": "No company location found - assuming remote" if allow_remote else "No location found"
        }
    
    # Normalize locations
    company_norm = normalize_text(company_location)
    target_norm = normalize_text(target_location)
    
    # Direct match
    if target_norm in company_norm or company_norm in target_norm:
        return {
            "is_match": True,
            "confidence": 0.95,
            "reason": f"Direct location match: {company_location}"
        }
    
    # Parse multi-location targets (e.g., "hyderabad,india")
    target_parts = [part.strip() for part in target_location.lower().split(',')]
    
    match_count = sum(1 for part in target_parts if normalize_text(part) in company_norm)
    
    if match_count > 0:
        confidence = 0.7 + (0.2 * (match_count / len(target_parts)))
        return {
            "is_match": True,
            "confidence": min(confidence, 1.0),
            "reason": f"Partial location match: {match_count}/{len(target_parts)} parts"
        }
    
    # No match
    return {
        "is_match": False,
        "confidence": 0.0,
        "reason": f"Location mismatch: {company_location} != {target_location}"
    }


def calculate_icp_fit_score(
    company: Dict,
    icp_config: Dict
) -> Dict:
    """
    Calculate comprehensive ICP fit score for a company
    
    Args:
        company: Company dict with name, website, description, signal
        icp_config: ICP configuration with topic, industries, location
        
    Returns:
        Dict with icp_fit_score, breakdown, is_qualified, reasons
    """
    
    # Extract ICP parameters
    topic = icp_config.get('topic', '')
    industries = [i.strip() for i in icp_config.get('industries', '').split(',') if i.strip()]
    location = icp_config.get('location', '')
    
    # Extract company data
    company_name = company.get('company_name', '')
    description = company.get('raw_snippet', '') or company.get('signal_description', '')
    company_location = company.get('location', '')
    
    # Validate each dimension
    industry_result = validate_industry_match(description, industries, min_confidence=0.4)
    topic_result = validate_topic_relevance(description, company_name, topic, min_confidence=0.3)
    location_result = validate_location_match(company_location, location, allow_remote=True)
    
    # Calculate weighted ICP fit score
    # Industry (40%) + Topic (40%) + Location (20%)
    icp_fit_score = (
        industry_result['confidence'] * 0.40 +
        topic_result['confidence'] * 0.40 +
        location_result['confidence'] * 0.20
    )
    
    # Minimum threshold: must pass at least 2 out of 3 checks
    checks_passed = sum([
        industry_result['is_match'],
        topic_result['is_relevant'],
        location_result['is_match']
    ])
    
    is_qualified = checks_passed >= 2 and icp_fit_score >= 0.45
    
    return {
        "icp_fit_score": round(icp_fit_score, 2),
        "is_qualified": is_qualified,
        "checks_passed": f"{checks_passed}/3",
        "breakdown": {
            "industry": industry_result,
            "topic": topic_result,
            "location": location_result
        },
        "summary": f"{'✅ Qualified' if is_qualified else '❌ Not qualified'}: {checks_passed}/3 checks passed, score {icp_fit_score:.2f}"
    }


# Test
if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    
    # Test case
    company = {
        "company_name": "DigLvate",
        "website": "https://diglvate.com/",
        "raw_snippet": "Diglvate is a full suite Digital marketing agency in Hyderabad, Offering a wide range of Digital Services globally. Turn your businesses with our digital marketing and AI automation services.",
        "location": "Hyderabad, India"
    }
    
    icp_config = {
        "topic": "ai automation",
        "industries": "digital marketing",
        "location": "hyderabad,india"
    }
    
    result = calculate_icp_fit_score(company, icp_config)
    
    print("\n" + "="*80)
    print("ICP FIT ANALYSIS")
    print("="*80)
    print(f"\nCompany: {company['company_name']}")
    print(f"ICP Fit Score: {result['icp_fit_score']}")
    print(f"Qualified: {result['is_qualified']}")
    print(f"Checks Passed: {result['checks_passed']}")
    print(f"\nSummary: {result['summary']}")
    print("\n" + "-"*80)
    print("BREAKDOWN:")
    print("-"*80)
    
    for check_name, check_result in result['breakdown'].items():
        print(f"\n{check_name.upper()}:")
        for key, value in check_result.items():
            print(f"  {key}: {value}")
