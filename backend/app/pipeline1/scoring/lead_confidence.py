"""
Lead Confidence Scoring
Cross-signal correlation for final lead quality score
"""

import logging
import re
from typing import Dict

logger = logging.getLogger(__name__)


GENERIC_EMAIL_LOCAL_PARTS = {
    "admin",
    "careers",
    "contact",
    "hello",
    "help",
    "hr",
    "info",
    "jobs",
    "mail",
    "marketing",
    "office",
    "recruiting",
    "sales",
    "support",
    "team",
}


def _person_name_tokens(name: str) -> list:
    """Return name tokens usable for person/email ownership checks."""
    return [
        token
        for token in re.findall(r"[a-z]+", (name or "").lower())
        if token not in {"mr", "mrs", "ms", "dr", "prof"} and len(token) >= 2
    ]


def email_matches_person_name(name: str, email: str) -> bool:
    """Check that a person-specific email appears to belong to the named lead."""
    if not name or not email or "@" not in email:
        return False

    local_part = email.split("@", 1)[0].lower()
    normalized_local = re.sub(r"[^a-z0-9]+", "", local_part)
    local_tokens = [
        token for token in re.findall(r"[a-z]+", local_part)
        if token not in GENERIC_EMAIL_LOCAL_PARTS
    ]
    if local_part in GENERIC_EMAIL_LOCAL_PARTS or normalized_local in GENERIC_EMAIL_LOCAL_PARTS:
        return False

    name_tokens = _person_name_tokens(name)
    if not name_tokens or not normalized_local:
        return False

    significant_name_tokens = [token for token in name_tokens if len(token) >= 3]
    if any(token in normalized_local for token in significant_name_tokens):
        return True
    if any(token in "".join(name_tokens) for token in local_tokens if len(token) >= 3):
        return True

    first = significant_name_tokens[0] if significant_name_tokens else name_tokens[0]
    last = significant_name_tokens[-1] if len(significant_name_tokens) > 1 else ""
    if last:
        accepted_initial_patterns = {
            f"{first[0]}{last}",
            f"{first}{last[0]}",
            f"{first[0]}{last[0]}",
        }
        if normalized_local in accepted_initial_patterns:
            return True

    return False


def lead_confidence(
    company_conf: float,
    title_conf: float,
    has_email: bool,
    email_source: str = "unknown",
    has_linkedin: bool = True,
    has_phone: bool = False,
    email_verified: bool = False
) -> float:
    """
    Calculate final lead confidence score
    
    Args:
        company_conf: Company confidence score (0.0 to 1.0)
        title_conf: Title confidence score (0.0 to 1.0)
        has_email: Whether lead has email address
        email_source: Source of email (apollo_verified, apollo_direct, phantombuster, web_scraping, unknown)
        has_linkedin: Whether lead has LinkedIn URL
        has_phone: Whether lead has phone number
        email_verified: Whether email domain matches company domain
        
    Returns:
        Final lead confidence score (0.0 to 1.0)
    """
    
    # Detect if Apollo verified with domain match (highest quality signal)
    is_apollo_verified = ("apollo" in email_source.lower() and email_verified) or email_source == "apollo_verified"
    
    # Base score: weighted combination of company and title confidence
    # For Apollo-verified: Company (30%) + Title (30%) + Data quality (40%)
    # For others: Company (35%) + Title (35%) + Data quality (30%)
    if is_apollo_verified and has_email:
        # Apollo verification gets MORE weight in data quality
        company_weight = 0.30
        title_weight = 0.30
        data_weight = 0.40  # Increased from 30%
    else:
        company_weight = 0.35
        title_weight = 0.35
        data_weight = 0.30
    
    base_score = (company_conf * company_weight) + (title_conf * title_weight)
    
    # Data quality score (out of 1.0)
    data_score = 0.0
    
    # Email presence and source quality (60% of data score for Apollo, 50% for others)
    if has_email:
        email_quality = {
            "apollo_verified": 1.0,    # Highest - Apollo People Match with domain validation
            "apollo_direct": 0.95,     # Very high - Apollo database search
            "apollo": 0.95,            # Legacy - treat as apollo_direct
            "apollo_people_match": 1.0, # New format - treat as verified
            "phantombuster": 0.85,     # High - scraped from LinkedIn
            "serper_linkedin": 0.75,   # Medium-high - web scraping
            "web_scraping": 0.70,      # Medium - found on web
            "unknown": 0.50            # Medium-low - source unknown
        }
        email_score = email_quality.get(email_source, 0.50)
        
        # MAJOR BONUS: Apollo email with domain verification
        if is_apollo_verified:
            email_score = 1.0  # Maximum quality
            company_conf = min(1.0, company_conf + 0.20)  # Boost company confidence
            data_score += email_score * 0.60  # Higher weight for Apollo
        else:
            # SMALL BONUS: Email domain verified
            if email_verified:
                email_score = min(1.0, email_score + 0.05)
                company_conf = min(1.0, company_conf + 0.10)
            data_score += email_score * 0.50
    else:
        # No email significantly reduces score
        data_score += 0.10
    
    # LinkedIn URL presence (25% of data score)
    if has_linkedin:
        data_score += 0.25
    else:
        data_score += 0.05  # Major penalty for no LinkedIn
    
    # Phone number bonus (15% of data score)
    if has_phone:
        data_score += 0.15
    else:
        data_score += 0.05
    
    # Combine base score with data quality
    final_score = (base_score * (1.0 - data_weight)) + (data_score * data_weight)
    
    # Cap between 0 and 1
    final_score = max(0.0, min(1.0, final_score))
    
    logger.debug(
        f"Lead confidence: company={company_conf:.2f}, title={title_conf:.2f}, "
        f"email={has_email}, source={email_source}, verified={email_verified} → {final_score:.2f}"
    )
    
    return round(final_score, 2)


