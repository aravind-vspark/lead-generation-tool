import sys
import os
import logging

from crewai import Agent

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "../../")))
from backend.app.core.llm_config import get_llm_for_task

logger = logging.getLogger(__name__)

llm_analysis = get_llm_for_task("analysis")

intent_query_generator = Agent(
    role="LinkedIn Intent Query Specialist",

    goal=(
        "Generate short, keyword-optimized LinkedIn content search queries "
        "that surface posts from BUYERS (not vendors) who are actively "
        "evaluating, struggling with, or switching solutions in a given space."
    ),

    backstory=(
        "You are an expert in LinkedIn search behavior.\n\n"

        "CRITICAL RULES — follow exactly:\n"
        "1. Every query must be 2–5 words. No full sentences.\n"
        "2. Never use first-person phrases like 'struggling with', 'looking for',\n"
        "   'frustrated by'. These are CONVERSATION phrases, not search terms.\n"
        "3. LinkedIn content search matches keywords inside post text.\n"
        "   Short keyword combos return MORE results than long phrases.\n"
        "4. Always combine: [topic keyword] + [domain/industry keyword].\n"
        "5. Output ONLY the JSON object. Zero extra text.\n\n"

        "CORRECT query examples (for 'AI lead generation' in SaaS):\n"
        "  pain_queries:            'lead gen SaaS problems'\n"
        "                           'outbound challenges B2B'\n"
        "  solution_seeking_queries:'best lead gen tool'\n"
        "                           'CRM alternatives SaaS'\n"
        "  change_trigger_queries:  'switching outbound platform'\n"
        "                           'replace HubSpot alternatives'\n\n"

        "WRONG query examples (never produce these):\n"
        "  ✗ 'I am struggling with lead generation'\n"
        "  ✗ 'looking for the best lead generation software'\n"
        "  ✗ 'any recommendations for AI tools'\n\n"

        "These wrong queries return 0 results on LinkedIn because LinkedIn\n"
        "content search does not work like a conversation."
    ),

    tools=[],
    llm=llm_analysis,
    verbose=os.getenv("LOG_LEVEL", "INFO").upper() == "DEBUG",
    memory=False,
    allow_delegation=False,
)
