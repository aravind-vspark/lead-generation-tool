"""
Title Confidence Scoring
Weights decision maker titles by seniority and ICP match
"""

import re
import logging
from typing import List

logger = logging.getLogger(__name__)


# Title hierarchy and weights
TITLE_WEIGHTS = {
    # C-Suite (highest priority)
    "ceo": 1.0,
    "chief executive officer": 1.0,
    "founder": 1.0,
    "co-founder": 1.0,
    "cto": 0.95,
    "chief technology officer": 0.95,
    "cfo": 0.95,
    "chief financial officer": 0.95,
    "coo": 0.95,
    "chief operating officer": 0.95,
    "cmo": 0.90,
    "chief marketing officer": 0.90,
    "cro": 0.95,
    "chief revenue officer": 0.95,
    
    # VP Level
    "vp": 0.85,
    "vice president": 0.85,
    "svp": 0.88,
    "senior vice president": 0.88,
    "evp": 0.90,
    "executive vice president": 0.90,
    
    # Director Level
    "director": 0.75,
    "head of": 0.78,
    "senior director": 0.78,
    
    # Manager Level (lower priority)
    "manager": 0.60,
    "senior manager": 0.65,
    
    # Other
    "lead": 0.55,
    "principal": 0.70
}


def extract_title_keywords(title: str) -> List[str]:
    """Extract key terms from job title"""
    title_lower = title.lower()
    
    # Remove common noise words
    noise_words = ["the", "a", "an", "of", "for", "at", "in"]
    words = [w for w in title_lower.split() if w not in noise_words]
    
    return words


def title_confidence(title: str, icp_titles: List[str] = None) -> float:
    """
    Calculate title confidence score
    
    Args:
        title: Actual decision maker title
        icp_titles: List of target ICP titles (from user input/ICP config)
        
    Returns:
        Confidence score (0.0 to 1.0)
    """
    
    if not title:
        return 0.0
    
    # If no ICP titles provided, return error
    if not icp_titles:
        logger.warning("No ICP titles provided for title matching")
        return 0.5  # Default medium confidence
    
    title_lower = title.lower().strip()
    
    # Exact match with ICP titles (highest confidence)
    for icp_title in icp_titles:
        if title_lower == icp_title.lower().strip():
            logger.debug(f"Title exact match: {title} = 1.0")
            return 1.0
    
    # Check hierarchy weights
    max_weight = 0.0
    matched_key = None
    
    for key, weight in TITLE_WEIGHTS.items():
        if key in title_lower:
            if weight > max_weight:
                max_weight = weight
                matched_key = key
    
    # If we found a hierarchy match, check ICP relevance
    if max_weight > 0:
        # Boost if title contains ICP keywords
        for icp_title in icp_titles:
            icp_lower = icp_title.lower()
            
            # Check for partial match (e.g., "VP Sales" matches "VP")
            for icp_word in icp_lower.split():
                if icp_word in title_lower:
                    # Boost by 0.1 if ICP keyword found
                    max_weight = min(max_weight + 0.1, 1.0)
                    logger.debug(f"Title boosted: {title} ({matched_key}) = {max_weight:.2f}")
                    return round(max_weight, 2)
        
        logger.debug(f"Title match: {title} ({matched_key}) = {max_weight:.2f}")
        return round(max_weight, 2)
    
    # No hierarchy match - check if any ICP keywords are present
    title_words = extract_title_keywords(title)
    
    for icp_title in icp_titles:
        icp_words = extract_title_keywords(icp_title)
        
        # Count matching words
        matches = sum(1 for word in icp_words if word in title_words)
        
        if matches > 0:
            # Partial match confidence (0.5-0.7 range)
            partial_conf = 0.5 + (matches * 0.1)
            logger.debug(f"Title partial match: {title} = {partial_conf:.2f}")
            return round(min(partial_conf, 0.7), 2)
    
    # No match at all - very low confidence
    logger.debug(f"Title no match: {title} = 0.3")
    return 0.3


def validate_title(title: str) -> bool:
    """
    Validate that title looks legitimate (not placeholder/generated)
    
    Args:
        title: Job title to validate
        
    Returns:
        True if title passes validation
    """
    
    if not title or len(title.strip()) < 3:
        return False
    
    title_lower = title.lower().strip()
    
    # Reject placeholder patterns
    placeholder_patterns = [
        r"^(ceo|vp|director|manager|founder)\s*person$",  # "CEO Person"
        r"^person\s*\d+",                                  # "Person 1"
        r"^test\s",                                        # "Test Title"
        r"^sample\s",                                      # "Sample Title"
        r"^example\s",                                     # "Example Title"
        r"^n/?a$",                                         # "N/A"
        r"^unknown$",                                      # "Unknown"
        r"^\d+$"                                           # Just numbers
    ]
    
    for pattern in placeholder_patterns:
        if re.search(pattern, title_lower):
            logger.warning(f"Title validation failed: {title} matches pattern {pattern}")
            return False
    
    return True


def calculate_title_match_score(title: str, icp_titles: List[str]) -> dict:
    """
    Comprehensive title scoring with validation and explanation
    
    Args:
        title: Decision maker title
        icp_titles: List of target ICP titles
        
    Returns:
        Dict with score, validation status, and explanation
    """
    
    result = {
        "title": title,
        "is_valid": validate_title(title),
        "confidence_score": 0.0,
        "match_type": "no_match",
        "explanation": ""
    }
    
    if not result["is_valid"]:
        result["explanation"] = "Title failed validation (placeholder or invalid format)"
        return result
    
    # Calculate confidence
    score = title_confidence(title, icp_titles)
    result["confidence_score"] = score
    
    # Determine match type and explanation
    if score >= 0.95:
        result["match_type"] = "exact_icp_match"
        result["explanation"] = "Exact match with ICP title or C-suite equivalent"
    elif score >= 0.80:
        result["match_type"] = "high_seniority"
        result["explanation"] = "High seniority level matching ICP requirements"
    elif score >= 0.65:
        result["match_type"] = "mid_seniority"
        result["explanation"] = "Mid-level seniority with ICP relevance"
    elif score >= 0.50:
        result["match_type"] = "partial_match"
        result["explanation"] = "Partial match with ICP criteria"
    else:
        result["match_type"] = "low_match"
        result["explanation"] = "Low relevance to ICP titles"
    
    return result


# Test
if __name__ == "__main__":
    logging.basicConfig(level=logging.DEBUG)
    
    icp_titles = ["CEO", "Founder", "VP Sales", "Director of Sales"]
    
    test_titles = [
        "CEO",
        "Chief Executive Officer",
        "VP Sales",
        "VP of Marketing",
        "Director of Revenue Operations",
        "Senior Manager",
        "CEO Person",  # Should fail validation
        "Sales Representative",
        "Founder & CEO"
    ]
    
    print("\n📊 Title Confidence Scoring Test\n")
    print(f"ICP Titles: {', '.join(icp_titles)}\n")
    
    for title in test_titles:
        result = calculate_title_match_score(title, icp_titles)
        
        print(f"Title: {title}")
        print(f"  Valid: {result['is_valid']}")
        print(f"  Score: {result['confidence_score']:.2f}")
        print(f"  Match: {result['match_type']}")
        print(f"  Reason: {result['explanation']}")
        print()
