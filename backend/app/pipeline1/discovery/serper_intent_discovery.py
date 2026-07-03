"""
Serper intent-based company discovery.

This fallback is discovery only. It returns companies only when a search result
contains a concrete buying/change signal; every result still goes through the
pipeline validation layer before lead enrichment.
"""

import logging
import os
import re
from datetime import datetime
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse

import requests
from dotenv import load_dotenv

logger = logging.getLogger(__name__)

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../../.."))
load_dotenv(os.path.join(REPO_ROOT, ".env"))

SERPER_API_KEY = os.getenv("SERPER_API_KEY")
SERPER_ENDPOINT = "https://google.serper.dev/search"

BUYING_SIGNAL_PATTERNS = {
    "evaluation": [
        r"\blooking for\b",
        r"\bseeking\b",
        r"\bevaluating\b",
        r"\bshortlist(?:ing)?\b",
        r"\brecommend(?:ation|ations)?\b",
        r"\balternative(?:s)?\b",
        r"\bcompare\b",
        r"\bvendor(?:s)?\b",
        r"\bsolution(?:s)?\b",
    ],
    "pain": [
        r"\bmanual\b",
        r"\binefficient\b",
        r"\bstruggling\b",
        r"\bpain point(?:s)?\b",
        r"\bchallenge(?:s)?\b",
        r"\bbottleneck(?:s)?\b",
        r"\btoo much time\b",
        r"\bhard to scale\b",
    ],
    "vendor_research": [
        r"\brfp\b",
        r"\brequest for proposal\b",
        r"\bvendor selection\b",
        r"\bimplementation partner\b",
        r"\bprocurement\b",
        r"\bpilot program\b",
    ],
    "switching": [
        r"\bswitch(?:ing)?\b",
        r"\breplac(?:e|ing)\b",
        r"\bmigrat(?:e|ing|ion)\b",
        r"\bmove away from\b",
        r"\boutgrown\b",
    ],
    "implementation": [
        r"\bimplement(?:ing|ation)?\b",
        r"\broll(?:ing)? out\b",
        r"\bdeploy(?:ing|ment)?\b",
        r"\badopt(?:ing|ion)?\b",
        r"\btransformation\b",
    ],
    "hiring_relevant": [
        r"\bhiring\b",
        r"\bjob\b",
        r"\bcareer(?:s)?\b",
        r"\bopen role\b",
        r"\bposition\b",
    ],
}

ALREADY_USING_PATTERNS = [
    r"\balready using\b",
    r"\buses? (?:ai|automation|marketing automation|email automation)\b",
    r"\busing (?:ai|automation|marketing automation|email automation)\b",
    r"\bpowered by\b",
    r"\bcustomer story\b",
    r"\bcase study\b",
    r"\bimplemented\b",
    r"\bdeployed\b",
    r"\blaunched\b",
    r"\bannounces integration\b",
    r"\bpartner(?:ship)?\b",
    r"\bcertified\b",
    r"\bwe help\b",
    r"\bwe deliver\b",
    r"\bour platform\b",
    r"\bour solution\b",
    r"\bour clients\b",
    r"\bagency\b",
    r"\bservice provider\b",
    r"\bdigital marketing solutions\b",
    r"\bdesigned to elevate your brand\b",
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
]

NOISY_PAGE_PATTERNS = [
    r"\btop \d*\b",
    r"\bbest\b",
    r"\blist\b",
    r"\bdirectory\b",
    r"\bguide\b",
    r"\bhow to\b",
    r"\bwhat is\b",
    r"\bis ai\b",
    r"\bare ai\b",
    r"\bwill ai\b",
    r"\btips\b",
    r"\btemplate\b",
    r"\brfx\b",
    r"\bprocurement automation\b",
    r"\bexamples\b",
    r"\breport\b",
    r"\bmarket report\b",
    r"\bmarket size\b",
    r"\bforecast\b",
    r"\btrend(?:s)?\b",
    r"\bsurvey\b",
    r"\bstatistics\b",
    r"\bpage \d+\b",
    r"\bblog\b",
    r"\bnews\b",
]

JOB_BOARD_DOMAINS = [
    "indeed.com",
    "glassdoor.com",
    "ziprecruiter.com",
    "linkedin.com/jobs",
    "workdayjobs.com",
    "greenhouse.io",
    "lever.co",
    "smartrecruiters.com",
    "instahyre.com",
    "naukri.com",
    "monster.com",
]