def validate_lead_data(lead: Dict) -> Dict:
    """
    Validate lead data completeness and authenticity
    
    Args:
        lead: Lead dict with name, title, email, etc.
        
    Returns:
        Dict with validation results
    """
    
    validation = {
        "is_valid": True,
        "issues": [],
        "completeness_score": 1.0
    }
    
    # Required fields
    required_fields = ["name", "title", "company_name"]
    for field in required_fields:
        if not lead.get(field):
            validation["is_valid"] = False
            validation["issues"].append(f"Missing required field: {field}")
            validation["completeness_score"] -= 0.30
    
    # Check for placeholder/generated data patterns
    name = lead.get("name", "")
    if any(pattern in name.lower() for pattern in ["person", "example", "test", "sample", "n/a"]):
        validation["is_valid"] = False
        validation["issues"].append(f"Invalid name pattern: {name}")
    
    # Email validation
    email = lead.get("email", "")
    if email:
        if "@" not in email or "." not in email:
            validation["issues"].append("Invalid email format")
            validation["completeness_score"] -= 0.15
    else:
        validation["issues"].append("Missing email")
        validation["completeness_score"] -= 0.20
    
    # LinkedIn URL validation
    linkedin_url = lead.get("linkedin_url", "")
    if linkedin_url:
        if "linkedin.com/in/" not in linkedin_url:
            validation["issues"].append("Invalid LinkedIn URL format")
            validation["completeness_score"] -= 0.10
    else:
        validation["issues"].append("Missing LinkedIn URL")
        validation["completeness_score"] -= 0.15
    
    # Cap at 0 minimum
    validation["completeness_score"] = max(validation["completeness_score"], 0.0)
    
    return validation


