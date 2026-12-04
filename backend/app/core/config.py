import os
import json
import logging
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    def load_dotenv(*args, **kwargs):
        return False

# Load environment variables from .env file
load_dotenv()

# --- API KEYS ---
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
APOLLO_API_KEY = os.getenv("APOLLO_API_KEY")
LUSHA_API_KEY = os.getenv("LUSHA_API_KEY")
CLAY_API_KEY = os.getenv("CLAY_API_KEY")
LEMLIST_API_KEY = os.getenv("LEMLIST_API_KEY")
SERPER_API_KEY = os.getenv("SERPER_API_KEY")

# --- PARALLEL.AI API KEY ---
# Parallel.ai - AI-native web search infrastructure (get from parallel.ai)
# Used as PRIMARY for Pipeline 1 company discovery + decision maker finding
PARALLEL_API_KEY = os.getenv("PARALLEL_API_KEY")

# --- PIPELINE 3 API KEYS ---
# PhantomBuster - LinkedIn Post Scraping (get from phantombuster.com)
# Two-Phantom Approach: Search Export (Phase 1) + Commenter Scraper (Phase 2)
PHANTOMBUSTER_API_KEY = os.getenv("PHANTOMBUSTER_API_KEY")
PHANTOMBUSTER_SEARCH_AGENT_ID = os.getenv("PHANTOMBUSTER_SEARCH_AGENT_ID")  # LinkedIn Search Export
PHANTOMBUSTER_COMMENTER_AGENT_ID = os.getenv("PHANTOMBUSTER_COMMENTER_AGENT_ID")  # LinkedIn Post Commenter/Liker Scraper

# --- LEGACY: BRIGHT DATA (DEPRECATED - Use PhantomBuster instead) ---
BRIGHT_DATA_API_KEY = os.getenv("BRIGHT_DATA_API_KEY")
BRIGHT_DATA_DATASET_ID = os.getenv("BRIGHT_DATA_DATASET_ID", "gd_lyy2hxm91h8b5z83d")

from backend.app.core.db_paths import LEADS_DB_PATH

# --- DATABASE CONFIGURATION ---
DATABASE_FILE = LEADS_DB_PATH

# --- LLM CONFIGURATION ---
LLM_MODEL = "gpt-4o"

# --- PROSPECTING CONFIGURATION ---
# Number of leads to find in a single prospecting run
PROSPECTING_BATCH_SIZE = 1

# --- PIPELINE 3 CONFIGURATION ---
# Minimum intent score to proceed with enrichment (0-100)
PIPELINE3_MIN_INTENT_SCORE = 50
# Maximum posts to process per run
PIPELINE3_MAX_POSTS = 100
# Days back to search for posts
PIPELINE3_DAYS_BACK = 7

# --- PIPELINE 3 EMAIL OUTREACH ---
# DRY_RUN: generate emails but don't actually send (set to "true" for testing)
EMAIL_DRY_RUN = os.getenv("EMAIL_DRY_RUN", "false").lower() in ("true", "1", "yes")
# Delay in seconds between email sends (avoids Gmail throttling)
EMAIL_DELAY_SECONDS = float(os.getenv("EMAIL_DELAY_SECONDS", "1.0"))
# Sender identity — used in outreach email signatures
SENDER_NAME = os.getenv("SENDER_NAME", "")
SENDER_COMPANY = os.getenv("SENDER_COMPANY", "")
SENDER_VALUE_PROP = os.getenv("SENDER_VALUE_PROP", "")

# --- COST TRACKING ---
# Prices per 1 million tokens (as of latest data)
GPT4o_INPUT_PRICE_PER_M_TOKENS = 5.00
GPT4o_OUTPUT_PRICE_PER_M_TOKENS = 15.00

