"""
Cost Estimation Calculator
Provides accurate cost estimates BEFORE running lead generation pipeline
"""

import logging
from typing import Dict, List
from dataclasses import dataclass, asdict
from enum import Enum

class ServiceTier(Enum):
    """Service pricing tiers"""
    FREE = "free"
    BASIC = "basic"
    PREMIUM = "premium"

@dataclass
class CostBreakdown:
    """Detailed cost breakdown for transparency"""
    # Search costs
    web_search_cost: float = 0.0
    web_search_calls: int = 0
    
    # LinkedIn costs (Proxycurl)
    linkedin_company_search_cost: float = 0.0
    linkedin_company_calls: int = 0
    
    linkedin_person_search_cost: float = 0.0
    linkedin_person_calls: int = 0
    
    linkedin_profile_enrich_cost: float = 0.0
    linkedin_profile_calls: int = 0
    
    # Email finding costs
    apollo_email_cost: float = 0.0
    apollo_calls: int = 0
    
    lusha_email_cost: float = 0.0
    lusha_calls: int = 0
    
    clay_email_cost: float = 0.0
    clay_calls: int = 0
    
    # Enrichment costs
    apollo_company_cost: float = 0.0
    lusha_company_cost: float = 0.0
    web_scraping_cost: float = 0.0
    
    # LLM costs
    llm_research_cost: float = 0.0  # Groq (free)
    llm_analysis_cost: float = 0.0  # Groq (free)
    llm_writing_cost: float = 0.0   # GPT-4o
    llm_review_cost: float = 0.0    # GPT-4o
    
    # Email delivery costs
    email_delivery_cost: float = 0.0
    
    # Total
    total_cost: float = 0.0
    
    def calculate_total(self) -> float:
        """Calculate total cost from all components"""
        self.total_cost = (
            self.web_search_cost +
            self.linkedin_company_search_cost +
            self.linkedin_person_search_cost +
            self.linkedin_profile_enrich_cost +
            self.apollo_email_cost +
            self.lusha_email_cost +
            self.clay_email_cost +
            self.apollo_company_cost +
            self.lusha_company_cost +
            self.web_scraping_cost +
            self.llm_research_cost +
            self.llm_analysis_cost +
            self.llm_writing_cost +
            self.llm_review_cost +
            self.email_delivery_cost
        )
        return self.total_cost
    
    def to_dict(self) -> dict:
        """Convert to dictionary"""
        return asdict(self)

