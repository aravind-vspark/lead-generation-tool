"""
Company Confidence Scoring
Scores companies based on buying signal strength
"""

import re
import logging
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)


def company_confidence(signal_type: str, signal_description: str = "", icp_industries: List[str] = None) -> float:
    """
    Calculate company confidence score based on buying signal
    
    Args:
        signal_type: Type of signal (evaluation, pain, vendor_research, switching, implementation, hiring_relevant)
        signal_description: Description of the signal for additional context
        icp_industries: List of target ICP industries (from user input)
        
    Returns:
        Confidence score (0.0 to 1.0)
    """
    
    signal_type = (signal_type or "").lower().strip()
    signal_description = (signal_description or "").strip()

    if not signal_type or not signal_description:
        logger.debug("Company confidence: missing buying signal")
        return 0.0

    desc_lower = signal_description.lower()

    negative_patterns = [
        r"\balready using\b",
        r"\buses? (?:ai|automation|marketing automation|email automation)\b",
        r"\busing (?:ai|automation|marketing automation|email automation)\b",
        r"\bpowered by\b",
        r"\bcustomer story\b",
        r"\bcase study\b",
        r"\bimplemented\b",
        r"\bdeployed\b",
        r"\blaunched\b",
        r"\bwe help\b",
        r"\bour platform\b",
        r"\bour solution\b",
        r"\bagency\b",
        r"\bservice provider\b",
        r"\bemail marketing software\b",
        r"\bmarketing automation software\b",
        r"\bemail (?:and )?automation solution\b",
        r"\bautomation solution that\b",
        r"\bconnect, automate\b",
        r"\btakes your business\b",
        r"\bsell your vision\b",
        r"\bfree trial\b",
        r"\bfeatures\b",
        r"\bpricing\b",
        r"\btemplate\b",
        r"\brfp template\b",
        r"\brfx\b",
        r"\bprocurement automation\b",
        r"\bplatform for\b",
        r"\bsoftware for\b",
        r"\bhelps? (?:you|businesses|companies)\b",
        r"\bdirectory\b",
        r"\btop \d*\b",
        r"\bbest\b",
        r"\blist\b",
    ]
    if any(re.search(pattern, desc_lower) for pattern in negative_patterns):
        logger.debug(f"Company confidence rejected negative signal: {signal_description[:120]}")
        return 0.0

    # Base confidence by signal type
    base_scores = {
        "vendor_research": 0.58,    # Explicit buying process
        "evaluation": 0.52,         # Actively comparing or seeking solutions
        "switching": 0.50,          # Replacement/migration pain
        "pain": 0.46,               # Problem-aware
        "implementation": 0.42,     # Change event, may already be in motion
        "hiring_relevant": 0.38,    # Building capability around the topic
        "funding": 0.34,            # Useful trigger, not intent by itself
        "icp_fit": 0.30,            # Relevant account, no explicit public buying signal
        "assisted_icp_fit": 0.30,   # Backward-compatible assisted account signal
        "hiring": 0.30,             # Backward-compatible weak hiring signal
        "partnership": 0.20,        # Often already solved or vendor-side
        "expansion": 0.18,
        "general_interest": 0.0,
        "directory": 0.0,
        "industry_news": 0.0,
        "local_presence": 0.0,
    }
    
    base_score = base_scores.get(signal_type, 0.0)
    if base_score <= 0.0:
        return 0.0
    
    # Boost for strong signals in description
    boost = 0.0
    
    if signal_type in {"vendor_research", "evaluation"}:
        if any(term in desc_lower for term in ["rfp", "request for proposal", "vendor selection", "evaluating", "shortlist"]):
            boost += 0.10
        if any(term in desc_lower for term in ["recommend", "alternative", "compare", "looking for"]):
            boost += 0.06

    elif signal_type in {"pain", "switching"}:
        if any(term in desc_lower for term in ["manual", "inefficient", "struggling", "outgrown", "replace"]):
            boost += 0.08
        if any(term in desc_lower for term in ["scale", "bottleneck", "challenge"]):
            boost += 0.04

    elif signal_type in {"hiring_relevant", "hiring"}:
        if any(term in desc_lower for term in ["vp", "director", "head of", "manager"]):
            boost += 0.08
        if any(term in desc_lower for term in [
            "email automation",
            "marketing automation",
            "lifecycle",
            "crm",
            "sales automation",
            "sales development",
            "sales prospecting",
            "outbound",
            "revops",
            "revenue operations",
            "sdr",
        ]):
            boost += 0.06

    elif signal_type == "funding":
        if any(term in desc_lower for term in ["series a", "series b", "series c"]):
            boost += 0.06
        elif any(term in desc_lower for term in ["raised", "million", "funding round"]):
            boost += 0.03

    if any(term in desc_lower for term in ["this week", "this month", "recently", "just", "new", "2026"]):
        boost += 0.05
    
    # Cap at 0.95 (never 100% certain from signals alone)
    final_score = min(base_score + boost, 0.95)
    
    logger.debug(f"Company confidence: {signal_type} = {final_score:.2f} (base: {base_score}, boost: {boost})")
    
    return round(final_score, 2)