class CostTracker:
    """A simple class to track the estimated cost of LLM calls."""
    _instance = None
    
    def __new__(cls, *args, **kwargs):
        if not cls._instance:
            cls._instance = super(CostTracker, cls).__new__(cls, *args, **kwargs)
        return cls._instance

    def __init__(self):
        if not hasattr(self, 'initialized'):
            self.total_cost = 0.0
            self.initialized = True
            logging.info("CostTracker initialized.")

    def add_cost(self, input_tokens=None, output_tokens=None, model=LLM_MODEL, **kwargs):
        """Adds the cost of a single API call to the total."""
        
        # Handle new service-based cost tracking (api_calls, cost, service)
        if 'cost' in kwargs:
            call_cost = kwargs['cost']
            service = kwargs.get('service', 'Unknown Service')
            api_calls = kwargs.get('api_calls', 1)
            self.total_cost += call_cost
            logging.info(f"Cost added for {service}: ${call_cost:.6f} ({api_calls} API calls). Total: ${self.total_cost:.6f}")
            return
        
        # Handle traditional token-based cost tracking
        if input_tokens is not None and output_tokens is not None:
            if model == "gpt-4o":
                input_cost = (input_tokens / 1_000_000) * GPT4o_INPUT_PRICE_PER_M_TOKENS
                output_cost = (output_tokens / 1_000_000) * GPT4o_OUTPUT_PRICE_PER_M_TOKENS
                call_cost = input_cost + output_cost
                self.total_cost += call_cost
                logging.info(f"Cost added: ${call_cost:.6f}. Total estimated cost: ${self.total_cost:.6f}")
            else:
                logging.warning(f"Cost tracking not implemented for model: {model}")
        else:
            logging.warning("add_cost called without valid parameters")

    def get_total_cost(self):
        """Returns the total estimated cost."""
        return self.total_cost

# Instantiate the singleton
cost_tracker = CostTracker()

# --- EMAIL PROVIDER CONFIGURATION ---
# Users can configure multiple email providers and switch between them

# Default email provider (can be overridden by user configuration)
DEFAULT_EMAIL_PROVIDER = os.getenv("DEFAULT_EMAIL_PROVIDER", "gmail_smtp")

# User Email Configuration (loaded from user-specific config files)
USER_EMAIL_CONFIG = {
    "active_provider": DEFAULT_EMAIL_PROVIDER,
    "providers": {},
    "setup_completed": False
}

# Email Provider API Keys (for API-based providers)
SENDGRID_API_KEY = os.getenv("SENDGRID_API_KEY")
MAILGUN_API_KEY = os.getenv("MAILGUN_API_KEY")
# Note: LEMLIST_API_KEY already defined above

# SMTP Configuration Templates (users will customize these)
SMTP_CONFIG_TEMPLATES = {
    "gmail": {
        "host": "smtp.gmail.com",
        "port": 587,
        "use_tls": True,
        "description": "Gmail SMTP (free, good for development)"
    },
    "outlook": {
        "host": "smtp-mail.outlook.com", 
        "port": 587,
        "use_tls": True,
        "description": "Outlook SMTP (free)"
    },
    "custom": {
        "host": "mail.yourcompany.com",
        "port": 587, 
        "use_tls": True,
        "description": "Custom domain SMTP (best for production)"
    }
}

def load_user_email_config(user_id: str) -> dict:
    """Load user's email provider configuration"""
    config_file = f"email_config_{user_id}.json"
    try:
        if os.path.exists(config_file):
            with open(config_file, 'r') as f:
                return json.loads(f.read())
        return USER_EMAIL_CONFIG.copy()
    except Exception as e:
        logging.error(f"Failed to load email config for user {user_id}: {e}")
        return USER_EMAIL_CONFIG.copy()

def save_user_email_config(user_id: str, config: dict) -> bool:
    """Save user's email provider configuration"""
    config_file = f"email_config_{user_id}.json"
    try:
        with open(config_file, 'w') as f:
            f.write(json.dumps(config, indent=2))
        logging.info(f"✅ Saved email config for user {user_id}")
        return True
    except Exception as e:
        logging.error(f"❌ Failed to save email config for user {user_id}: {e}")
        return False

# --- EMAIL DELIVERABILITY CONFIGURATION ---
EMAIL_DELIVERABILITY_CONFIG = {
    "enable_spf_check": True,
    "enable_dkim_check": True, 
    "enable_dmarc_check": True,
    "bounce_handling": True,
    "reputation_monitoring": True
}

# --- SETTINGS OBJECT ---
class Settings:
    """Application settings"""
    def __init__(self):
        self.email_provider = os.getenv("EMAIL_PROVIDER", "gmail").lower()
        self.sendgrid_api_key = os.getenv("COMPANY_SENDGRID_API_KEY")
        self.gmail_email = os.getenv("GMAIL_EMAIL")
        self.company_domain = os.getenv("COMPANY_DOMAIN")
        self.database_file = DATABASE_FILE
        self.openai_api_key = OPENAI_API_KEY
        self.apollo_api_key = APOLLO_API_KEY

settings = Settings()