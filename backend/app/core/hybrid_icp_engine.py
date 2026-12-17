"""
Hybrid ICP Synthesis Engine
===========================
Combines:
  1. Passive Credibility / Tech Stack Extraction (from website/portfolio URL if available)
  2. Active Capability / Skill Pitch (what the user builds or sells on client agreements)
  3. Commercial Engagement Model (Custom Engineering, Packaged SaaS, Staff Aug, Consulting)
  4. Dynamic Buying Committee Mapping (Economic Buyer, Technical Evaluator, Operational Lead)

Solves the critical industry blind-spot where a company does NOT have a finished product
yet, or sells custom development / engineering contracts / consulting upon signing agreements.
"""

import re
import json
import logging
from typing import Dict, Any, Optional, List
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

# ── Tech Stack & Capability Keyword Lexicon ──────────────────────────────────
TECH_KEYWORDS = [
    "python", "react", "node", "typescript", "javascript", "golang", "rust",
    "aws", "azure", "gcp", "docker", "kubernetes", "fastapi", "django", "flask",
    "postgresql", "mongodb", "redis", "kafka", "graphql", "rest api", "microservices",
    "ai", "llm", "machine learning", "computer vision", "nlp", "rag", "langchain",
    "devops", "ci/cd", "terraform", "salesforce", "hubspot", "sap", "oracle"
]

COMMON_INDUSTRY_PATTERNS = {
    "logistics": "Logistics & Supply Chain, Freight, Transportation, Warehousing",
    "supply chain": "Supply Chain & Logistics, Manufacturing, Distribution",
    "healthcare": "Healthcare, HealthTech, Telemedicine, Medical Devices",
    "fintech": "FinTech, Banking, Financial Services, Payments",
    "finance": "Financial Services, Banking, Wealth Management",
    "real estate": "Real Estate, PropTech, Commercial Real Estate",
    "ecommerce": "E-Commerce, Direct-to-Consumer (D2C), Retail",
    "retail": "Retail, E-Commerce, Consumer Goods",
    "manufacturing": "Manufacturing, Industrial Automation, Smart Factory",
    "saas": "B2B SaaS, Cloud Software, Enterprise Software",
    "security": "Cybersecurity, InfoSec, Cloud Security",
    "hr": "HR Tech, Staffing & Recruiting, Workforce Management",
    "marketing": "Marketing & Advertising, AdTech, MarTech",
    "edtech": "EdTech, Higher Education, E-Learning",
}

# ── Scrape Website Context Safely ───────────────────────────────────────────

from backend.app.core.security import safe_http_get, sanitize_untrusted_text, validate_safe_public_url

def scrape_website_context(url: str, timeout: int = 4) -> Dict[str, Any]:
    """
    Safely extract lightweight domain proof and tech stack signals from a URL.
    Enforces SSRF validation and handles pre-launch sites, 404s, and redirects gracefully.
    """
    if not url or not url.strip():
        return {"scraped": False, "reason": "No URL provided"}

    is_safe, clean_url, reason = validate_safe_public_url(url)
    if not is_safe:
        logger.warning(f"Blocked unsafe URL in hybrid scraper ({url}): {reason}")
        return {"scraped": False, "reason": f"Unsafe URL blocked: {reason}"}

    try:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
        }
        resp = safe_http_get(clean_url, headers=headers, timeout=timeout)
        if resp.status_code >= 400:
            return {"scraped": False, "status_code": resp.status_code, "reason": f"HTTP {resp.status_code}"}

        html = resp.text[:250_000]
        # Extract title
        title_match = re.search(r"<title[^>]*>(.*?)</title>", html, flags=re.IGNORECASE | re.DOTALL)
        page_title = sanitize_untrusted_text(title_match.group(1), max_len=120) if title_match else ""

        # Extract meta description
        meta_match = re.search(r'<meta[^>]*name=["\']description["\'][^>]*content=["\'](.*?)["\']', html, flags=re.IGNORECASE)
        meta_desc = sanitize_untrusted_text(meta_match.group(1), max_len=250) if meta_match else ""

        # Extract H1 headings
        h1_matches = re.findall(r"<h1[^>]*>(.*?)</h1>", html, flags=re.IGNORECASE | re.DOTALL)
        h1_texts = [sanitize_untrusted_text(re.sub(r"<[^>]+>", "", h), max_len=120) for h in h1_matches if h.strip()][:3]

        # Detect tech keywords in page
        html_lower = html.lower()
        detected_tech = [t.capitalize() for t in TECH_KEYWORDS if re.search(r"\b" + re.escape(t) + r"\b", html_lower)]

        domain = urlparse(clean_url).netloc.replace("www.", "")

        return {
            "scraped": True,
            "domain": domain,
            "page_title": page_title,
            "meta_description": meta_desc,
            "headlines": h1_texts,
            "detected_tech": detected_tech[:10],
        }
    except Exception as exc:
        logger.debug(f"Website scrape skipped or failed for {url}: {exc}")
        return {"scraped": False, "reason": str(exc)}


