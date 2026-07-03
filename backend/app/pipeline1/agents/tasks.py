"""
Pipeline 1 Verified - Tasks
Company discovery and lead enrichment with strict validation
"""

from crewai import Task
from agents.agents import company_research_agent, lead_enrichment_agent

company_discovery_task = Task(
    description=(
        "Find REAL companies in {domains} looking for {topic} in {locations}.\n\n"
        "INSTRUCTIONS:\n"
        "1. Call Multi-Tier Discovery tool ONCE with: topic='{topic}', industries='{domains}', location='{locations}', num_companies={num_companies}\n"
        "2. The tool returns JSON with discovered companies\n"
        "3. Extract 2-5 REAL companies from the results\n"
        "4. For each company, extract their LinkedIn URL from the results\n"
        "5. Return JSON array with the format below\n\n"
        "RETURN FORMAT (EXACT):\n"
        "[{{\n"
        "  \"company_name\": \"Actual Company Name\",\n"
        "  \"website\": \"\",\n"
        "  \"linkedin_url\": \"https://linkedin.com/company/actual-company\",\n"
        "  \"signal_type\": \"hiring\" or \"funding\" or \"partnership\",\n"
        "  \"signal_description\": \"Brief description of buying signal\"\n"
        "}}]\n\n"
        "CRITICAL RULES:\n"
        "- Use ONLY companies from the discovery tool results\n"
        "- REJECT training institutes, course providers, blog posts, directories\n"
        "- LinkedIn URLs are NOT websites. NEVER put a linkedin.com URL in the 'website' field\n"
        "- If you only have a LinkedIn URL, set website to empty string \"\"\n"
        "- Filter the results and extract ONLY valid companies\n"
        "- If NO valid companies found after filtering, use Final Answer with: []\n"
        "- If you have valid companies, use Final Answer with the JSON array\n"
        "- NEVER hallucinate or make up companies"
    ),
    expected_output=(
        "JSON array of 1-5 validated companies with LinkedIn URLs. "
        "The website field should be empty string if you only have a LinkedIn URL. "
        "NO training institutes, NO social media pages, NO directories. "
        "If ZERO valid companies found, return empty array: []"
    ),
    agent=company_research_agent
)

decision_maker_task = Task(
    description=(
        "HERE ARE THE VALIDATED COMPANIES TO PROCESS:\n"
        "{companies}\n\n"
        "YOUR TASK:\n"
        "For EACH company in the JSON array above, find decision makers with verified emails.\n\n"
        "STEP-BY-STEP:\n"
        "1. Parse the JSON array of companies above\n"
        "2. For EACH company object in that array:\n"
        "   - Extract: company_name, website\n"
        "   - Call: Unified Decision Maker & Email Finder\n"
        "   - Input: company_name=<from json>, company_domain=<website from json>, titles='{titles}'\n"
        "   - Collect all returned decision makers\n"
        "3. Once ALL companies are processed, return the complete JSON array of ALL decision makers\n\n"
        "EXAMPLE:\n"
        "If the array contains:\n"
        "[{{'company_name': 'DzynBuzz', 'website': 'dzynbuzz.com'}}]\n\n"
        "Then call:\n"
        "Unified tool with company_name='DzynBuzz', company_domain='dzynbuzz.com', titles='{titles}'\n\n"
        "CRITICAL RULES:\n"
        "1. Use ONLY company names from the JSON array above\n"
        "2. NEVER put a LinkedIn URL in the company_domain field\n"
        "3. If a company has no website, pass company_domain as empty string\n"
        "4. If a company yields NO leads, skip it (don't make up data)\n"
        "5. Return ONLY data from the tool - NO hallucination\n"
        "6. If NO real leads found, return empty array []\n\n"
        "IMPORTANT: When you have processed ALL companies and collected results, "
        "immediately use 'Final Answer' with the complete JSON array. "
        "Do NOT use 'Action: None' — that action does not exist.\n\n"
        "OUTPUT FORMAT:\n"
        "Return ONLY the JSON array, no explanatory text."
    ),
    expected_output=(
        "JSON array of real decision makers with verified emails:\n"
        "[{{'name': '...', 'title': '...', 'email': '...', 'linkedin_url': '...', 'company_name': '...', 'website': '...'}}]\n\n"
        "ONLY REAL people from the tool. NO placeholder data."
    ),
    agent=lead_enrichment_agent
)
