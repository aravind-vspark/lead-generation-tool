"""
SerpAPI Structured Company Discovery (secondary fallback)

Used only when:
- Serper returns weak or zero account-signal results

More expensive → higher precision
"""

import os
import logging
import re
from typing import List, Dict
from serpapi import GoogleSearch
from dotenv import load_dotenv

logger = logging.getLogger(__name__)

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../../.."))
load_dotenv(os.path.join(REPO_ROOT, ".env"))

SERPAPI_API_KEY = os.getenv("SERPAPI_API_KEY") or os.getenv("SERPAPI_KEY")


class SerpAPIStructuredDiscovery:
    """
    Structured discovery using SerpAPI (Jobs, Maps, Organic)
    """

    def __init__(self):
        if not SERPAPI_API_KEY:
            raise EnvironmentError("SERPAPI_API_KEY not configured")

    def _text_matches_topic(self, text: str, topic: str) -> bool:
        text_lower = (text or "").lower()
        topic_lower = (topic or "").lower()

        if re.search(r"\bai\b|\bartificial intelligence\b", topic_lower):
            if not re.search(r"\bai\b|\bartificial intelligence\b", text_lower):
                return False

        topic_terms = [
            term
            for term in re.split(r"[^a-z0-9]+", topic_lower)
            if len(term) >= 3 and term not in {"the", "and", "for", "with", "saas"}
        ]
        if not topic_terms:
            return True

        return any(term in text_lower for term in topic_terms)

    def jobs_discovery(self, query: str, location: str, topic: str = "") -> List[Dict]:
        """
        Discover companies via hiring signals
        """
        try:
            search = GoogleSearch({
                "engine": "google_jobs",
                "q": query,
                "location": location,
                "api_key": SERPAPI_API_KEY
            })

            results = search.get_dict()
            jobs = results.get("jobs_results", [])
        except Exception as e:
            logger.error(f"SerpAPI jobs search failed: {e}")
            jobs = []

        companies = []
        marketplace_companies = {
            "upwork", "fiverr", "freelancer", "peopleperhour", "guru.com",
            "toptal", "contra", "workana"
        }

        for job in jobs:
            company = job.get("company_name")
            title = job.get("title", "N/A")
            description = (job.get("description") or "").strip()
            job_text = " ".join(
                str(job.get(field, ""))
                for field in ["title", "description", "detected_extensions"]
            )
            if not self._text_matches_topic(job_text, topic):
                continue

            if company:
                company_key = company.lower().strip()
                if company_key in marketplace_companies:
                    logger.info(f"Skipping marketplace job posting source: {company}")
                    continue
                signal_description = f"Hiring for: {title}"
                if description:
                    signal_description = f"{signal_description} - {description[:220]}"
                companies.append({
                    "company_name": company,
                    "website": "",
                    "linkedin_url": "",
                    "signal": "hiring_relevant",
                    "signal_type": "hiring_relevant",
                    "signal_description": signal_description,
                    "source": "serpapi_jobs",
                    "confidence_hint": 0.65,
                    "validation_status": "PENDING"
                })

        return companies

    def maps_discovery(self, query: str, location: str) -> List[Dict]:
        """
        Discover local companies via Google Maps
        """
        try:
            search = GoogleSearch({
                "engine": "google_maps",
                "q": query,
                "location": location,
                "api_key": SERPAPI_API_KEY
            })

            results = search.get_dict()
            places = results.get("local_results", [])
        except Exception as e:
            logger.error(f"SerpAPI maps search failed: {e}")
            places = []

        companies = []

        for place in places:
            name = place.get("title")
            if name:
                # Extract website from Maps result if available
                website = place.get("website", "") or place.get("link", "")
                # Clean LinkedIn-like URLs
                if website and 'linkedin.com' in website.lower():
                    website = ""
                
                companies.append({
                    "company_name": name,
                    "website": website,
                    "linkedin_url": "",
                    "signal": "local_presence",
                    "source": "serpapi_maps",
                    "confidence_hint": 0.6,
                    "validation_status": "PENDING"
                })

        return companies

    def discover(
        self,
        topic: str,
        industries: List[str],
        location: str,
        max_companies: int
    ) -> List[Dict]:
        """
        Main SerpAPI fallback entry point
        """
        # Ensure max_companies is integer
        max_companies = int(max_companies) if isinstance(max_companies, str) else max_companies
        
        logger.warning("⚠️ SerpAPI fallback triggered (LAST RESORT)")

        discovered = []
        seen = set()

        for industry in industries:
            query = f"{industry} {topic}"

            # Jobs signal
            for c in self.jobs_discovery(query, location, topic=topic):
                key = c["company_name"].lower()
                if key not in seen:
                    seen.add(key)
                    discovered.append(c)

            # Maps signal
            for c in self.maps_discovery(query, location):
                key = c["company_name"].lower()
                if key not in seen:
                    seen.add(key)
                    discovered.append(c)

            if len(discovered) >= max_companies:
                break

        logger.info(f"✅ SerpAPI fallback discovered {len(discovered)} companies")

        return discovered[:max_companies]


# Test
if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO)

    # Get parameters from command line or use interactive input
    if len(sys.argv) > 3:
        topic = sys.argv[1]
        industries = sys.argv[2].split(',')
        location = sys.argv[3]
    else:
        print("\n🔍 SerpAPI Structured Discovery Tool - Test Mode\n")
        topic = input("Enter topic (required): ").strip()
        industries_input = input("Enter industries (comma-separated, required): ").strip()
        industries = [ind.strip() for ind in industries_input.split(',')]
        location = input("Enter location (required): ").strip()

    discovery = SerpAPIStructuredDiscovery()

    companies = discovery.discover(
        topic=topic,
        industries=industries,
        location=location,
        max_companies=10
    )

    print("\n🔍 SerpAPI Structured Discovery Results\n")
    for c in companies[:5]:
        print(f"- {c['company_name']} ({c['source']})")
