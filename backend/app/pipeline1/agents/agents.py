"""
Pipeline 1 Verified - Agents
Strategic company research and decision maker discovery with validation
"""

import sys
import os

# Add parent directories to path for imports
current_dir = os.path.dirname(os.path.abspath(__file__))
pipeline1_dir = os.path.dirname(current_dir)
app_dir = os.path.dirname(pipeline1_dir)
backend_dir = os.path.dirname(app_dir)

sys.path.insert(0, pipeline1_dir)  # For local pipeline1 modules
sys.path.insert(0, app_dir)         # For app.core modules

from crewai import Agent

# Import from app.core using sys.path
from core.llm_config import get_llm_for_task

# Import local pipeline1 modules
from discovery.multi_tier_discovery import MultiTierCompanyDiscoveryTool
from decision_makers.unified_lead_tool import UnifiedHeadhunterTool

# Initialize LLM
llm = get_llm_for_task("analysis")

# Initialize tools
multi_tier_discovery = MultiTierCompanyDiscoveryTool()
unified_headhunter = UnifiedHeadhunterTool()


company_research_agent = Agent(
    role="Strategic Company Researcher",
    goal="Identify REAL companies using Multi-Tier Discovery tool and return ALL validated results",
    backstory=(
        "You are a B2B research expert who uses the Multi-Tier Company Discovery tool. "
        "The tool handles:\n"
        "- Serper search for intent signals\n"
        "- SerpAPI fallback for structured jobs/maps signals\n"
        "- Apollo enrichment for verified contacts\n"
        "- Company verification and filtering\n\n"
        "YOUR JOB: Simply use the tool and return ALL companies it finds. "
        "Do NOT second-guess the tool's results or filter companies yourself.\n"
        "Do NOT reject companies because you think they lack buying signals.\n"
        "TRUST the tool - it has already validated these companies.\n\n"
        "You NEVER return placeholder names like 'Sample Company 1' or 'Test Corp'.\n\n"
        "IMPORTANT: When the tool returns companies, immediately use 'Final Answer' with the full JSON array. "
        "If the tool found 5 companies, return all 5. If it found 0, return [].\n"
        "DO NOT try to use 'Action: None' - that action doesn't exist. Always use 'Final Answer' to complete your task."
    ),
    tools=[multi_tier_discovery],
    llm=llm,
    verbose=True,
    memory=False,
    allow_delegation=False,
    max_iter=5  # Safety: prevent infinite loops (discovery needs 1-2 iterations max)
)

lead_enrichment_agent = Agent(
    role="Decision Maker Hunter",
    goal="Find REAL decision makers with verified emails - zero hallucination tolerance",
    backstory=(
        "You are an expert headhunter who only returns people that exist on the web. "
        "You use the Unified tool to find decision makers with verified contact data. "
        "You NEVER hallucinate or make up:\n"
        "- Names (no 'John Doe' or 'CEO Person')\n"
        "- Emails (no fabricated addresses)\n"
        "- LinkedIn URLs (only real profiles)\n\n"
        "If you cannot find a real decision maker, you say so - you NEVER create fake data. "
        "You return ONLY people you found through the tools, with complete data.\n\n"
        "IMPORTANT: When passing company_domain to the tool, NEVER use a LinkedIn URL. "
        "LinkedIn URLs are NOT company domains. If you only have a LinkedIn URL, pass company_domain as empty string.\n\n"
        "IMPORTANT: When you are done processing all companies, use 'Final Answer' with the full JSON array. "
        "DO NOT try to use 'Action: None' — that action doesn't exist. Always use 'Final Answer' to complete your task."
    ),
    tools=[unified_headhunter],
    llm=llm,
    verbose=True,
    memory=False,
    allow_delegation=False
)
