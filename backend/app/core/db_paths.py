"""
Centralized Database & Storage Path Configuration
=================================================
Supports both local development (defaults to current working directory '.')
and Render persistent disk deployment via DATA_DIR (e.g. '/var/data').
"""

import os
from pathlib import Path

DATA_DIR = Path(os.getenv("DATA_DIR", ".")).resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)

USERS_DB_PATH = str(DATA_DIR / "users.db")
LEADS_DB_PATH = str(DATA_DIR / "leads.db")
DRAFTS_STORAGE_DIR = DATA_DIR / "email_drafts"
DRAFTS_STORAGE_DIR.mkdir(parents=True, exist_ok=True)
P1_DOMAIN_CACHE_PATH = DATA_DIR / "pipeline1_domain_cache.json"
P3_SEEN_LEADS_PATH = DATA_DIR / "pipeline3_seen_leads.json"
P3_QUERY_CACHE_PATH = DATA_DIR / "pipeline3_query_cache.json"