def validate_company_data(company: Dict) -> Dict:
    """
    Validate company data completeness and quality
    
    Args:
        company: Company dict with name, website, linkedin_url, etc.
        
    Returns:
        Dict with validation results and data_quality_score
    """
    
    validation = {
        "is_valid": True,
        "issues": [],
        "data_quality_score": 1.0
    }
    
    # Check required fields
    if not company.get("company_name"):
        validation["is_valid"] = False
        validation["issues"].append("Missing company name")
        validation["data_quality_score"] -= 0.5
    
    if not company.get("website"):
        validation["issues"].append("Missing website")
        validation["data_quality_score"] -= 0.2
    
    if not company.get("linkedin_url"):
        validation["issues"].append("Missing LinkedIn URL")
        validation["data_quality_score"] -= 0.3
    
    # Check data quality
    company_name = company.get("company_name", "")
    
    # Flag suspicious company names
    suspicious_patterns = [
        r"^company\s*\d+",  # "Company 1", "Company2"
        r"^sample",         # "Sample Company"
        r"^test",           # "Test Corp"
        r"^example",        # "Example Inc"
        r"^abc\s*\d+",      # "ABC 1"
        r"^demo"            # "Demo Company"
    ]
    
    for pattern in suspicious_patterns:
        if re.search(pattern, company_name, re.IGNORECASE):
            validation["is_valid"] = False
            validation["issues"].append(f"Suspicious company name pattern: {company_name}")
            validation["data_quality_score"] = 0.0
            break
    
    # Validate website format
    website = company.get("website", "")
    if website and not re.match(r'^(https?://)?[\w\-]+(\.[\w\-]+)+', website):
        validation["issues"].append("Invalid website format")
        validation["data_quality_score"] -= 0.15
    
    # Validate LinkedIn URL format
    linkedin_url = company.get("linkedin_url", "")
    if linkedin_url and "linkedin.com/company/" not in linkedin_url:
        validation["issues"].append("Invalid LinkedIn URL format")
        validation["data_quality_score"] -= 0.15
    
    # Cap at 0 minimum
    validation["data_quality_score"] = max(validation["data_quality_score"], 0.0)
    
    return validation


def calculate_final_company_score(company: Dict, icp_industries: List[str] = None) -> float:
    """
    Calculate final company score combining signal confidence and data quality
    
    Args:
        company: Company dict with signal_type, signal_description, etc.
        icp_industries: List of target ICP industries (from user input)
        
    Returns:
        Final company confidence score (0.0 to 1.0)
    """
    
    # Validate data first
    validation = validate_company_data(company)
    
    if not validation["is_valid"]:
        logger.warning(f"Company validation failed: {company.get('company_name')} - {validation['issues']}")
        return 0.0
    
    signal_type = (company.get("signal_type") or "").strip()
    signal_description = (company.get("signal_description") or "").strip()

    if not signal_type or not signal_description:
        logger.warning(f"Company missing buying signal: {company.get('company_name')}")
        return 0.0

    # Calculate signal confidence
    signal_conf = company_confidence(
        signal_type,
        signal_description,
        icp_industries=icp_industries
    )
    if signal_conf <= 0.0:
        return 0.0
    if signal_conf < 0.30:
        logger.warning(f"Company weak buying signal: {company.get('company_name')} - {signal_type} ({signal_conf:.2f})")
        return 0.0
    
    # Combine with data quality
    data_quality = validation["data_quality_score"]
    
    # Weighted combination (70% signal, 30% data quality)
    final_score = (signal_conf * 0.7) + (data_quality * 0.3)
    
    return round(final_score, 2)


# Test
if __name__ == "__main__":
    logging.basicConfig(level=logging.DEBUG)
    
    # Test cases
    test_companies = [
        {
            "company_name": "Acme Manufacturing",
            "website": "acme.com",
            "linkedin_url": "https://linkedin.com/company/acme-manufacturing",
            "signal_type": "funding",
            "signal_description": "Raised $5M Series A this month to expand operations"
        },
        {
            "company_name": "Sample Company 1",  # Should be rejected
            "website": "test.com",
            "linkedin_url": "https://linkedin.com/company/test",
            "signal_type": "hiring",
            "signal_description": ""
        },
        {
            "company_name": "TechCorp Inc",
            "website": "techcorp.io",
            "linkedin_url": "https://linkedin.com/company/techcorp",
            "signal_type": "partnership",
            "signal_description": "Announced partnership with Microsoft for digital transformation"
        }
    ]
    
    print("\n🏢 Company Confidence Scoring Test\n")
    
    for company in test_companies:
        score = calculate_final_company_score(company)
        validation = validate_company_data(company)
        
        print(f"Company: {company['company_name']}")
        print(f"  Signal: {company['signal_type']}")
        print(f"  Valid: {validation['is_valid']}")
        print(f"  Score: {score:.2f}")
        print(f"  Issues: {validation['issues'] if validation['issues'] else 'None'}")
        print()