class CostEstimator:
    """
    Estimates cost of lead generation pipeline before execution
    Provides transparency and helps users budget
    """
    
    # Pricing (per API call)
    PRICES = {
        # Search
        'serper_search': 0.01,           # Per search query (returns 10 results)
        'duckduckgo_search': 0.00,       # Free
        
        # Proxycurl (LinkedIn)
        'proxycurl_company_search': 0.01,   # Per company search
        'proxycurl_person_search': 0.01,    # Per person search (10 results)
        'proxycurl_profile_enrich': 0.02,   # Per profile enrichment
        
        # Email finding
        'apollo_person_search': 0.015,   # Per person lookup
        'lusha_contact': 0.15,           # Per contact lookup
        'clay_contact': 0.05,            # Per contact lookup
        
        # Company enrichment
        'apollo_company': 0.10,          # Per company enrichment
        'lusha_company': 0.15,           # Per company enrichment
        'web_scraping': 0.02,            # LLM cost only
        
        # LLM (per 1K tokens)
        'groq_llama_input': 0.00,        # FREE
        'groq_llama_output': 0.00,       # FREE
        'gpt4o_input': 0.005,            # $5 per 1M tokens
        'gpt4o_output': 0.015,           # $15 per 1M tokens
        
        # Email delivery
        'sendgrid_email': 0.0004,        # $19.95/month for 50K = $0.0004 per email
        'gmail_smtp': 0.00,              # Free (but limited)
    }
    
    # Estimated token usage per operation
    TOKEN_ESTIMATES = {
        'prospecting': {'input': 500, 'output': 1000},      # Web search + parsing
        'linkedin_search': {'input': 300, 'output': 500},   # LinkedIn query
        'enrichment': {'input': 800, 'output': 1200},       # Profile analysis
        'lead_scoring': {'input': 600, 'output': 300},      # Scoring logic
        'email_writing': {'input': 1000, 'output': 500},    # Personalized email
        'qa_review': {'input': 600, 'output': 200},         # QA review
    }
    
    def __init__(self):
        self.logger = logging.getLogger(__name__)
    
    def estimate_pipeline_cost(
        self,
        num_leads: int,
        use_proxycurl: bool = True,
        email_fallback_rate: float = 0.3,  # 30% need fallback to Lusha/Clay
        company_enrichment_rate: float = 1.0,  # 100% get company enrichment
        use_free_search: bool = False
    ) -> CostBreakdown:
        """
        Estimate total cost for complete pipeline
        
        Args:
            num_leads: Number of leads to generate
            use_proxycurl: Use Proxycurl for LinkedIn (vs web scraping)
            email_fallback_rate: Percentage that need Lusha/Clay fallback
            company_enrichment_rate: Percentage that get full company enrichment
            use_free_search: Use free search (DuckDuckGo) instead of paid (Serper)
        
        Returns:
            Detailed cost breakdown
        """
        breakdown = CostBreakdown()
        
        # STAGE 0: Web Search
        # Assumption: 1 search finds 10 companies, so need (num_leads / 10) searches
        num_searches = max(1, num_leads // 10)
        if use_free_search:
            breakdown.web_search_cost = 0.0
        else:
            breakdown.web_search_cost = num_searches * self.PRICES['serper_search']
        breakdown.web_search_calls = num_searches
        
        if use_proxycurl:
            # STAGE 1: LinkedIn Company Verification
            breakdown.linkedin_company_search_cost = num_leads * self.PRICES['proxycurl_company_search']
            breakdown.linkedin_company_calls = num_leads
            
            # STAGE 2: Decision Maker Search (1 search per company, finds 2 people average)
            breakdown.linkedin_person_search_cost = num_leads * self.PRICES['proxycurl_person_search']
            breakdown.linkedin_person_calls = num_leads
            
            # STAGE 3: Profile Enrichment (2 people per company = 2 * num_leads profiles)
            num_profiles = num_leads * 2
            breakdown.linkedin_profile_enrich_cost = num_profiles * self.PRICES['proxycurl_profile_enrich']
            breakdown.linkedin_profile_calls = num_profiles
        
        # STAGE 4: Email Finding (waterfall: Proxycurl -> Apollo -> Lusha -> Clay)
        # Proxycurl finds ~60% of emails
        # Apollo finds ~30% of remaining
        # Lusha finds ~50% of remaining
        # Clay finds rest
        
        if use_proxycurl:
            proxycurl_success_rate = 0.60
            apollo_needed = num_profiles * (1 - proxycurl_success_rate)
            apollo_success_rate = 0.30
            lusha_needed = apollo_needed * (1 - apollo_success_rate)
            lusha_success_rate = 0.50
            clay_needed = lusha_needed * (1 - lusha_success_rate)
        else:
            # Without Proxycurl, start with Apollo
            apollo_needed = num_leads
            apollo_success_rate = 0.70
            lusha_needed = apollo_needed * (1 - apollo_success_rate)
            lusha_success_rate = 0.50
            clay_needed = lusha_needed * (1 - lusha_success_rate)
        
        breakdown.apollo_email_cost = apollo_needed * self.PRICES['apollo_person_search']
        breakdown.apollo_calls = int(apollo_needed)
        
        breakdown.lusha_email_cost = lusha_needed * self.PRICES['lusha_contact']
        breakdown.lusha_calls = int(lusha_needed)
        
        breakdown.clay_email_cost = clay_needed * self.PRICES['clay_contact']
        breakdown.clay_calls = int(clay_needed)
        
        # STAGE 5: Company Enrichment
        companies_to_enrich = int(num_leads * company_enrichment_rate)
        breakdown.apollo_company_cost = companies_to_enrich * self.PRICES['apollo_company']
        breakdown.lusha_company_cost = 0  # Usually skip Lusha company if Apollo works
        breakdown.web_scraping_cost = companies_to_enrich * self.PRICES['web_scraping']
        
        # LLM Costs (using FREE Groq for research/analysis, GPT-4o for writing/review)
        # Research/Analysis: FREE (Groq)
        breakdown.llm_research_cost = 0.0  # Groq is free
        breakdown.llm_analysis_cost = 0.0  # Groq is free
        
        # Writing/Review: GPT-4o (paid)
        # Email writing: ~1000 input + 500 output tokens per lead
        email_writing_input_tokens = num_leads * self.TOKEN_ESTIMATES['email_writing']['input']
        email_writing_output_tokens = num_leads * self.TOKEN_ESTIMATES['email_writing']['output']
        
        breakdown.llm_writing_cost = (
            (email_writing_input_tokens / 1000) * self.PRICES['gpt4o_input'] +
            (email_writing_output_tokens / 1000) * self.PRICES['gpt4o_output']
        )
        
        # QA review: ~600 input + 200 output tokens per lead
        qa_input_tokens = num_leads * self.TOKEN_ESTIMATES['qa_review']['input']
        qa_output_tokens = num_leads * self.TOKEN_ESTIMATES['qa_review']['output']
        
        breakdown.llm_review_cost = (
            (qa_input_tokens / 1000) * self.PRICES['gpt4o_input'] +
            (qa_output_tokens / 1000) * self.PRICES['gpt4o_output']
        )
        
        # Email Delivery
        breakdown.email_delivery_cost = num_leads * self.PRICES['sendgrid_email']
        
        # Calculate total
        breakdown.calculate_total()
        
        return breakdown
    
    def get_cost_per_lead(self, num_leads: int, **kwargs) -> float:
        """Get average cost per lead"""
        breakdown = self.estimate_pipeline_cost(num_leads, **kwargs)
        return breakdown.total_cost / num_leads if num_leads > 0 else 0
    
    def compare_strategies(self, num_leads: int) -> Dict[str, CostBreakdown]:
        """
        Compare costs of different strategies
        
        Returns:
            Dictionary with 'premium', 'balanced', 'free' strategy costs
        """
        strategies = {
            'premium': self.estimate_pipeline_cost(
                num_leads=num_leads,
                use_proxycurl=True,
                email_fallback_rate=0.2,
                company_enrichment_rate=1.0,
                use_free_search=False
            ),
            'balanced': self.estimate_pipeline_cost(
                num_leads=num_leads,
                use_proxycurl=True,
                email_fallback_rate=0.3,
                company_enrichment_rate=0.8,
                use_free_search=True
            ),
            'free': self.estimate_pipeline_cost(
                num_leads=num_leads,
                use_proxycurl=False,
                email_fallback_rate=0.5,
                company_enrichment_rate=0.5,
                use_free_search=True
            )
        }
        
        return strategies
    
    def get_monthly_cost_estimate(
        self,
        leads_per_month: int,
        strategy: str = 'balanced'
    ) -> Dict:
        """
        Estimate monthly cost based on volume
        
        Args:
            leads_per_month: Expected monthly lead volume
            strategy: 'premium', 'balanced', or 'free'
        
        Returns:
            Dictionary with monthly cost breakdown
        """
        strategies = self.compare_strategies(leads_per_month)
        breakdown = strategies[strategy]
        
        # Add fixed costs
        fixed_costs = {
            'sendgrid': 19.95,      # $19.95/month for 50K emails
            'domain': 1.00,         # ~$12/year = $1/month
            'hosting': 0.00,        # Assuming free tier (Render/Railway)
        }
        
        total_fixed = sum(fixed_costs.values())
        total_variable = breakdown.total_cost
        total_monthly = total_fixed + total_variable
        
        return {
            'strategy': strategy,
            'leads_per_month': leads_per_month,
            'variable_costs': breakdown.to_dict(),
            'fixed_costs': fixed_costs,
            'total_variable': total_variable,
            'total_fixed': total_fixed,
            'total_monthly': total_monthly,
            'cost_per_lead': total_variable / leads_per_month if leads_per_month > 0 else 0
        }


# Convenience function
def estimate_cost(num_leads: int, use_premium: bool = False) -> Dict:
    """
    Quick cost estimate
    
    Args:
        num_leads: Number of leads
        use_premium: Use premium services (Proxycurl)
    
    Returns:
        Cost summary dictionary
    """
    estimator = CostEstimator()
    breakdown = estimator.estimate_pipeline_cost(
        num_leads=num_leads,
        use_proxycurl=use_premium,
        use_free_search=not use_premium
    )
    
    return {
        'num_leads': num_leads,
        'total_cost': round(breakdown.total_cost, 2),
        'cost_per_lead': round(breakdown.total_cost / num_leads, 4) if num_leads > 0 else 0,
        'breakdown': breakdown.to_dict()
    }