BLACKLIST_DOMAINS = [
    "facebook.com",
    "instagram.com",
    "twitter.com",
    "tiktok.com",
    "linkedin.com/in/",
    "reddit.com",
    "quora.com",
    "yelp.com",
    "crunchbase.com",
    "zoominfo.com",
    "youtube.com",
    "medium.com",
]

# Connection pooling for faster requests
session = requests.Session()
adapter = requests.adapters.HTTPAdapter(
    pool_connections=10,
    pool_maxsize=10,
    max_retries=2,
)


class SerperIntentDiscovery:
    """
    Intent-based company discovery using Serper.
    """

    def __init__(self):
        if not SERPER_API_KEY:
            logger.warning("SERPER_API_KEY not configured - Serper discovery will be skipped")

        self._credits_exhausted = False

        session.mount("https://", adapter)
        session.mount("http://", adapter)

    def build_queries(
        self,
        topic: str,
        industries: List[str],
        location: str,
    ) -> List[str]:
        """
        Generate queries for buying/change signals, not broad company lists.
        """
        queries = []
        current_year = datetime.now().year
        topic_expr = self._topic_query_expression(topic)

        for industry in industries:
            queries.extend(
                [
                    f'{topic_expr} "{industry}" ("looking for" OR "seeking" OR "evaluating" OR "recommend" OR "alternative") "{location}" -case -study -report -forecast',
                    f'{topic_expr} "{industry}" ("manual" OR "inefficient" OR "struggling" OR "pain point" OR "challenge" OR "hard to scale") "{location}" -guide -report',
                    f'{topic_expr} "{industry}" ("RFP" OR "request for proposal" OR "vendor selection" OR "implementation partner" OR "pilot") "{location}" -template -examples -software',
                    f'{topic_expr} "{industry}" ("switching" OR "replace" OR "migration" OR "outgrown") "{location}" -report',
                    f'{topic_expr} "{industry}" ("hiring" OR "job" OR "open role") ("VP Sales" OR "RevOps" OR "Sales Development" OR "SDR" OR "Sales Operations") "{location}" {current_year}',
                ]
            )

        return queries

    def search(self, query: str, num_results: int = 10) -> List[Dict]:
        """
        Execute Serper search with optimized timeout.
        """
        if not SERPER_API_KEY:
            return []

        if self._credits_exhausted:
            return []

        response = session.post(
            SERPER_ENDPOINT,
            headers={
                "X-API-KEY": SERPER_API_KEY,
                "Content-Type": "application/json",
            },
            json={
                "q": query,
                "num": num_results,
            },
            timeout=5,
        )

        if response.status_code != 200:
            try:
                err_msg = response.json().get("message", "").lower()
            except Exception:
                err_msg = ""
            if "credit" in err_msg or "quota" in err_msg or response.status_code in (401, 403):
                logger.warning("Serper API out of credits - stopping Serper discovery")
                self._credits_exhausted = True
                return []

            logger.error(f"Serper error {response.status_code} for query: {query}")
            return []

        return response.json().get("organic", [])

    def _topic_terms_present(self, text: str, topic: str) -> bool:
        topic_lower = (topic or "").lower()
        if re.search(r"\bai\b|\bartificial intelligence\b", topic_lower):
            if not re.search(r"\bai\b|\bartificial intelligence\b", text):
                return False

        topic_terms = [
            term
            for term in re.split(r"[^a-z0-9]+", topic_lower)
            if len(term) >= 3 and term not in {"the", "and", "for", "with"}
        ]
        if not topic_terms:
            return True
        return any(term in text for term in topic_terms)

    def _topic_query_expression(self, topic: str) -> str:
        """Build a compact query expression with domain-specific synonyms."""
        topic_lower = (topic or "").lower()
        variants = [topic.strip()]

        if any(term in topic_lower for term in ["sdr", "sales", "prospect", "outbound", "revops"]):
            variants.extend(
                [
                    "AI SDR",
                    "AI sales development",
                    "sales prospecting automation",
                    "outbound sales automation",
                    "AI prospecting",
                    "sales automation",
                ]
            )

        if any(term in topic_lower for term in ["email", "marketing", "lifecycle"]):
            variants.extend(
                [
                    "email automation",
                    "marketing automation",
                    "lifecycle marketing automation",
                ]
            )

        deduped = []
        seen = set()
        for variant in variants:
            clean = variant.strip()
            key = clean.lower()
            if clean and key not in seen:
                seen.add(key)
                deduped.append(clean)

        return "(" + " OR ".join(f'"{variant}"' for variant in deduped[:6]) + ")"

    def _relevant_capability_terms(self, topic: str) -> List[str]:
        """Terms that make a hiring signal relevant to the requested topic."""
        topic_lower = (topic or "").lower()
        terms = [
            term
            for term in re.split(r"[^a-z0-9]+", topic_lower)
            if len(term) >= 3 and term not in {"the", "and", "for", "with"}
        ]

        if any(term in topic_lower for term in ["sdr", "sales", "prospect", "outbound", "revops"]):
            terms.extend(
                [
                    "sales automation",
                    "sales development",
                    "sales prospecting",
                    "outbound",
                    "pipeline generation",
                    "revops",
                    "revenue operations",
                    "crm",
                    "sdr",
                ]
            )

        if any(term in topic_lower for term in ["email", "marketing", "lifecycle"]):
            terms.extend(["marketing automation", "email automation", "lifecycle", "crm"])

        return list(dict.fromkeys(term for term in terms if term))

    def detect_signal(self, title: str, snippet: str, link: str, topic: str) -> Tuple[Optional[str], str]:
        """
        Return a buying signal only when the result indicates need,
        evaluation, change, vendor research, or relevant hiring.
        """
        combined = f"{title} {snippet}".lower()
        link_lower = link.lower()

        if not self._topic_terms_present(combined, topic):
            return None, ""

        if any(re.search(pattern, combined) for pattern in ALREADY_USING_PATTERNS):
            return None, ""

        is_job_board = any(domain in link_lower for domain in JOB_BOARD_DOMAINS)
        strong_hiring_signal = any(
            re.search(pattern, combined)
            for pattern in [
                r"\bhiring\b",
                r"\bnow hiring\b",
                r"\bopen role\b",
                r"\bopen position\b",
                r"\bjob posting\b",
                r"\bjobs?\s+(?:at|with|for|in)\b",
                r"\bcareer(?:s)?\b",
                r"\bposition\b",
            ]
        )
        capability_terms = self._relevant_capability_terms(topic)
        is_relevant_hiring = (
            strong_hiring_signal
            and any(term in combined for term in capability_terms)
        )

        if is_job_board and not is_relevant_hiring:
            return None, ""

        if any(re.search(pattern, combined) for pattern in NOISY_PAGE_PATTERNS) and not is_relevant_hiring:
            return None, ""

        for signal_type, patterns in BUYING_SIGNAL_PATTERNS.items():
            if signal_type == "hiring_relevant" and not is_relevant_hiring:
                continue
            if any(re.search(pattern, combined) for pattern in patterns):
                evidence = snippet or title
                return signal_type, evidence[:300]

        return None, ""

    def extract_company_candidates(self, results: List[Dict], topic: str) -> List[Dict]:
        """
        Extract company names only from results with concrete intent evidence.
        """
        companies = []

        for result in results:
            title = result.get("title", "")
            link = result.get("link", "")
            snippet = result.get("snippet", "")

            signal_type, signal_description = self.detect_signal(title, snippet, link, topic)
            if not signal_type:
                continue

            if any(domain in link.lower() for domain in BLACKLIST_DOMAINS):
                continue

            company_name = None
            website = None

            if "linkedin.com/company/" in link:
                parts = link.split("/company/")
                if len(parts) > 1:
                    company_slug = parts[1].split("/")[0].split("?")[0]
                    slug_name = company_slug.replace("-", " ").title()

                    extracted_name = None
                    if title:
                        for delimiter in [" | LinkedIn", " - LinkedIn", " on LinkedIn", " - LinkedIn"]:
                            if delimiter in title:
                                extracted_name = title.split(delimiter)[0].strip()
                                break

                    company_name = extracted_name if extracted_name and len(extracted_name) >= 3 else slug_name
                    website = ""

                    if snippet and ("http://" in snippet or "https://" in snippet):
                        urls = re.findall(r"https?://[\w\.-]+\.[\w]{2,}", snippet)
                        if urls:
                            real_sites = [
                                u
                                for u in urls
                                if not any(sm in u for sm in ["linkedin.com", "facebook.com", "twitter.com"])
                            ]
                            if real_sites:
                                website = real_sites[0]

            elif "-" in title or "|" in title:
                article_indicators = [
                    "how to",
                    "what is",
                    "is ",
                    "are ",
                    "will ",
                    "can ",
                    "why",
                    ": boost",
                    "guide",
                    "tips",
                    "best",
                    "top",
                    "ways",
                    "page ",
                    "report",
                    "market size",
                    "forecast",
                    "trends",
                    "statistics",
                    "launches",
                    "announces",
                ]
                for delimiter in [" - ", " | "]:
                    if delimiter in title:
                        parts = [part.strip() for part in title.split(delimiter) if part.strip()]
                        if not parts:
                            continue
                        left = parts[0]
                        right = parts[-1] if len(parts) > 1 else ""
                        if any(indicator in left.lower() for indicator in article_indicators) and right:
                            company_name = right
                        else:
                            company_name = left
                        break

                if ".com" in link or ".io" in link or ".ai" in link or ".co" in link:
                    parsed = urlparse(link)
                    domain = parsed.netloc.lower()
                    if not any(bad in domain for bad in ["facebook", "linkedin.com/in", "indeed", "glassdoor"]):
                        website = f"{parsed.scheme}://{parsed.netloc}"
                else:
                    continue
            else:
                continue

            if company_name and 3 <= len(company_name) <= 60:
                excluded_terms = [
                    "association",
                    "alliance",
                    "center",
                    "institute",
                    "organization",
                    "council",
                    "federation",
                    "society",
                    "consortium",
                    "network",
                    "foundation",
                    "chamber",
                    "committee",
                    "bureau",
                    "agency",
                ]
                company_lower = company_name.lower()

                if any(term in company_lower for term in excluded_terms):
                    if not any(suffix in company_lower for suffix in ["inc", "llc", "corp", "ltd", "company", "co."]):
                        continue

                non_company_name_patterns = [
                    r"\bhow\b",
                    r"\bwhat\b",
                    r"\bwhy\b",
                    r"\bguide\b",
                    r"\btips\b",
                    r"\breport\b",
                    r"\bmarket\b",
                    r"\bforecast\b",
                    r"\btrend(?:s)?\b",
                    r"\bsurvey\b",
                    r"\bstatistics\b",
                    r"\bcase study\b",
                    r"\bdirector\b",
                    r"\bmanager\b",
                    r"\bproduct marketing\b",
                    r"\bmarketing shift\b",
                    r"\bfrom manual\b",
                    r"\bintelligent\b",
                    r"\bnot replaces?\b",
                    r"\breplaces? it\b",
                    r"\bai enhances\b",
                    r"\btemplate\b",
                    r"\brfp\b",
                    r"\bautomation\b",
                    r"\bprocurement\b",
                    r":",
                ]
                if any(re.search(pattern, company_lower) for pattern in non_company_name_patterns):
                    continue

                if "," in company_lower and not any(
                    suffix in company_lower for suffix in ["inc", "llc", "ltd", "corp", "co.", "group"]
                ):
                    continue

                companies.append(
                    {
                        "company_name": company_name,
                        "website": website,
                        "source": "serper_intent_fallback",
                        "confidence_hint": 0.70 if "linkedin.com/company/" in link else 0.55,
                        "signal_type": signal_type,
                        "signal_description": signal_description,
                        "signal_evidence_url": link,
                        "raw_title": title,
                        "raw_snippet": snippet,
                        "raw_link": link,
                        "validation_status": "PENDING",
                    }
                )

        return companies

    def discover(
        self,
        topic: str,
        industries: List[str],
        location: str,
        max_companies: int,
    ) -> List[Dict]:
        """
        Main discovery entry point with early termination for speed.
        """
        max_companies = int(max_companies) if isinstance(max_companies, str) else max_companies

        logger.info("Serper fallback discovery started")

        queries = self.build_queries(topic, industries, location)
        discovered = []
        seen = set()

        for query in queries:
            if len(discovered) >= max_companies:
                logger.info(f"Target reached: {len(discovered)} companies")
                break

            results = self.search(query)
            candidates = self.extract_company_candidates(results, topic)

            for company in candidates:
                name = company["company_name"].lower()
                if name not in seen:
                    seen.add(name)
                    discovered.append(company)

                if len(discovered) >= max_companies:
                    break

        logger.info(f"Serper fallback discovered {len(discovered)} companies")
        return discovered


if __name__ == "__main__":
    import sys

    logging.basicConfig(level=logging.INFO)

    if len(sys.argv) > 3:
        topic_arg = sys.argv[1]
        industries_arg = sys.argv[2].split(",")
        location_arg = sys.argv[3]
    else:
        topic_arg = input("Enter topic: ").strip()
        industries_arg = [i.strip() for i in input("Enter industries comma-separated: ").split(",")]
        location_arg = input("Enter location: ").strip()

    discovery = SerperIntentDiscovery()
    for candidate in discovery.discover(topic_arg, industries_arg, location_arg, max_companies=10):
        print(f"- {candidate['company_name']} ({candidate['signal_type']}): {candidate['signal_description']}")