def calculate_final_lead_score(lead: Dict, company_score: float, title_score: float) -> Dict:
    """
    Calculate comprehensive lead score with validation and tier classification
    
    Args:
        lead: Lead dict with all data
        company_score: Pre-calculated company confidence
        title_score: Pre-calculated title confidence
        
    Returns:
        Dict with final score, tier, and validation results
    """
    
    # Validate lead data
    validation = validate_lead_data(lead)
    
    if not validation["is_valid"]:
        logger.warning(f"Lead validation failed: {lead.get('name')} - {validation['issues']}")
        return {
            "lead": lead,
            "is_valid": False,
            "confidence_score": 0.0,
            "tier": "REJECTED",
            "validation_issues": validation["issues"],
            "should_send": False
        }
    
    # Detect email verification status
    email = lead.get("email", "")
    website = lead.get("website") or lead.get("company_domain", "")
    email_verified = False
    
    if email and website:
        # Check if email domain matches company domain
        try:
            email_domain = email.split('@')[1].lower()
            clean_domain = website.replace('https://', '').replace('http://', '').replace('www.', '').split('/')[0].lower()
            
            # Extract base domains
            email_base = '.'.join(email_domain.split('.')[-2:]) if len(email_domain.split('.')) > 1 else email_domain
            company_base = '.'.join(clean_domain.split('.')[-2:]) if len(clean_domain.split('.')) > 1 else clean_domain
            
            email_verified = (email_base == company_base)
        except:
            pass
    
    # Detect Apollo source
    source = lead.get("source", "unknown")
    if "apollo" in source.lower() or lead.get("verified") is True:
        source = "apollo_verified"

    if email and website and source == "apollo_verified" and not email_verified:
        issue = f"Email domain mismatch: {email} does not match {website}"
        logger.warning(f"Lead rejected: {lead.get('name')} - {issue}")
        return {
            "lead": lead,
            "is_valid": False,
            "confidence_score": 0.0,
            "tier": "REJECTED",
            "validation_issues": validation["issues"] + [issue],
            "should_send": False
        }

    if email and lead.get("requires_person_email_match", True) and not email_matches_person_name(lead.get("name", ""), email):
        issue = f"Email/name mismatch: {email} does not appear to belong to {lead.get('name')}"
        logger.warning(f"Lead rejected: {lead.get('name')} - {issue}")
        return {
            "lead": lead,
            "is_valid": False,
            "confidence_score": 0.0,
            "tier": "REJECTED",
            "validation_issues": validation["issues"] + [issue],
            "should_send": False
        }
    
    # CRITICAL: Boost company confidence if email domain matches
    # This proves the person actually works at the company!
    adjusted_company_score = company_score
    if email_verified and email:
        # Apollo + email domain match = GOLD STANDARD proof
        is_apollo = "apollo" in source.lower()
        if is_apollo:
            # Apollo with domain verification - maximum boost
            adjusted_company_score = min(1.0, company_score + 0.40)
            logger.debug(f"   Apollo verified email: {email} - boosting company confidence {company_score:.2f} → {adjusted_company_score:.2f}")
        else:
            # Other sources with domain match - moderate boost  
            adjusted_company_score = min(1.0, company_score + 0.25)
            logger.debug(f"   Email verified: {email} - boosting company confidence {company_score:.2f} → {adjusted_company_score:.2f}")
    
    # Calculate confidence score
    confidence = lead_confidence(
        company_conf=adjusted_company_score,
        title_conf=title_score,
        has_email=bool(lead.get("email")),
        email_source=source,
        has_linkedin=bool(lead.get("linkedin_url")),
        has_phone=bool(lead.get("phone")),
        email_verified=email_verified
    )
    
    # Adjust for data completeness
    confidence = confidence * validation["completeness_score"]
    confidence = round(confidence, 2)
    
    # Tier classification
    if confidence >= 0.75:
        tier = "PLATINUM"  # Send immediately
        should_send = True
    elif confidence >= 0.60:
        tier = "GOLD"      # Send with priority
        should_send = True
    elif confidence >= 0.45:
        tier = "SILVER"    # Send in batch
        should_send = True
    elif confidence >= 0.30:
        tier = "BRONZE"    # Review before sending
        should_send = False
    else:
        tier = "REJECTED"  # Do not send
        should_send = False
    
    return {
        "lead": lead,
        "is_valid": True,
        "confidence_score": confidence,
        "tier": tier,
        "should_send": should_send,
        "validation_issues": validation["issues"],
        "breakdown": {
            "company_confidence": company_score,
            "title_confidence": title_score,
            "data_completeness": validation["completeness_score"]
        }
    }


def get_tier_threshold(tier: str) -> float:
    """Get minimum confidence score for a tier"""
    thresholds = {
        "PLATINUM": 0.75,
        "GOLD": 0.60,
        "SILVER": 0.45,
        "BRONZE": 0.30,
        "REJECTED": 0.0
    }
    return thresholds.get(tier, 0.0)


# Test
if __name__ == "__main__":
    logging.basicConfig(level=logging.DEBUG)
    
    test_leads = [
        {
            "name": "John Smith",
            "title": "CEO",
            "company_name": "Acme Corp",
            "email": "john.smith@acme.com",
            "email_source": "apollo",
            "linkedin_url": "https://linkedin.com/in/johnsmith",
            "phone": "+1234567890"
        },
        {
            "name": "Jane Doe",
            "title": "VP Marketing",
            "company_name": "Tech Inc",
            "email": "jane@tech.com",
            "email_source": "web_scraping",
            "linkedin_url": "https://linkedin.com/in/janedoe",
            "phone": None
        },
        {
            "name": "CEO Person",  # Should be rejected
            "title": "CEO",
            "company_name": "Sample Company",
            "email": "ceo@sample.com",
            "email_source": "unknown",
            "linkedin_url": None,
            "phone": None
        }
    ]
    
    print("\n🎯 Lead Confidence Scoring Test\n")
    
    for lead in test_leads:
        # Simulate company and title scores
        company_score = 0.70
        title_score = 0.85
        
        result = calculate_final_lead_score(lead, company_score, title_score)
        
        print(f"Lead: {lead['name']} - {lead['title']}")
        print(f"  Valid: {result['is_valid']}")
        print(f"  Score: {result['confidence_score']:.2f}")
        print(f"  Tier: {result['tier']}")
        print(f"  Send: {result['should_send']}")
        if result['validation_issues']:
            print(f"  Issues: {', '.join(result['validation_issues'])}")
        print()
