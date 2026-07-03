"""
Search-based company discovery for Pipeline 1.

Discovery order:
1. Serper intent search
2. SerpAPI structured search

Apollo is used only after account discovery, for contact enrichment.
"""

import json
import logging
import os
import sys
import time
from typing import Type

try:
    from pydantic.v1 import BaseModel, Field
except ImportError:
    from pydantic import BaseModel, Field
from crewai_tools import BaseTool


sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
logger = logging.getLogger(__name__)


class MultiTierDiscoverySchema(BaseModel):
    """Input schema for search-based company discovery."""

    topic: str = Field(..., description="What companies are looking for")
    industries: str = Field(..., description="Target industries, comma-separated")
    location: str = Field(..., description="Geographic location from ICP")
    num_companies: int = Field(..., description="Number of companies from ICP")


class MultiTierCompanyDiscoveryTool(BaseTool):
    """Discover candidate accounts with Serper first, SerpAPI second."""

    name: str = "Search-Based Company Discovery"
    description: str = (
        "Discover candidate companies using Serper Intent first and SerpAPI Structured second. "
        "Returns account candidates for validation and Apollo contact enrichment."
    )
    args_schema: Type[BaseModel] = MultiTierDiscoverySchema

    def _run(
        self,
        topic: str,
        industries: str,
        location: str,
        num_companies: int,
        **kwargs,
    ) -> str:
        start_time = time.time()
        num_companies = int(num_companies) if isinstance(num_companies, str) else int(num_companies)
        industries_list = [industry.strip() for industry in industries.split(",") if industry.strip()]

        companies = []
        discovery_method = None

        try:
            logger.info("Starting Serper intent discovery")
            from discovery.serper_intent_discovery import SerperIntentDiscovery

            serper_tool = SerperIntentDiscovery()
            companies = serper_tool.discover(
                topic=topic,
                industries=industries_list,
                location=location,
                max_companies=num_companies,
            )
            if companies:
                discovery_method = "serper_intent"
        except Exception as exc:
            logger.warning("Serper discovery failed: %s", exc)

        if not companies:
            try:
                logger.info("Starting SerpAPI structured discovery")
                from discovery.serpapi_structured_discovery import SerpAPIStructuredDiscovery

                serpapi_tool = SerpAPIStructuredDiscovery()
                companies = serpapi_tool.discover(
                    topic=topic,
                    industries=industries_list,
                    location=location,
                    max_companies=num_companies,
                )
                if companies:
                    discovery_method = "serpapi_structured"
            except Exception as exc:
                logger.warning("SerpAPI discovery failed: %s", exc)

        total_time = time.time() - start_time
        if companies:
            return json.dumps(
                {
                    "status": "success",
                    "discovery_method": discovery_method,
                    "companies": companies,
                    "count": len(companies),
                    "execution_time": f"{total_time:.1f}s",
                    "note": "Candidates require validation/enrichment before use.",
                },
                indent=2,
            )

        return json.dumps(
            {
                "status": "error",
                "error": "Serper and SerpAPI did not find account candidates",
                "companies": [],
                "execution_time": f"{total_time:.1f}s",
                "discovery_methods_tried": ["serper_intent", "serpapi_structured"],
            },
            indent=2,
        )