# ── Core Hybrid ICP Synthesis ───────────────────────────────────────────────

def synthesize_hybrid_icp(
    capability_brief: str,
    engagement_model: str = "custom_engineering",
    website_url: Optional[str] = "",
    target_locations: Optional[str] = "",
    additional_notes: Optional[str] = "",
) -> Dict[str, Any]:
    """
    Synthesize high-converting ICP configuration and multi-channel pitch strategy.
    
    Engagement Models:
      - 'custom_engineering': Build-to-order, custom solutions, milestone agreements
      - 'packaged_product': Live SaaS, ready-made software tool
      - 'staff_augmentation': Dedicated developer squad, technical talent
      - 'consulting_advisory': Architecture audit, transformation, technical consulting
    """
    brief = (capability_brief or "").strip()
    if not brief:
        brief = "Custom software development and technical solutions for modern businesses."

    model = (engagement_model or "custom_engineering").lower().strip()
    locations = (target_locations or "").strip() or "United States, North America"

    # Step 1: Extract passive domain context
    web_ctx = scrape_website_context(website_url) if website_url else {"scraped": False}

    # Step 2: Detect target industry from capability brief & website
    combined_text = f"{brief} {web_ctx.get('page_title', '')} {web_ctx.get('meta_description', '')}".lower()
    
    matched_industries = []
    for key, ind_str in COMMON_INDUSTRY_PATTERNS.items():
        if key in combined_text:
            matched_industries.append(ind_str)

    if matched_industries:
        target_domains = matched_industries[0]
    else:
        target_domains = "B2B SaaS, Technology, Enterprise Solutions"

    # Step 3: Extract or synthesize core search topic
    # Remove filler words for clean, high-intent topic
    clean_topic = re.sub(
        r"^(we\s+build|we\s+provide|we\s+develop|we\s+help|our\s+team\s+builds|we\s+are\s+a)\s+",
        "",
        brief,
        flags=re.IGNORECASE
    ).strip()
    # Truncate to clean search phrase
    topic_parts = clean_topic.split(" to ")
    primary_topic = topic_parts[0].strip()
    if len(primary_topic) > 75:
        primary_topic = primary_topic[:75].rsplit(" ", 1)[0]
    
    if not primary_topic:
        primary_topic = "AI workflow automation & technical development"

    # Clean display topic without repeating 'custom'
    display_topic = re.sub(r"^custom\s+", "", primary_topic, flags=re.IGNORECASE).strip()

    # Step 4: Model-Specific Role Alignment & Buying Committee Setup
    if model == "custom_engineering":
        recommended_pipeline = "pipeline1"
        pipeline_rationale = (
            "Pipeline 1 (Quality-First Verified Leads): High-touch ABM accounts. Best for high-ticket "
            "custom development and milestone agreements ($20k-$150k+ contracts)."
        )
        titles = "VP of Operations, Chief Operating Officer (COO), Chief Technology Officer (CTO), VP Engineering, Head of Supply Chain"
        committee_mapping = {
            "economic_buyer": "COO / VP Operations (Approves milestone budget & business ROI)",
            "technical_evaluator": "CTO / VP Engineering (Evaluates tech stack, code standards & SLA)",
            "operational_lead": "Director of Operations / Process Lead (Directly suffers workflow bottleneck)",
            "champion": "Lead Architect / Engineering Manager (Wants dev bandwidth relief)"
        }
        value_prop = (
            f"Custom-engineered {display_topic} tailored to your exact stack under strict SLA and milestone delivery "
            "— without the risk of software lock-in or hiring overhead."
        )
        pitch_angle = (
            f"Rather than forcing rigid off-the-shelf software or waiting months to hire, our engineering team builds "
            f"and deploys custom {display_topic} solutions tailored to your exact tech stack under guaranteed milestone delivery."
        )

    elif model == "staff_augmentation":
        recommended_pipeline = "pipeline2"
        pipeline_rationale = (
            "Pipeline 2 (Volume ABM Engine): Multi-threaded technical leadership discovery. Best for identifying "
            "engineering departments experiencing bandwidth crunches across 50-500 accounts."
        )
        titles = "Chief Technology Officer (CTO), VP of Engineering, Director of Software Engineering, Head of Talent"
        committee_mapping = {
            "economic_buyer": "VP of Engineering / VP Technology (Controls engineering headcount budget)",
            "technical_evaluator": "CTO / Principal Architect (Screens technical chops & stack compatibility)",
            "operational_lead": "Engineering Manager (Needs immediate sprint capacity)",
            "champion": "Senior Staff Engineer (Needs hands on deck for backlog)"
        }
        value_prop = (
            f"Vetted senior engineering squads specializing in {primary_topic} ready to plug into your sprints in 5 days."
        )
        pitch_angle = (
            f"Internal dev bandwidth is usually the biggest bottleneck to shipping your {primary_topic} roadmap. "
            f"We provide vetted senior engineering squads ready to plug into your stack within days to accelerate sprint velocity."
        )

    elif model == "consulting_advisory":
        recommended_pipeline = "pipeline1"
        pipeline_rationale = (
            "Pipeline 1 (Quality-First Verified Leads): Executive C-level outreach. Best for strategic "
            "advisory, technical architecture audits, and enterprise transformation."
        )
        titles = "Chief Executive Officer (CEO), Chief Transformation Officer, VP of Strategy, Managing Director"
        committee_mapping = {
            "economic_buyer": "CEO / Managing Director (Controls strategic transformation capital)",
            "technical_evaluator": "Chief Information Officer (CIO) / VP Strategy",
            "operational_lead": "VP of Operations",
            "champion": "Director of Business Transformation"
        }
        value_prop = (
            f"Independent technical architecture audit and strategic roadmap for {primary_topic}."
        )
        pitch_angle = (
            f"We help enterprise leadership teams audit and optimize their {primary_topic} architecture "
            f"to eliminate operational friction and ensure measurable ROI before committing heavy budget to premature software purchases."
        )

    else:  # packaged_product (SaaS)
        recommended_pipeline = "pipeline3"
        pipeline_rationale = (
            "Pipeline 3 (Social Intent Discovery): Captures prospects actively discussing CRM/software pain points "
            "on LinkedIn in real-time with 90-day freshness."
        )
        titles = "Chief Revenue Officer (CRO), VP of Sales, CEO, Director of Operations"
        committee_mapping = {
            "economic_buyer": "CRO / VP Sales (Evaluates bottom-line revenue & tool ROI)",
            "technical_evaluator": "Director of IT / Head of Systems (Reviews integrations & security)",
            "operational_lead": "Director of Revenue Operations (Manages day-to-day tooling)",
            "champion": "Account Executive / Team Lead (Needs daily throughput)"
        }
        value_prop = (
            f"AI-driven platform that automates {primary_topic} and scales revenue without adding headcount."
        )
        pitch_angle = (
            f"We help companies streamline critical processes, eliminate pipeline bottlenecks, "
            f"and scale revenue around {primary_topic} without adding headcount."
        )

    # Step 5: Format Pre-Configured Payloads for Each Pipeline
    pipeline1_cfg = {
        "topic": primary_topic,
        "domains": target_domains,
        "locations": locations,
        "titles": titles,
        "num_companies": 5,
        "engagement_model": model,
        "pitch_angle": pitch_angle
    }

    pipeline2_cfg = {
        "topic": primary_topic,
        "domains": target_domains,
        "locations": locations,
        "titles": titles,
        "num_leads": 100,
        "engagement_model": model,
        "pitch_angle": pitch_angle
    }

    pipeline3_cfg = {
        "topic": primary_topic,
        "domains": target_domains,
        "locations": locations,
        "titles": titles,
        "num_leads": 50,
        "engagement_model": model,
        "pitch_angle": pitch_angle
    }

    return {
        "status": "success",
        "engagement_model": model,
        "engagement_model_label": model.replace("_", " ").title(),
        "topic": primary_topic,
        "target_industries": target_domains,
        "target_locations": locations,
        "target_titles": titles,
        "recommended_pipeline": recommended_pipeline,
        "recommended_pipeline_label": pipeline_rationale,
        "value_proposition": value_prop,
        "pitch_angle": pitch_angle,
        "buying_committee": committee_mapping,
        "website_context": web_ctx,
        "pipelines": {
            "pipeline1": pipeline1_cfg,
            "pipeline2": pipeline2_cfg,
            "pipeline3": pipeline3_cfg
        }
    }
