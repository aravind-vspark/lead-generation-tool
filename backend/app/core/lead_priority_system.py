# Lead Priority Classification System

class LeadPriorityClassifier:
    """
    Classifies leads into priority tiers based on enrichment data and scoring
    """
    
    @staticmethod
    def get_priority_tier(priority_score: int, enrichment_data: dict) -> str:
        """
        Determines lead priority tier based on score and key signals
        
        Returns: 'enterprise', 'high', 'medium', 'low'
        """
        
        # ENTERPRISE TIER (85-100 points)
        if priority_score >= 85:
            return 'enterprise'
        
        # HIGH TIER (70-84 points) 
        elif priority_score >= 70:
            return 'high'
            
        # MEDIUM TIER (50-69 points)
        elif priority_score >= 50:
            return 'medium'
            
        # LOW TIER (0-49 points)
        else:
            return 'low'
    
    @staticmethod  
    def get_enrichment_strategy(priority_tier: str, user_subscription: str) -> dict:
        """
        Determines which enrichment APIs to use based on lead priority and user tier
        """
        
        strategies = {
            'enterprise': {
                'company_enrichment': True,
                'person_enrichment': True, 
                'tech_analysis': True,
                'pain_points': True,
                'news_research': True,
                'estimated_cost': 0.30
            },
            'high': {
                'company_enrichment': True,
                'person_enrichment': True if user_subscription == 'enterprise' else False,
                'tech_analysis': True,
                'pain_points': True,  
                'news_research': True,
                'estimated_cost': 0.25 if user_subscription == 'enterprise' else 0.15
            },
            'medium': {
                'company_enrichment': True,
                'person_enrichment': False,
                'tech_analysis': True,
                'pain_points': True,
                'news_research': False,
                'estimated_cost': 0.15
            },
            'low': {
                'company_enrichment': True,
                'person_enrichment': False, 
                'tech_analysis': False,
                'pain_points': False,
                'news_research': False,
                'estimated_cost': 0.10
            }
        }
        
        return strategies.get(priority_tier, strategies['low'])

    @staticmethod
    def should_auto_send_email(priority_tier: str, email_score: int) -> bool:
        """
        Determines if email should be auto-sent or require manual approval
        """
        
        auto_send_criteria = {
            'enterprise': email_score >= 90,  # Very high bar for enterprise
            'high': email_score >= 85,       # High bar for important leads  
            'medium': email_score >= 80,     # Medium bar
            'low': email_score >= 75         # Lower bar for volume leads
        }
        
        return auto_send_criteria.get(priority_tier, False)


# Priority-based processing examples:

def process_lead_by_priority(lead_profile, user_subscription='professional'):
    """
    Example of how to process leads differently based on priority
    """
    
    # Get priority tier
    priority_tier = LeadPriorityClassifier.get_priority_tier(
        lead_profile.priority_score, 
        lead_profile.enrichment_data
    )
    
    # Get enrichment strategy
    strategy = LeadPriorityClassifier.get_enrichment_strategy(
        priority_tier, 
        user_subscription
    )
    
    # Apply different processing based on priority
    if priority_tier == 'enterprise':
        # Full enrichment + manual review + dedicated attention
        return {
            'processing_type': 'white_glove',
            'enrichment_level': 'maximum',
            'review_required': True,
            'sla_hours': 2,
            'estimated_cost': strategy['estimated_cost']
        }
        
    elif priority_tier == 'high': 
        # Full enrichment + automated with quality checks
        return {
            'processing_type': 'premium_automated', 
            'enrichment_level': 'high',
            'review_required': False,
            'sla_hours': 4, 
            'estimated_cost': strategy['estimated_cost']
        }
        
    elif priority_tier == 'medium':
        # Standard enrichment + automated processing
        return {
            'processing_type': 'standard_automated',
            'enrichment_level': 'standard', 
            'review_required': False,
            'sla_hours': 8,
            'estimated_cost': strategy['estimated_cost']
        }
        
    else:  # low priority
        # Minimal enrichment + bulk processing
        return {
            'processing_type': 'bulk_automated',
            'enrichment_level': 'minimal',
            'review_required': False, 
            'sla_hours': 24,
            'estimated_cost': strategy['estimated_cost']
        }


# Scoring criteria details:

SCORING_BREAKDOWN = {
    "company_signals": {
        "recent_funding": {
            "Series A": 10,
            "Series B": 12, 
            "Series C+": 15,
            "IPO": 15,
            "Acquired": 8
        },
        "employee_count": {
            "1-10": 0,
            "11-50": 3,
            "51-200": 7,
            "201-1000": 10,
            "1000+": 5  # Too big might be harder to penetrate
        },
        "revenue": {
            "<$1M": 0,
            "$1M-10M": 5,
            "$10M-50M": 8,
            "$50M-100M": 10,
            "$100M+": 8  # Might have established vendors
        },
        "industry": {
            "Healthcare Tech": 5,
            "Fintech": 5, 
            "SaaS": 4,
            "AI/ML": 5,
            "Other": 2
        }
    },
    "technology_signals": {
        "modern_stack": {
            "AWS/Azure/GCP": 5,
            "React/Vue/Angular": 3,
            "Python/Node/Java": 3,
            "Databricks/Snowflake": 4
        },
        "sales_tools": {
            "Salesforce": 5,
            "HubSpot": 4,
            "Pipedrive": 3,
            "Custom CRM": 2
        },
        "data_infrastructure": {
            "Snowflake": 3,
            "BigQuery": 2,
            "Databricks": 3,
            "Custom": 1
        }
    },
    "engagement_signals": {
        "hiring_activity": {
            "Sales roles": 4,
            "Marketing roles": 3,
            "Data/AI roles": 3,
            "Engineering": 2
        },
        "social_activity": {
            "Active LinkedIn": 2,
            "Recent posts": 2, 
            "Thought leadership": 3
        },
        "news_mentions": {
            "Product launch": 3,
            "Partnership": 2,
            "Award/Recognition": 2,
            "Expansion": 3
        }
    },
    "contact_quality": {
        "title_level": {
            "CEO/Founder": 5,
            "CTO/VP Engineering": 5, 
            "VP Sales/Marketing": 4,
            "Director": 3,
            "Manager": 2
        },
        "contact_completeness": {
            "Email + Phone + LinkedIn": 3,
            "Email + LinkedIn": 2,
            "Email only": 1
        }
    }
}